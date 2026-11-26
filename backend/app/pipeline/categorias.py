"""Categorias de conteúdo: o que o clipe É decide como ele é montado.

Um clipe de glitch e um clipe de gameplay puro pedem montagens diferentes —
um quer narração de curiosidade, o outro quer o áudio original com um cartão
de crédito do autor. Até aqui essa decisão era tomada a cada job na mão, e
errar significava narrar por cima de um clipe que não tinha nada a explicar,
ou entregar mudo um clipe que era só uma pergunta esperando resposta.

A classificação é feita por palavra, não por LLM: o texto do post ("the entire
human sacrifice easter egg in GTA VI") já diz o que o clipe é, e uma chamada
de modelo para ler isso seria dinheiro e latência para um resultado que um
`re.search` acerta. Quando nada pontua, a resposta é `gameplay` — a montagem
que não inventa nada sobre o material.

Duas dimensões, porque elas respondem perguntas diferentes:

- `tipo`  — o TRATAMENTO: narra ou não narra, qual ângulo, onde fica a legenda.
- `tema`  — o ASSUNTO: nicho, hashtags, o que o roteirista precisa saber antes
            de escrever. `gta6` é o primeiro, e existe porque "patch",
            "lendária" e "Leonida" só querem dizer o que querem dizer dentro
            de GTA 6.

Os defaults de uma categoria só valem para campo que o usuário não mexeu —
quem escolheu `edit_mode` na mão escolheu, e a categoria não desfaz isso.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field

# Defaults comuns a todo tipo que NARRA por cima do clipe do outro.
# `qa_autofix` entra desligado de propósito: diante de barras pretas que o
# reenquadramento não resolve (cinematográficas, queimadas no fonte), o autofix
# já "consertou" um job trocando a gameplay por um gradiente — ele satisfez a
# métrica apagando o conteúdo que a métrica existia para proteger.
_NARRA = {
    "edit_mode": "narrar_por_cima",
    "background": "video_fonte",
    "background_fill": "preencher",
    "caption_style": "bloco",
    # legenda pequena no rodapé: ela é legenda, não é a manchete. No alto e
    # grande ela tapa exatamente a parte da tela onde o easter egg aparece.
    "caption_position": "baixo",
    "caption_size": 52,
    "watermark_position": "topo_direita",
    "watermark_size": "pequeno",
    "watermark_opacity": 0.75,
    "duration": 60,
    "qa_autofix": False,
    "credit_source": True,
    # fish.audio reference_id; vira `voice_id` local na hora de aplicar,
    # instalando o preset se ele ainda não existir aqui.
    "voz": "507bee08fbcd4180b7ae1c82ccb94bf5",   # Seishiro Nagi (Blue Lock)
}


@dataclass(frozen=True)
class Resultado:
    tema: str
    tipo: str
    score: int
    motivo: str
    # @ de quem postou, quando a sonda conseguiu ler. Vira a marca d'água.
    handle: str = ""
    titulo: str = ""
    defaults: dict = field(default_factory=dict)

    @property
    def categoria(self) -> str:
        return f"{self.tema}:{self.tipo}"


# tipo -> (rótulo, dica, padrões com peso, defaults)
TIPOS: dict[str, dict] = {
    "glitch": {
        "label": "Glitch e exploit",
        "hint": "Bug que dá dinheiro, item ou passagem — narra explicando o que acontece",
        "patterns": [
            (r"\bglitch(es)?\b", 4), (r"\bexploit\b", 4), (r"\bdupl?ica(ç|c)", 3),
            (r"\bmoney (glitch|route|method)\b", 4), (r"\bpatch(ed)?\b", 3),
            (r"\binfinit[eo]\b", 2), (r"\bdinheiro infinito\b", 4),
            (r"\bbug(ado|ou)?\b", 3), (r"\bfarm(ing)?\b", 2),
            (r"\b\d+\s*(k|mil)\b", 2), (r"\brota de (dinheiro|grana)\b", 3),
        ],
        "defaults": {**_NARRA, "angle": "curiosidade"},
    },
    "easter_egg": {
        "label": "Easter egg e segredo",
        "hint": "Referência escondida, lugar secreto, coisa que o estúdio escondeu",
        "patterns": [
            (r"\beaster.?egg\b", 5), (r"\bsecret(o|a)?s?\b", 3), (r"\bsegredo\b", 3),
            (r"\bhidden\b", 3), (r"\bescondid[oa]\b", 3), (r"\boculto\b", 3),
            (r"\breferen(ce|cia|ça)\b", 2), (r"\bhaunted\b", 3),
            (r"\bacharam?\b", 2), (r"\bfound\b", 2), (r"\bencontr(ou|aram|ar)\b", 2),
            (r"\bcreepy\b", 2), (r"\bghost|fantasma\b", 2), (r"\bufo|alien|area ?51\b", 3),
            (r"\bbigfoot|pie grande|p(é|e) grande\b", 3), (r"\bkraken\b", 3),
            (r"\bsacrific\w+\b", 3), (r"\bmyth|mito\b", 2),
            # "Why's the incredible hulk in GTA 6" não traz nenhuma das
            # palavras acima, mas a pergunta é a denúncia: alguém achou uma
            # coisa que não devia estar ali.
            (r"\bwhy'?s\b|\bwhy is\b", 3),
            (r"\bpor que (tem|t(á|a)|est(á|a)|existe)\b", 3),
            (r"\bwhat('?s| is) .{0,24}doing\b", 3),
            (r"\bo que .{0,24}(faz|fazendo) (n|e)o\b", 3),
            # "colocaram o Enderman do Minecraft no GTA 6" — o crossover é a
            # denúncia, e listar os jogos que podem aparecer seria uma lista
            # sem fim; o verbo é o que se repete.
            (r"\bcolocaram\b|\bbotaram\b|\bput .{0,24} in (gta|the game)\b", 3),
            (r"\bcrossover\b", 3),
            (r"\bque porra foi essa\b|\bwhat the (hell|fuck)\b", 2),
        ],
        "defaults": {**_NARRA, "angle": "curiosidade"},
    },
    "curiosidade": {
        "label": "Curiosidade e detalhe",
        "hint": "Detalhe de produção, item raro, coisa que passa batido — narra como curiosidade",
        "patterns": [
            (r"\bdetail(s)?\b", 3), (r"\bdetalhe", 3), (r"\bsabia que\b", 4),
            (r"\bdid you know\b", 4), (r"\brepare\b", 2), (r"\bnotice[ds]?\b", 2),
            (r"\blegendar(y|ia|ias|io)\b", 3), (r"\bunique\b", 2), (r"\brar[oa]s?\b", 2),
            (r"\bbest\b", 1), (r"\bmelhor(es)?\b", 1), (r"\binsan[eo]\b", 1),
            (r"\bdon'?t miss\b", 3), (r"\bn(ã|a)o perca\b", 3),
        ],
        "defaults": {**_NARRA, "angle": "curiosidade"},
    },
    "tutorial": {
        "label": "Tutorial e localização",
        "hint": "Como chegar, onde achar, passo a passo",
        "patterns": [
            (r"\bhow to\b", 4), (r"\bcomo (fazer|pegar|achar|conseguir)\b", 4),
            (r"\btutorial\b", 4), (r"\bpasso a passo\b", 4), (r"\bguide|guia\b", 3),
            (r"\blocation\b", 3), (r"\blocaliza(ç|c)(ã|a)o\b", 3),
            (r"\bwhere to find\b", 4), (r"\bonde (fica|achar|encontrar)\b", 4),
        ],
        "defaults": {**_NARRA, "angle": "tutorial"},
    },
    "noticia": {
        "label": "Notícia e anúncio",
        "hint": "Trailer, data, patch oficial, declaração do estúdio",
        "patterns": [
            (r"\btrailer\b", 4), (r"\bannounce[ds]?\b", 4), (r"\banunci(ou|ado)\b", 4),
            (r"\brelease date\b", 4), (r"\bdata de lan(ç|c)amento\b", 4),
            (r"\bleak(ed)?\b", 3), (r"\bvazou\b", 3), (r"\bconfirm(ed|ou|ado)\b", 3),
            (r"\bpatch notes\b", 4), (r"\batualiza(ç|c)(ã|a)o\b", 2),
        ],
        "defaults": {**_NARRA, "angle": "contexto", "duration": 45},
    },
    "gameplay": {
        "label": "Gameplay puro",
        "hint": "Jogada boa sem nada a explicar — cartão de título, áudio original, crédito do @",
        "patterns": [
            (r"\bgameplay\b", 3), (r"\bclipe?\b", 1), (r"\bclutch\b", 3),
            (r"\bspeedrun\b", 3), (r"\bmontage\b", 3), (r"\bstream(ing)?\b", 1),
            (r"\bchase|persegui(ç|c)(ã|a)o\b", 2), (r"\bwanted level|estrelas\b", 2),
            (r"\bno commentary\b", 3),
        ],
        # Sem TTS: o áudio do clipe fica, o texto vira cartão no topo e o
        # crédito do autor entra no próprio cartão.
        "defaults": {
            "edit_mode": "textcard",
            "background": "video_fonte",
            "background_fill": "preencher",
            "angle": "auto",
            "title_overlay": True,
            "credit_source": True,
            "keep_audio": True,
            "duration": 60,
            "qa_autofix": False,
        },
    },
}

# tema -> (rótulo, padrões, defaults, briefing para o roteirista)
TEMAS: dict[str, dict] = {
    "gta6": {
        "label": "GTA 6",
        "patterns": [
            (r"\bgta\s*(6|vi)\b", 5), (r"\bgta6\b", 5),
            (r"\bgrand theft auto\s*(6|vi)\b", 5),
            (r"\bleonida\b", 4), (r"\bvice city\b", 3), (r"\brockstar\b", 2),
            (r"\bjason\b", 1), (r"\blucia\b", 1),
        ],
        "defaults": {"niche": "games", "language": "pt-BR"},
        # Entra no `instruction` do job, que o prompt do roteirista trata como
        # prioridade máxima — então ele é escrito como ORDEM DO QUE FAZER, não
        # como lista de ressalvas. A primeira versão dizia "não afirme que é
        # mecânica oficial, não dê data nem versão" e o roteiro saiu dizendo
        # exatamente isso na tela: "o material não informa data nem versão".
        # Uma ressalva entregue ao redator vira texto narrado; o que mantém o
        # roteiro honesto é mandar ele descrever a tela, não avisar o que ele
        # não sabe.
        "briefing": (
            "Conteúdo de GTA 6 (Leonida/Vice City, Rockstar).\n"
            "Narre como quem está mostrando o vídeo para um amigo: diga o que "
            "ACONTECE NA TELA, na ordem em que acontece, com frase curta.\n"
            "O espectador não sabe que existe um post nem um clipe de origem. "
            "Nunca escreva as palavras: post, publicação, material, clipe, "
            "vídeo, fonte, segundo a, suposto, alegação, teria. Nunca comente "
            "o que não dá para saber, nunca cite data, versão ou patch, e "
            "nunca diga que algo 'não está confirmado' — se não souber a "
            "causa, descreva o efeito e siga.\n"
            "Não invente passo a passo que o vídeo não mostra — se o vídeo "
            "mostra, pode contar."
        ),
    },
    "generico": {
        "label": "Sem tema definido",
        "patterns": [],
        "defaults": {},
        "briefing": "",
    },
}

# Chaves aceitas em `JobInput.categoria`, além de "auto".
KEYS: tuple[str, ...] = tuple(
    [f"{tema}:{tipo}" for tema in TEMAS for tipo in TIPOS] + list(TIPOS)
)


def _score(text: str, patterns) -> tuple[int, list[str]]:
    total = 0
    hits: list[str] = []
    for pattern, weight in patterns:
        found = re.search(pattern, text, re.I)
        if found:
            total += weight
            hits.append(found.group(0).strip().lower())
    return total, hits


def classify(text: str, *, has_video: bool = True) -> Resultado:
    """Lê o texto do post e devolve tema + tipo.

    `has_video` decide só o empate em zero: com footage na mão o seguro é
    `gameplay` (entrega o clipe sem afirmar nada sobre ele); sem footage não
    existe clipe para entregar, então sobra narrar.
    """
    text = text or ""
    tema, tema_score = "generico", 0
    for key, spec in TEMAS.items():
        score, _ = _score(text, spec["patterns"])
        if score > tema_score:
            tema, tema_score = key, score

    best, best_score, best_hits = "", 0, []
    for key, spec in TIPOS.items():
        score, hits = _score(text, spec["patterns"])
        if score > best_score:
            best, best_score, best_hits = key, score, hits

    if not best:
        best = "gameplay" if has_video else "curiosidade"
        motivo = ("nada no texto identifica o clipe; entregando como "
                  f"{TIPOS[best]['label'].lower()} para não inventar")
    else:
        motivo = f"{TIPOS[best]['label']} por: {', '.join(sorted(set(best_hits))[:5])}"

    defaults = {**TEMAS[tema]["defaults"], **TIPOS[best]["defaults"]}
    return Resultado(tema=tema, tipo=best, score=best_score,
                     motivo=motivo, defaults=defaults)


def parse(key: str) -> tuple[str, str]:
    """"gta6:glitch" -> ("gta6", "glitch"); "glitch" -> ("generico", "glitch")."""
    tema, _, tipo = key.partition(":")
    if not tipo:
        tema, tipo = "generico", tema
    if tipo not in TIPOS:
        raise ValueError(f"Tipo desconhecido: {tipo}")
    if tema not in TEMAS:
        raise ValueError(f"Tema desconhecido: {tema}")
    return tema, tipo


def forced(key: str) -> Resultado:
    """A categoria que o usuário escolheu na mão, sem classificar nada."""
    tema, tipo = parse(key)
    return Resultado(tema=tema, tipo=tipo, score=0,
                     motivo="categoria escolhida na mão",
                     defaults={**TEMAS[tema]["defaults"], **TIPOS[tipo]["defaults"]})


def catalog() -> list[dict]:
    """O catálogo para a interface."""
    out = []
    for tema, tspec in TEMAS.items():
        for tipo, spec in TIPOS.items():
            out.append({
                "key": f"{tema}:{tipo}",
                "tema": tema, "tema_label": tspec["label"],
                "tipo": tipo, "label": spec["label"], "hint": spec["hint"],
                "narra": spec["defaults"].get("edit_mode") != "textcard",
                "defaults": {**tspec["defaults"], **spec["defaults"]},
            })
    return out


def probe(url: str, timeout: int = 60) -> dict:
    """Título, descrição e @ do post, SEM baixar o vídeo.

    `--dump-json --skip-download` custa uma requisição; baixar 800MB para
    descobrir que o post diz "easter egg" custa minutos.
    """
    from .ingest import ytdlp_command
    cmd = [*ytdlp_command(), "--no-playlist", "--no-warnings",
           "--skip-download", "--dump-json", url]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        info = json.loads(proc.stdout.splitlines()[0])
    except Exception:
        return {}
    return {
        "title": info.get("title") or "",
        "description": info.get("description") or "",
        "handle": info.get("uploader_id") or info.get("uploader") or "",
    }


def signals(job, probed: dict | None = None) -> str:
    """Todo texto que a classificação pode ler, junto."""
    probed = probed or {}
    from .ingest import is_url
    parts = [
        probed.get("title", ""), probed.get("description", ""),
        job.instruction, job.source if not is_url(job.source) else "",
        job.research if not is_url(job.research) else "",
    ]
    return "\n".join(p for p in parts if p)


def apply_to(job, resultado: Resultado, log=lambda m, level="info": None) -> list[str]:
    """Escreve os defaults da categoria no job, sem passar por cima de escolha.

    Um campo só é tocado se ele ainda está no default do próprio schema: quem
    pediu `caption_position="topo"` pediu, e a categoria não tem o que dizer
    sobre isso. O preço é que escolher na mão exatamente o valor default fica
    indistinguível de não ter escolhido — o que para esses campos ("auto",
    "centro", 0) é a mesma coisa na prática.
    """
    from ..schemas import JobInput

    fixado = set(getattr(job, "fixado", []) or [])
    changed: list[str] = []
    for campo, valor in resultado.defaults.items():
        if campo == "voz" or campo in fixado:
            continue
        meta = JobInput.model_fields.get(campo)
        if meta is None:
            continue
        if getattr(job, campo) != meta.default:
            continue
        setattr(job, campo, valor)
        changed.append(f"{campo}={valor!r}")

    # A marca d'água é o @ de quem postou: a categoria sabe que tem de creditar,
    # só a sonda sabe quem.
    if (resultado.handle and not job.watermark and job.edit_mode != "textcard"
            and "watermark" not in fixado):
        job.watermark = f"@{resultado.handle.lstrip('@')}"
        changed.append(f"watermark={job.watermark!r}")

    # O briefing é orientação para o REDATOR. No textcard não existe redator:
    # a instrução é o texto do cartão, e o que vem depois do "|" é a linha de
    # crédito — anexar o briefing ali imprime o briefing inteiro na tela.
    briefing = TEMAS[resultado.tema]["briefing"] if job.edit_mode != "textcard" else ""
    if briefing and briefing not in job.instruction:
        job.instruction = (job.instruction + "\n\n" + briefing).strip()
        changed.append("instruction+briefing")

    voz = resultado.defaults.get("voz")
    if voz and not job.voice_id and "voice_id" not in fixado:
        resolved = ensure_voice(voz)
        if resolved:
            job.voice_id = resolved
            changed.append(f"voice_id={resolved!r}")

    if changed:
        log(f"Categoria {resultado.categoria}: {resultado.motivo}")
        log("Categoria aplicou: " + ", ".join(changed))
    return changed


def ensure_voice(reference_id: str) -> str | None:
    """O id local da voz do fish.audio, instalando o preset se faltar."""
    from .. import db
    from ..config import settings
    from .voice_presets import find

    for voice in db.list_voices():
        if voice["provider_voice_id"] == reference_id:
            return voice["id"]
    preset = find(reference_id)
    if preset is None:
        return None
    return db.create_voice(
        name=preset["name"], provider="fishaudio",
        provider_voice_id=reference_id,
        settings_json={"fish_model": settings.fishaudio_backend,
                       "note": preset.get("note", "")},
    )
