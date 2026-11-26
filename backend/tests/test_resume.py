"""Resuming an interrupted job — without spending LLM and TTS all over again."""
from __future__ import annotations

import json
import subprocess

from app.config import settings
from app.pipeline import orchestrator
from app.schemas import ShortScript

from conftest import needs_ffmpeg

SCRIPT = ShortScript(
    title="Short de teste", description="", hashtags=[],
    segments=[{"kind": "hook", "text": "Ninguém avisou disso"},
              {"kind": "cta", "text": "Segue pra mais."}],
)


def _tone(path, seconds: float = 1.0):
    """Real audio, because the resume now checks that the narration decodes.

    A `b"fake-audio"` placeholder is exactly the artifact a restart mid-write
    leaves behind, and the whole point of that check is to refuse it — a test
    that hands one over is asserting the bug.
    """
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi",
         "-i", f"sine=frequency=440:duration={seconds}",
         "-c:a", "libmp3lame", str(path)], check=True, capture_output=True)
    return path


def _clip(path, seconds: float = 1.0):
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=black:s=64x64:d={seconds}",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         str(path)], check=True, capture_output=True)
    return path


def _prepare(job_id: str, with_script=True, with_voice=True, with_background=True):
    job_dir = settings.job_dir(job_id)
    if with_script:
        (job_dir / "script.json").write_text(SCRIPT.model_dump_json(), encoding="utf-8")
    if with_voice:
        _tone(job_dir / "narration.mp3")
        (job_dir / "narration.json").write_text(json.dumps(
            {"duration": 8.5, "words": [{"word": "oi", "start": 0.0, "end": 0.4}]}),
            encoding="utf-8")
    if with_background:
        bg = _clip(job_dir / "background.mp4")
        (job_dir / "background.json").write_text(json.dumps({"path": str(bg)}),
                                                 encoding="utf-8")
    return job_dir


@needs_ffmpeg
def test_resumable_stage_reflects_what_exists_on_disk():
    empty = _prepare("job_vazio", with_script=False, with_voice=False, with_background=False)
    assert orchestrator.resumable_stage(empty) is None

    script_only = _prepare("job_roteiro", with_voice=False, with_background=False)
    assert orchestrator.resumable_stage(script_only) == "voz"

    # with a script and a voice but no background, resuming from captions would
    # leave the render with no picture: the furthest possible stage is the background
    without_background = _prepare("job_sem_fundo", with_background=False)
    assert orchestrator.resumable_stage(without_background) == "fundo"

    complete = _prepare("job_completo")
    assert orchestrator.resumable_stage(complete) == "legendas"


@needs_ffmpeg
def test_load_resume_without_a_request_runs_everything():
    job_dir = _prepare("job_a")
    dirty, script, narration, background = orchestrator._load_resume(  # noqa: SLF001
        "job_a", job_dir, lambda *a, **k: None)
    assert dirty == set(orchestrator.CASCADE["script"])
    assert script is None and narration is None and background is None


@needs_ffmpeg
def test_resume_from_captions_reuses_script_voice_and_background():
    job_dir = _prepare("job_b")
    orchestrator.request_resume("job_b", "legendas")

    dirty, script, narration, background = orchestrator._load_resume(  # noqa: SLF001
        "job_b", job_dir, lambda *a, **k: None)
    assert "script" not in dirty and "voz" not in dirty and "fundo" not in dirty
    assert "legendas" in dirty and "render" in dirty
    assert script.title == "Short de teste"
    assert narration is not None and narration.duration == 8.5
    assert narration.words[0]["word"] == "oi"
    # the background has to come back loaded: the render is handed this path and
    # without it the composition broke with "NoneType has no attribute name"
    assert background is not None and background.exists()
    # the marker is consumed: the next run goes through normally
    assert not (job_dir / "resume.json").exists()


