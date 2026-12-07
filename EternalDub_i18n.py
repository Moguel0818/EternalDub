# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_i18n.py - idiomas da interface.

Como funciona: o texto em portugues (Brasil) e a "chave". tr("Abrir filme...") devolve o proprio texto quando o
idioma e portugues, ou a traducao que esta no arquivo do idioma (pasta `idiomas/`). Se o idioma escolhido nao tiver
uma traducao, usa a do ingles; se nem essa existir, o proprio texto em portugues.

TRADUZIR NAO PRECISA DE PROGRAMACAO: copie idiomas/en.json para idiomas/<codigo>.json (ex.: fr.json), troque
"codigo", "nome" e "tradutores" e traduza o que vem depois dos dois pontos em "textos". O idioma aparece
sozinho em Opcoes > Idioma. Mantenha %s, %d, %.1f, %+d... na MESMA ordem e \\n onde ha quebra de linha.
Para conferir o arquivo: python tests/test_idiomas.py

Translating needs no programming: copy idiomas/en.json to idiomas/<code>.json (e.g. fr.json), change "codigo",
"nome" and "tradutores", and translate the values in "textos". The language shows up by itself in Options >
Language. Keep %s, %d, %.1f, %+d... in the SAME order and \\n wherever there is a line break.
"""
import json
import locale
import os
import sys
from pathlib import Path

VERSAO_IDIOMAS = "1.7.0"

NOME_PT = "Português (Brasil)"
_atual = "pt"
_textos = {}          # traducoes do idioma atual
_textos_en = {}       # traducoes do ingles (usadas quando faltar uma no idioma atual)
_cache = {}           # codigo -> dados do arquivo


def pasta_idiomas():
    """Pasta `idiomas/` ao lado dos arquivos .py (ou dentro do programa empacotado)."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        base = Path(__file__).resolve().parent
    return base / "idiomas"


def _ler(arquivo):
    with open(arquivo, "r", encoding="utf-8") as f:
        dados = json.load(f)
    if not isinstance(dados.get("textos"), dict):
        raise ValueError("falta 'textos'")
    return dados


def descobrir():
    """{codigo: dados} de todos os arquivos da pasta idiomas/ que estiverem validos (os com erro sao ignorados)."""
    achados = {}
    try:
        arquivos = sorted(pasta_idiomas().glob("*.json"))
    except OSError:
        arquivos = []
    for a in arquivos:
        try:
            dados = _ler(a)
        except (OSError, ValueError):
            continue
        codigo = str(dados.get("codigo") or a.stem).strip().lower()
        if codigo and codigo != "pt":
            dados["codigo"] = codigo
            dados["arquivo"] = str(a)
            achados[codigo] = dados
    return achados


def _montar_lista():
    achados = descobrir()
    _cache.clear()
    _cache.update(achados)
    nomes = sorted(((d.get("nome") or c, c) for c, d in achados.items()),
                   key=lambda x: (x[1] != "en", x[0].lower()))          # ingles primeiro, depois por nome
    return (("pt", NOME_PT),) + tuple((c, n) for n, c in nomes)


IDIOMAS = _montar_lista()       # (("pt", "Português (Brasil)"), ("en", "English"), ...)
PASTA_OK = len(IDIOMAS) > 1     # False: a pasta idiomas/ nao foi encontrada (so o portugues funciona)


def disponiveis():
    return [c for c, _ in IDIOMAS]


def definir(codigo):
    """Escolhe o idioma. Um codigo que nao existe vira portugues."""
    global _atual, _textos, _textos_en
    codigo = (codigo or "pt").lower()
    _atual = codigo if codigo in _cache else "pt"
    _textos = _cache[_atual]["textos"] if _atual != "pt" else {}
    _textos_en = _cache["en"]["textos"] if "en" in _cache else {}


def atual():
    return _atual


def tradutores(codigo=None):
    """Nomes de quem traduziu o idioma (para a janela 'Sobre')."""
    d = _cache.get(codigo or _atual)
    return list(d.get("tradutores") or []) if d else []


