"""Categorias: o texto do post decide a montagem."""
from __future__ import annotations

from app.pipeline import categorias as cat
from app.schemas import JobInput

import pytest


def test_classifies_the_real_posts_this_was_built_from():
    """Os textos abaixo são os posts que motivaram o módulo, copiados como
    vieram do X — inclusive o espanhol e os emoji."""
    casos = [
        ("The entire human sacrifice easter egg in GTA VI…", "gta6:easter_egg"),
        ("Os caras ACHARAM um KRAKEN no GTA 6  PQP!", "gta6:easter_egg"),
        ("Haunted Hotel in GTA 6 turns the world into Silent Hill....", "gta6:easter_egg"),
        ("Si logras matar a Pie Grande en GTA VI, te conviertes en una rana.",
         "gta6:easter_egg"),
        ("Why's the incredible hulk in GTA 6 😂😂 #GTA6", "gta6:easter_egg"),
        ("Que PORRA foi ESSA? OS caras colocaram o Enderman do minecraft no GTA 6",
         "gta6:easter_egg"),
        ("This is a 50K money route in GTA 6. Still in shock they didn't patch these.",
         "gta6:glitch"),
        ("3 MORE INSTANT Legendary Weapons in GTA 6", "gta6:curiosidade"),
        # "secret" pesa para easter egg e "legendary/unique/don't miss" pesam
        # mais para curiosidade; as duas narram igual, então o desempate aqui
        # muda o rótulo e não o vídeo.
        ("DON'T MISS THIS SECRET UNIQUE LEGENDARY RIFLE IN GTA 6", "gta6:curiosidade"),
    ]
    for texto, esperado in casos:
        assert cat.classify(texto).categoria == esperado, texto


def test_a_clip_nothing_identifies_is_delivered_as_gameplay():
    """O fallback não pode ser narrar.

    Narrar um clipe que o texto não explica é pedir para o roteirista inventar
    o que está acontecendo — foi exatamente assim que saiu um short dizendo
    'faltam identificação do estúdio e data do clipe'. Sem sinal, entrega-se o
    clipe com o crédito e pronto.
    """
    result = cat.classify("An Influencer Gets Swallowed by a Python in GTA VI!")
    assert result.tipo == "gameplay"
    assert result.score == 0
    assert result.defaults["edit_mode"] == "textcard"


def test_without_footage_there_is_nothing_to_deliver_silently():
    result = cat.classify("um tema qualquer sem palavra-chave", has_video=False)
    assert result.tipo == "curiosidade"
    assert result.defaults["edit_mode"] == "narrar_por_cima"


def test_the_theme_is_read_apart_from_the_treatment():
    result = cat.classify("easter egg escondido no jogo")
    assert result.tema == "generico" and result.tipo == "easter_egg"
    assert cat.classify("easter egg em Leonida, GTA 6").tema == "gta6"


def test_narration_categories_keep_the_caption_small_and_low():
    for tipo in ("glitch", "easter_egg", "curiosidade", "tutorial", "noticia"):
        defaults = cat.TIPOS[tipo]["defaults"]
        assert defaults["caption_position"] == "baixo"
        assert defaults["caption_size"] == 52
        assert defaults["watermark_position"] == "topo_direita"


def test_source_footage_categories_do_not_let_qa_rewrite_the_picture():
    """O autofix já trocou a gameplay de um job por um gradiente para "resolver"
    barras pretas queimadas no fonte, e o QA aprovou — gradiente não tem barra.
    Em clipe de terceiro o conteúdo é o próprio vídeo; a métrica não manda nele."""
    for tipo, spec in cat.TIPOS.items():
        if spec["defaults"].get("background") == "video_fonte":
            assert spec["defaults"]["qa_autofix"] is False, tipo


def test_parse_accepts_both_shapes_and_refuses_junk():
    assert cat.parse("gta6:glitch") == ("gta6", "glitch")
    assert cat.parse("glitch") == ("generico", "glitch")
    with pytest.raises(ValueError):
        cat.parse("gta6:nao_existe")
    with pytest.raises(ValueError):
        cat.parse("tema_que_nao_existe:glitch")


def test_apply_writes_the_defaults_into_the_job():
    job = JobInput(source_type="video", attachments=["upl_x"])
    result = cat.classify("easter egg no GTA 6")
    cat.apply_to(job, result)
    assert job.edit_mode == "narrar_por_cima"
    assert job.angle == "curiosidade"
    assert job.caption_position == "baixo" and job.caption_size == 52
    assert job.background == "video_fonte" and job.background_fill == "preencher"
    assert job.niche == "games"
    assert job.qa_autofix is False
    assert "Leonida" in job.instruction


