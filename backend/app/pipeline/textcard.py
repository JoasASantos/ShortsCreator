"""Text-card short: bold text on top, gameplay on the bottom, original audio.

The Instagram/TikTok style where a punchy line sits on a dark card above the
video — no narration, no TTS, just the footage reframed to 9:16 with a text
overlay that hooks the viewer before the clip even starts.

Writes the same artifacts as every other mode (short.mp4, thumb.jpg,
timeline.json, cover.jpg) so the editor, QA, publishing and metrics work
unchanged.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import textwrap
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..config import settings
from ..schemas import JobInput
from . import (
    captions as captions_mod,
    cover as cover_mod,
    ingest,
    llm,
    notify,
    qa as qa_mod,
    render,
    timeline as timeline_mod,
)
from ..routers import uploads as uploads_router
from .. import db

MODE = "textcard"

WIDTH = settings.width       # 1080
HEIGHT = settings.height     # 1920
ACCENT_H = 4
TEXT_H = 680
VIDEO_H = HEIGHT - TEXT_H - ACCENT_H

ACCENT_COLOR = (0, 200, 255)
BG_TOP = (8, 8, 18)
BG_BOTTOM = (18, 18, 32)
CREDIT_COLOR = (100, 100, 120)


# ------------------------------------------------------------------ pipeline

def run(job_id: str, job: JobInput, job_dir: Path, log, stage) -> None:
    render.ensure_ffmpeg()

    # 1. Ingest — copy video without transcription (textcard doesn't need whisper)
    stage("ingest")
    video_path = _ingest_video_fast(job, job_dir, log)
    if not video_path:
        raise RuntimeError("Text-card mode needs a video source.")
    log(f"Source: {video_path.name}")

    # 2. Generate or use provided text
    stage("roteiro")
    text, credit = _resolve_text(job, job_id, log)
    log(f"Card text: {text[:80]}")

    descriptions = _generate_platform_descriptions(text, credit, job, job_id, log)

    script_data = {
        "title": text[:60],
        "description": descriptions.get("instagram", {}).get("caption", text),
        "hashtags": descriptions.get("instagram", {}).get("hashtags", []),
        "segments": [{"kind": "corpo", "text": text}],
        "estimated_seconds": job.duration,
        "platforms": descriptions,
    }
    (job_dir / "script.json").write_text(
        json.dumps(script_data, ensure_ascii=False, indent=2), encoding="utf-8")

    # 3. Build the text card image
    stage("legendas")
    text_img = job_dir / "textcard.png"
    accent_img = job_dir / "textcard_accent.png"
    _make_text_frame(text, credit, text_img)
    _make_accent_bar(accent_img)
    log("Text card rendered")

    # 4. Compose final video
    stage("render")
    source = video_path
    duration = min(job.duration, render.probe_duration(source))
    final = job_dir / "short.mp4"

    _compose(source, text_img, accent_img, final, duration,
             keep_audio=job.keep_audio)
    log(f"Video composed: {duration:.0f}s"
        f"{'' if job.keep_audio else ', muted'}")

    # 5. Thumbnail + cover
    render.make_thumbnail(final, job_dir / "thumb.jpg", at=min(1.0, duration / 4))
    try:
        cover_mod.build(final, text[:50], job.niche,
                        job_dir / "cover.jpg", duration, job_dir)
    except Exception:
        pass

    # 6. QA — skip bar detection (dark text card triggers cropdetect)
    stage("qa")
    report = qa_mod.audit(final, None, skip_checks={"barras_pretas"})
    log(f"QA: score {report.score}/100 — {'PASSED' if report.passed else 'FAILED'}")

    # 7. Finish
    actual_duration = render.probe_duration(final)
    shutil.copy(final, settings.outputs_dir / f"{job_id}.mp4")

    result = {
        "title": text[:60],
        "description": descriptions.get("instagram", {}).get("caption", text),
        "hashtags": descriptions.get("instagram", {}).get("hashtags", []),
        "script": script_data,
        "duration": round(actual_duration, 2),
        "words": [],
        "credit": credit,
        "platforms": descriptions,
    }
    db.update_job(
        job_id,
        status="done",
        title=text[:60],
        result_json=json.dumps(result, ensure_ascii=False),
        qa_json=report.model_dump_json(),
    )
    db.log_event(job_id, f"Text-card short ready ({actual_duration:.0f}s)")
    notify.job_done(job_id, text[:60], actual_duration,
                    report.score, report.passed)


# ------------------------------------------------- platform descriptions

_PLATFORM_PROMPT = """\
Você é social media manager de gaming. Gere descrições otimizadas para CADA plataforma.