@needs_ffmpeg
def test_resume_without_a_saved_background_falls_back_to_the_background_stage():
    job_dir = _prepare("job_bg", with_background=False)
    orchestrator.request_resume("job_bg", "legendas")

    warnings: list[str] = []
    dirty, script, narration, background = orchestrator._load_resume(  # noqa: SLF001
        "job_bg", job_dir, lambda m, level="info": warnings.append(m))
    # the missing background is ADDED to the request, it does not replace it:
    # the caller asked for new captions, and answering with the background
    # stage alone would rebuild the video around the previous captions without
    # saying so.
    assert dirty == set(orchestrator.CASCADE["legendas"]) | set(orchestrator.CASCADE["fundo"])
    assert "legendas" in dirty, "the captions the caller asked for are still redone"
    assert background is None
    assert narration is not None, "the narration is still reused"
    assert any("background" in w for w in warnings)


@needs_ffmpeg
def test_saved_background_prefers_the_recorded_path():
    job_dir = settings.job_dir("job_bgmeta")
    recorded = _clip(job_dir / "background_scroll_padded.mp4")
    _clip(job_dir / "background.mp4")
    (job_dir / "background.json").write_text(json.dumps({"path": str(recorded)}),
                                             encoding="utf-8")
    assert orchestrator.saved_background(job_dir) == recorded


@needs_ffmpeg
def test_saved_background_falls_back_to_known_filenames_without_metadata():
    """Jobs rendered before background.json existed must not turn into a dead
    end."""
    job_dir = settings.job_dir("job_bgvelho")
    _clip(job_dir / "background.mp4")
    assert orchestrator.saved_background(job_dir) == job_dir / "background.mp4"


def test_saved_background_ignores_metadata_pointing_at_a_vanished_file():
    job_dir = settings.job_dir("job_bgquebrado")
    (job_dir / "background.json").write_text(
        json.dumps({"path": str(job_dir / "nao_existe.mp4")}), encoding="utf-8")
    assert orchestrator.saved_background(job_dir) is None


@needs_ffmpeg
def test_resume_from_voice_keeps_the_script_and_redoes_the_narration():
    job_dir = _prepare("job_c")
    orchestrator.request_resume("job_c", "voz")

    dirty, script, narration, background = orchestrator._load_resume(  # noqa: SLF001
        "job_c", job_dir, lambda *a, **k: None)
    assert "script" not in dirty and "voz" in dirty
    assert script is not None
    assert narration is None, "the narration has to be synthesized again"


@needs_ffmpeg
def test_load_resume_prefers_the_hand_edited_script():
    job_dir = _prepare("job_d")
    edited = SCRIPT.model_copy(update={"title": "Título editado"})
    (job_dir / "script_override.json").write_text(edited.model_dump_json(), encoding="utf-8")
    orchestrator.request_resume("job_d", "legendas")

    _, script, _, _ = orchestrator._load_resume(  # noqa: SLF001
        "job_d", job_dir, lambda *a, **k: None)
    assert script.title == "Título editado"


@needs_ffmpeg
def test_load_resume_without_any_artifact_falls_back_to_the_start():
    job_dir = _prepare("job_e", with_script=False, with_voice=False,
                       with_background=False)
    orchestrator.request_resume("job_e", "legendas")

    warnings: list[str] = []
    dirty, script, _, _ = orchestrator._load_resume(  # noqa: SLF001
        "job_e", job_dir, lambda m, level="info": warnings.append(m))
    assert dirty == set(orchestrator.CASCADE["script"])
    assert script is None
    assert any("script" in w for w in warnings)


@needs_ffmpeg
def test_load_resume_without_a_narration_falls_back_to_the_voice_stage():
    job_dir = _prepare("job_f", with_voice=False)
    orchestrator.request_resume("job_f", "legendas")

    dirty, script, narration, background = orchestrator._load_resume(  # noqa: SLF001
        "job_f", job_dir, lambda *a, **k: None)
    assert dirty == set(orchestrator.CASCADE["voz"])
    assert script is not None and narration is None
    assert background is None