def para_codigo(nome):
    """'es_MX.UTF-8' -> 'es'; 'pt_BR' -> 'pt'; 'French_France' -> 'fr'; um idioma sem traducao -> 'en'."""
    v = (nome or "").lower().replace("-", "_")
    por_nome = {"portuguese": "pt", "spanish": "es", "french": "fr", "german": "de", "italian": "it",
                "english": "en", "japanese": "ja", "russian": "ru", "chinese": "zh", "korean": "ko"}
    base = v.split("_")[0].split(".")[0]
    base = por_nome.get(base, base)
    return base if base == "pt" or base in _cache else "en"


def do_sistema():
    """Idioma do sistema se houver traducao dele ('pt' inclui o portugues de Portugal); senao 'en'."""
    for nome in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        v = os.environ.get(nome, "")
        if v:
            return para_codigo(v.split(":")[0])
    try:
        v = locale.getlocale()[0] or ""
    except Exception:
        v = ""
    return para_codigo(v) if v else "pt"


def _traduzir(texto):
    if _atual == "pt":
        return texto
    t = _textos.get(texto)
    return t if t is not None else _textos_en.get(texto, texto)


def tr(texto):
    """
    Traduz um texto da interface (a chave e o texto em portugues). 1.7: com o modo SHOW ligado (definir_show), os
    textos do fluxo de musica falam de video/show em vez de clipe/videoclipe (TEXTOS_SHOW e trocar_para_show).
    """
    if not _show:
        return _traduzir(texto)
    outro = TEXTOS_SHOW.get(texto)
    if outro is not None:
        return _traduzir(outro)
    return trocar_para_show(_traduzir(texto))


# ----------------------------------------------------------------- 1.7: SHOW / AO VIVO
# No fluxo de musica, os textos foram escritos para VIDEOCLIPES ("o som do clipe", "padrao de videoclipe"). Num SHOW
# (o video de uma apresentacao e um audio melhor dela) a mesma mensagem fala do VIDEO. Em cada idioma so trocam
# palavras do MESMO genero gramatical (os artigos e as contracoes continuam certos: o clipe -> o video, le clip ->
# le film, der Clip -> der Mitschnitt). Os textos que mudam de sentido (nao so de palavra) ficam em TEXTOS_SHOW, com
# traducao propria.
_show = False
_TROCAS_SHOW = {
    "pt": ((r"\bvideoclipes\b", "shows"), (r"\bvideoclipe\b", "show"), (r"\bVideoclipe\b", "Show"),
           (r"\bclipes\b", "vídeos"), (r"\bclipe\b", "vídeo"), (r"\bClipes\b", "Vídeos"), (r"\bClipe\b", "Vídeo"),
           (r"^Música (%d|\d+)\b", r"Show \1")),
    "en": ((r"\bmusic videos\b", "concert videos"), (r"\bmusic video\b", "concert video"),
           (r"\bMusic videos\b", "Concert videos"), (r"\bMusic video\b", "Concert video"), (r"\bclips\b", "videos"),
           (r"\bclip\b", "video"), (r"\bClips\b", "Videos"), (r"\bClip\b", "Video"), (r"^Music (%d|\d+)\b", r"Show \1")),
    "es": ((r"\bvideoclips\b", "conciertos"), (r"\bvideoclip\b", "concierto"), (r"\bVideoclips\b", "Conciertos"),
           (r"\bVideoclip\b", "Concierto"), (r"\bclips\b", "vídeos"), (r"\bclip\b", "vídeo"), (r"\bClips\b", "Vídeos"),
           (r"\bClip\b", "Vídeo"), (r"^Música (%d|\d+)\b", r"Concierto \1")),
    "fr": ((r"\bclips vidéo\b", "concerts filmés"), (r"\bclip vidéo\b", "concert filmé"), (r"\bvidéoclips?\b", "concert"),
           (r"\bclips\b", "films"), (r"\bclip\b", "film"), (r"\bClips\b", "Films"), (r"\bClip\b", "Film"),
           (r"^Musique (%d|\d+)\b", r"Concert \1")),
    "it": ((r"\bvideoclip\b", "concerto"), (r"\bVideoclip\b", "Concerto"), (r"\bclip\b", "video"), (r"\bClip\b", "Video"),
           (r"^Musica (%d|\d+)\b", r"Concerto \1")),
    "de": ((r"\bMusikvideos\b", "Konzertmitschnitte"), (r"\bMusikvideo\b", "Konzertmitschnitt"),
           (r"\bClip-Ton", "Video-Ton"), (r"\bClipton", "Videoton"), (r"\bOriginal-Clips\b", "Original-Mitschnitts"),
           (r"\bVHS-Clip\b", "VHS-Mitschnitt"), (r"\bClips\b", "Mitschnitts"), (r"\bClip\b", "Mitschnitt"),
           (r"^Musik (%d|\d+)\b", r"Konzert \1")),
}
_TROCAS_COMPILADAS = {}