Texto do short: "{text}"
Crédito: "{credit}"
Nicho: {niche}
Idioma: {language}

Responda APENAS em JSON válido, sem markdown:
{{
  "instagram": {{
    "caption": "caption envolvente com emojis, quebras de linha, CTA (salva/compartilha), max 2200 chars",
    "hashtags": ["#hashtag1", "#hashtag2", "...até 30 hashtags relevantes de gaming/viral"]
  }},
  "youtube": {{
    "title": "título SEO clicável, max 100 chars",
    "description": "descrição com keywords, 2-3 parágrafos, links placeholder",
    "tags": ["tag1", "tag2", "...até 15 tags"]
  }},
  "tiktok": {{
    "caption": "caption curto e direto com emojis, max 300 chars",
    "hashtags": ["#hashtag1", "...até 8 hashtags trending"]
  }}
}}
"""


_PLATFORM_SCHEMA = {
    "type": "object",
    "properties": {
        "instagram": {
            "type": "object",
            "properties": {
                "caption": {"type": "string"},
                "hashtags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["caption", "hashtags"],
        },
        "youtube": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "description": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["title", "description", "tags"],
        },
        "tiktok": {
            "type": "object",
            "properties": {
                "caption": {"type": "string"},
                "hashtags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["caption", "hashtags"],
        },
    },
    "required": ["instagram", "youtube", "tiktok"],
}


def _generate_platform_descriptions(text: str, credit: str, job, job_id: str, log) -> dict:
    """Ask LLM to generate platform-specific descriptions and hashtags."""
    llm.current_job.set(job_id)
    prompt = _PLATFORM_PROMPT.format(
        text=text, credit=credit, niche=job.niche, language=job.language)
    try:
        data = llm.complete_json(
            system="Você é social media manager especialista em gaming.",
            prompt=prompt,
            schema=_PLATFORM_SCHEMA,
            purpose="platform_descriptions",
        )
        log("Platform descriptions generated")
        return data
    except Exception as exc:
        log(f"Platform descriptions failed: {exc}", "warn")
        fallback_hashtags = ["#GTAVI", "#GTA6", "#gaming", "#gameplay",
                             "#rockstargames", "#leonida", "#vicecity"]
        return {
            "instagram": {"caption": text, "hashtags": fallback_hashtags},
            "youtube": {"title": text, "description": text, "tags": fallback_hashtags},
            "tiktok": {"caption": text, "hashtags": fallback_hashtags[:8]},
        }


# ---------------------------------------------------------- fast ingest

def _ingest_video_fast(job: JobInput, job_dir: Path, log) -> Path | None:
    """Copy the uploaded video without running whisper transcription."""
    if job.attachments:
        src = uploads_router.resolve(job.attachments[0])
        dest = job_dir / f"source_00{src.suffix}"
        shutil.copy(src, dest)
        return dest
    source = job.source.strip()
    if source and source.startswith("upl_"):
        src = uploads_router.resolve(source)
        dest = job_dir / f"source_00{src.suffix}"
        shutil.copy(src, dest)
        return dest
    return None


# ---------------------------------------------------------- text generation

def _resolve_text(job: JobInput, job_id: str, log) -> tuple[str, str]:
    """Get the card text. If the user wrote an instruction, use it as the text.
    Otherwise, ask the LLM to write one punchy line.

    Credit line: if instruction contains '|' the part after it is the credit.
    Example: "GTA VI rocks | Video by @NikTek (X)"
    """
    credit = ""
    instruction = job.instruction.strip()

    if "|" in instruction:
        parts = instruction.split("|", 1)
        instruction = parts[0].strip()
        credit = parts[1].strip()

    if instruction:
        return instruction, credit

    llm.current_job.set(job_id)
    try:
        data = llm.complete_json(
            system="Você é roteirista de shorts virais de games.",
            prompt=(
                "Escreva UMA frase curta e impactante (máximo 60 caracteres) "
                "para colocar em cima de um clipe de gameplay, no estilo dos "
                "reels de gaming do Instagram. Gancho que faça a pessoa assistir. "
                f"Nicho: {job.niche}. Idioma: {job.language}."
            ),
            schema={"type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"]},
            purpose="textcard_headline",
        )
        text = data.get("text", "").strip().strip('"').strip("'")
        if text:
            return text, credit
    except Exception as exc:
        log(f"LLM text generation failed: {exc}", "warn")

    return job.source.strip() or "Gameplay", credit


# ------------------------------------------------------------- image building

def _find_font(size: int, bold: bool = True):
    candidates = [
        ("/System/Library/Fonts/HelveticaNeue.ttc", 1 if bold else 0),
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
        ("/System/Library/Fonts/Helvetica.ttc", 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
    ]
    for path, idx in candidates:
        try:
            return ImageFont.truetype(path, size, index=idx)
        except Exception:
            continue
    return ImageFont.load_default()


def _make_gradient(w: int, h: int, top: tuple, bottom: tuple) -> Image.Image:
    img = Image.new("RGB", (w, h))
    pixels = img.load()
    for y in range(h):
        ratio = y / max(h - 1, 1)
        r = int(top[0] + (bottom[0] - top[0]) * ratio)
        g = int(top[1] + (bottom[1] - top[1]) * ratio)
        b = int(top[2] + (bottom[2] - top[2]) * ratio)
        for x in range(w):
            pixels[x, y] = (r, g, b)
    return img


def _make_text_frame(text: str, credit: str, out_path: Path) -> None:
    img = _make_gradient(WIDTH, TEXT_H, BG_TOP, BG_BOTTOM)
    draw = ImageDraw.Draw(img)

    font = _find_font(56, bold=True)
    margin_left = 70
    lines = textwrap.wrap(text, width=20)

    line_data = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        line_data.append((line, bbox[3] - bbox[1], bbox[2] - bbox[0]))

    line_spacing = 18
    total_h = sum(d[1] for d in line_data) + line_spacing * (len(line_data) - 1)
    credit_space = 70
    start_y = max(50, (TEXT_H - credit_space - total_h) // 2)

    # Accent bar on left
    draw.rectangle([50, start_y - 10, 55, start_y + total_h + 10],
                   fill=ACCENT_COLOR)

    # Text lines
    y = start_y
    for line_text, lh, _ in line_data:
        draw.text((margin_left, y), line_text, fill="white", font=font)
        y += lh + line_spacing

    # Credit
    if credit:
        credit_font = _find_font(22, bold=False)
        draw.text((margin_left, TEXT_H - 55), credit,
                  fill=CREDIT_COLOR, font=credit_font)

    # Subtle grain
    import random
    for _ in range(3000):
        rx, ry = random.randint(0, WIDTH - 1), random.randint(0, TEXT_H - 1)
        pixel = img.getpixel((rx, ry))
        noise = random.randint(-8, 8)
        img.putpixel((rx, ry), tuple(max(0, min(255, c + noise)) for c in pixel))

    img.save(out_path, "PNG")


def _make_accent_bar(out_path: Path) -> None:
    img = Image.new("RGB", (WIDTH, ACCENT_H), ACCENT_COLOR)
    draw = ImageDraw.Draw(img)
    fade = 200
    for x in range(fade):
        alpha = x / fade
        color = tuple(int(c * alpha) for c in ACCENT_COLOR)
        for y in range(ACCENT_H):
            img.putpixel((x, y), color)
            img.putpixel((WIDTH - 1 - x, y), color)
    img.save(out_path, "PNG")


# --------------------------------------------------------- video composition

def _compose(source: Path, text_img: Path, accent_img: Path,
             output: Path, duration: float, keep_audio: bool = True) -> None:
    """`keep_audio=False` entrega o clipe mudo.

    Este modo não tem TTS, então o áudio do fonte era a única trilha e saía
    sempre — mas o campo `keep_audio` já existia no schema justamente para
    quem quer o clipe mudo (feed assistido sem som, ou um áudio que não
    acrescenta nada). Era o único modo com áudio de fonte que o ignorava.
    """
    audio_args = (["-map", "2:a?", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
                   "-c:a", "aac", "-b:a", "128k"] if keep_audio else ["-an"])
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(text_img),
        "-loop", "1", "-i", str(accent_img),
        "-i", str(source),
        "-t", str(int(duration)),
        "-filter_complex",
        f"[2:v]scale={WIDTH}:{VIDEO_H}:force_original_aspect_ratio=increase,"
        f"crop={WIDTH}:{VIDEO_H},"
        f"vignette=PI/4:mode=forward[vid];"
        f"[0:v]scale={WIDTH}:{TEXT_H}[txt];"
        f"[1:v]scale={WIDTH}:{ACCENT_H}[bar];"
        f"[txt][bar][vid]vstack=inputs=3[out]",
        "-map", "[out]",
        *audio_args,
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", "30",
        "-movflags", "+faststart",
        "-shortest",
        str(output),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg failed: {proc.stderr[-500:]}")