def test_request_resume_rejects_an_unknown_stage():
    import pytest

    with pytest.raises(ValueError):
        orchestrator.request_resume("job_g", "etapa_que_nao_existe")


def test_cascade_invalidates_every_dependent_stage():
    """Redoing a stage has to invalidate everything that depends on it."""
    assert orchestrator.CASCADE["script"] >= {"voz", "legendas", "fundo", "render"}
    assert orchestrator.CASCADE["voz"] >= {"legendas", "render"}
    assert orchestrator.CASCADE["render"] == {"render"}
    # editing the narration on disk does not re-synthesize the voice
    assert "voz" not in orchestrator.CASCADE["narracao_editada"]
    assert "legendas" in orchestrator.CASCADE["narracao_editada"]


@needs_ffmpeg
def test_captions_survive_a_resume_that_skips_the_caption_stage():
    """Redoing only the background must not strip the captions.

    The .ass file and the overlay PNGs are built by `legendas` and burned by
    `render`, but they lived in local variables of the run. A resume from
    `fundo` leaves `legendas` out by design, so the render used to compose with
    an empty overlay list: no captions, no watermark, no title, no error, and a
    QA pass — the text was simply gone from the finished video.
    """
    job_dir = _prepare("job_legendas_disco")
    (job_dir / "captions.ass").write_text("[Script Info]\n", encoding="utf-8")
    overlay_dir = job_dir / "overlays"
    overlay_dir.mkdir(parents=True, exist_ok=True)
    (overlay_dir / "cap_0000.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (overlay_dir / "watermark.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (job_dir / "overlays.json").write_text(json.dumps([
        {"file": "watermark.png", "start": 0.0, "end": 9.0,
         "x": 766, "y": 186, "kind": "watermark"},
        {"file": "cap_0000.png", "start": 0.0, "end": 1.6,
         "x": 110, "y": 1408, "kind": "caption"},
        # an entry whose image was cleaned up must not sink the whole reload
        {"file": "gone.png", "start": 2.0, "end": 3.0,
         "x": 0, "y": 0, "kind": "caption"},
    ]), encoding="utf-8")

    ass_path, overlays = orchestrator.saved_captions(job_dir)
    assert ass_path == job_dir / "captions.ass"
    assert [o.kind for o in overlays] == ["watermark", "caption"]
    assert (overlays[0].x, overlays[0].y) == (766, 186)
    assert overlays[1].end == 1.6


def test_saved_captions_on_a_job_that_never_made_any():
    job_dir = settings.job_dir("job_sem_legenda")
    ass_path, overlays = orchestrator.saved_captions(job_dir)
    assert ass_path is None and overlays == []


@needs_ffmpeg
def test_resuming_from_captions_and_background_redoes_both():
    """`legendas` and `fundo` are siblings: neither invalidates the other, so
    an edit touching both cannot be collapsed into one root without dropping
    whichever side loses."""
    job_dir = _prepare("job_dois_estagios")
    orchestrator.request_resume("job_dois_estagios", ["legendas", "fundo"])

    dirty, script, narration, background = orchestrator._load_resume(  # noqa: SLF001
        "job_dois_estagios", job_dir, lambda m, level="info": None)

    assert {"legendas", "fundo", "render"} <= dirty
    assert "voz" not in dirty, "the narration is still reused"
    assert narration is not None
    # rebuilt by the fundo stage, so it is not loaded from disk
    assert background is None


@needs_ffmpeg
def test_a_single_stage_is_still_accepted_as_a_bare_string():
    job_dir = _prepare("job_um_estagio")
    orchestrator.request_resume("job_um_estagio", "legendas")
    dirty, _, _, background = orchestrator._load_resume(  # noqa: SLF001
        "job_um_estagio", job_dir, lambda m, level="info": None)
    assert dirty == set(orchestrator.CASCADE["legendas"])
    assert background is not None, "the saved background is reused"