def test_apply_does_not_overwrite_what_the_user_chose():
    """Quem escolheu escolheu: a categoria preenche lacuna, não corrige gosto."""
    job = JobInput(source_type="video", attachments=["upl_x"],
                   caption_position="topo", edit_mode="textcard",
                   watermark="@eu")
    cat.apply_to(job, cat.classify("easter egg no GTA 6"))
    assert job.caption_position == "topo"
    assert job.edit_mode == "textcard"
    assert job.watermark == "@eu"
    # o que ficou no default continua vindo da categoria
    assert job.niche == "games"


def test_the_handle_of_the_post_becomes_the_watermark():
    from dataclasses import replace
    job = JobInput(source_type="video", attachments=["upl_x"])
    result = replace(cat.classify("easter egg no GTA 6"), handle="xGarbett")
    cat.apply_to(job, result)
    assert job.watermark == "@xGarbett"


def test_a_gameplay_job_credits_in_the_card_not_in_a_watermark():
    """No textcard o crédito vai no próprio cartão ("Video by @X"), então uma
    marca d'água por cima seria o mesmo @ duas vezes na tela."""
    from dataclasses import replace
    job = JobInput(source_type="video", attachments=["upl_x"])
    result = replace(cat.classify("gameplay clipe"), handle="RocM301")
    cat.apply_to(job, result)
    assert job.edit_mode == "textcard"
    assert job.watermark == ""
    assert job.credit_source is True


def test_forced_category_skips_classification():
    result = cat.forced("gta6:gameplay")
    assert result.tipo == "gameplay" and result.tema == "gta6"
    assert result.score == 0


def test_the_catalog_says_which_categories_narrate():
    por_key = {item["key"]: item for item in cat.catalog()}
    assert por_key["gta6:gameplay"]["narra"] is False
    assert por_key["gta6:easter_egg"]["narra"] is True
    assert por_key["gta6:glitch"]["tema_label"] == "GTA 6"


def test_the_theme_briefing_does_not_hand_the_writer_its_own_disclaimers():
    """O briefing entra no prompt como "prioridade máxima".

    Escrito como lista de ressalvas, ele vira texto narrado: a primeira versão
    pedia "não dê data nem versão" e o short saiu dizendo "o material não
    informa data nem versão" na tela. Aqui a regra fica presa por teste: o
    briefing manda descrever a tela e proíbe nomear a origem.
    """
    briefing = cat.TEMAS["gta6"]["briefing"]
    assert "ACONTECE NA TELA" in briefing
    for palavra in ("post", "publicação", "material", "clipe", "suposto"):
        assert palavra in briefing, "a palavra proibida tem de estar listada"
    assert "Nunca escreva as palavras" in briefing


def test_a_gameplay_job_keeps_its_instruction_exactly_as_written():
    """No textcard a instrução É o texto do cartão, e o que vem depois do "|"
    é a linha de crédito. Anexar o briefing do tema ali imprimiria o briefing
    inteiro embaixo do título, dentro do crédito."""
    texto = "GTA 6: ele achou a base secreta | Video by @MarioNawfal (X)"
    job = JobInput(source_type="video", attachments=["upl_x"], instruction=texto)
    cat.apply_to(job, cat.forced("gta6:gameplay"))
    assert job.instruction == texto
    assert job.edit_mode == "textcard"


def test_a_field_the_user_edited_is_never_rewritten_by_the_category():
    """Uma edição para o valor que também é o default do schema não pode ser
    desfeita.

    `background_fill` tem default "desfoque". Trocar "preencher" para
    "desfoque" na mão deixava o campo igual ao default, a categoria lia isso
    como "ninguém escolheu" e devolvia "preencher" no render seguinte — a
    edição sumia sem erro nenhum, e o vídeo saía com o enquadramento antigo.
    """
    job = JobInput(source_type="video", attachments=["upl_x"],
                   background_fill="desfoque", fixado=["background_fill"])
    cat.apply_to(job, cat.classify("easter egg no GTA 6"))
    assert job.background_fill == "desfoque"
    # o resto, que ninguém fixou, continua vindo da categoria
    assert job.background == "video_fonte"


def test_pinning_also_protects_the_voice_and_the_watermark():
    from dataclasses import replace
    job = JobInput(source_type="video", attachments=["upl_x"],
                   fixado=["voice_id", "watermark"])
    result = replace(cat.classify("easter egg no GTA 6"), handle="xGarbett")
    cat.apply_to(job, result)
    assert job.voice_id is None
    assert job.watermark == ""