# textos que, num show, dizem OUTRA coisa (a chave e o texto do videoclipe; o valor, o do show, traduzido a parte)
TEXTOS_SHOW = {
    "Música selecionada": "Show selecionado",
    "Adicionar música (videoclipe)": "Adicionar música (videoclipe ou show)",
    "Começo e fim da música:": "Começo e fim do show:",
    "Preservar a master: seguir o clipe só onde o vídeo corta a música (recomendado)":
    "Preservar o áudio do show: seguir o vídeo só onde ele corta o som (recomendado)",
    "Nunca mexer no volume da música": "Nunca mexer no volume do áudio do show",
    "O fluxo desta faixa, escolhido no assistente de entrada. Dublagem: fala por cima do filme. Música: a mesma "
    "gravação do videoclipe em alta qualidade. Trocar o fluxo apaga a sincronia já medida (cada fluxo mede e monta "
    "de um jeito).":
    "O fluxo desta faixa, escolhido no assistente de entrada. Dublagem: fala por cima do filme. Música: a mesma "
    "gravação do videoclipe em alta qualidade. Show: um áudio melhor da mesma apresentação. Trocar o fluxo apaga a "
    "sincronia já medida (cada fluxo mede e monta de um jeito).",
}


def definir_show(ativo):
    """Liga (ou desliga) os textos de SHOW no fluxo de musica (a faixa de musica em uso e o audio de um show)."""
    global _show
    _show = bool(ativo)


def em_show():
    return _show


def trocar_para_show(texto):
    """O texto (ja traduzido) com as palavras de videoclipe trocadas pelas de show, no idioma atual."""
    regras = _TROCAS_COMPILADAS.get(_atual)
    if regras is None:
        import re
        regras = [(re.compile(a, re.M), b) for a, b in _TROCAS_SHOW.get(_atual, ())]
        _TROCAS_COMPILADAS[_atual] = regras
    for rx, novo in regras:
        texto = rx.sub(novo, texto)
    return texto


def N_(texto):
    """Marca um texto para traducao sem traduzir agora (ele e traduzido depois, com tr())."""
    return texto


def rot_conf(c):
    return {"ALTA": tr("ALTA"), "MEDIA": tr("MÉDIA"), "BAIXA": tr("BAIXA")}.get(c, c)


def rot_metodo(m):
    return {"audio": tr("áudio"), "video": tr("vídeo")}.get(m, m)


def rot_status(s):
    return {"OK": "OK", "VELOCIDADE": tr("VELOCIDADE"), "DERIVA": tr("DERIVA"), "CORTES": tr("CORTES"),
            "BAIXA_CONFIANCA": tr("SEM CORRESPONDÊNCIA")}.get(s, s)


def rot_tipo(t):
    return {"video": tr("vídeo"), "audio": tr("áudio"), "subtitle": tr("legenda"), "attachment": tr("anexo"),
            "data": tr("dados")}.get(t, t)
