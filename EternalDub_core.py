# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_core.py - nucleo do EternalDub (tudo que NAO e interface grafica).

  * le as faixas dos arquivos (ffprobe);
  * le o audio LEVE so para analise (mono 8 kHz): trechos com salto direto para detectar,
    e a onda completa em segundo plano, com progresso e cache (o filme UHD so e lido uma vez);
  * detecta o atraso (usa o detectar_atraso.py; analise rapida por trechos);
  * monta o MKV final SEM RECODIFICAR (FFmpeg com -c copy), na ordem de faixas escolhida (Organizacao),
    com legendas externas (LegendaExterna) se houver;
  * verifica se os fluxos originais do filme continuam identicos (hash).

A unica conversao que existe e opcional, e so na DUBLAGEM (vira FLAC, sem perdas):
  * corrigir a VELOCIDADE (ex.: PAL 25 fps -> 23,976 fps);
  * sincronizar TRECHO POR TRECHO, quando as versoes tem cortes diferentes (mapear()).
O video e as faixas do filme nunca sao tocados.

VIDEOCLIPES: a "dublagem" pode ser uma MUSICA (Dublagem.tipo = "musica"): o FLAC/MP3 em alta qualidade no lugar do
som ruim do clipe. A velocidade e corrigida como numa fita (reamostrando: o tempo fica exato e o som nao ganha
artefatos) e a musica termina junto com o video. Veja EternalDub_musica.py.

1.6 - DOIS FLUXOS SEPARADOS (EternalDub_fluxo.py): cada faixa adicionada e DUBLAGEM ou MUSICA, escolhido pela pessoa
no assistente de entrada, e cada operacao daqui pertence a um fluxo (fluxo.exigir): a medicao, o mapa e a montagem
de um fluxo nunca rodam numa faixa do outro. Na MUSICA:
  * a sincronia vem do alinhamento guiado por referencia (EternalDub_alinhamento.py): cortes so com prova dos dois
    lados; defeitos da fita nao cortam a master; musica repetitiva nao vira "cortes";
  * a master e lida inteira, conferida, e montada amostra a amostra (EternalDub_master.py); sem correcao de
    velocidade, cada amostra do arquivo final e uma amostra da master;
  * o idioma de cada faixa e escrito no arquivo final e conferido depois (idiomas_planejados, conferir_idiomas).
"""
import hashlib
import codecs
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, asdict, replace
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from EternalDub_i18n import tr, N_
import detectar_atraso as da
import EternalDub_musica as musica
import EternalDub_alinhamento as alinhamento
import EternalDub_master as master
import EternalDub_fluxo as fluxo
import EternalDub_camadas as camadas
import EternalDub_mpls as mpls
import EternalDub_video as video_mod
import EternalDub_legendas as legendas_mod

VERSAO_NUCLEO = "1.7.0"
for _mod, _ver in ((da, "VERSAO_DETECTOR"), (musica, "VERSAO_MUSICA"), (alinhamento, "VERSAO_ALINHAMENTO"),
                   (video_mod, "VERSAO_VIDEO"), (legendas_mod, "VERSAO_LEGENDAS"),
                   (master, "VERSAO_MASTER"), (fluxo, "VERSAO_FLUXO"), (camadas, "VERSAO_CAMADAS"),
                   (mpls, "VERSAO_MPLS")):
    if getattr(_mod, _ver, None) != VERSAO_NUCLEO:
        raise ImportError(tr("%s (versão %s) e EternalDub_core.py (versão %s) não combinam.\nArquivo encontrado: %s")
                          % (os.path.basename(getattr(_mod, "__file__", "?")), getattr(_mod, _ver, tr("antiga")),
                             VERSAO_NUCLEO, getattr(_mod, "__file__", "?")))

CRIAR_SEM_JANELA = 0x08000000 if sys.platform == "win32" else 0
CACHE_DIR = Path.home() / ".eternaldub" / "cache"
ENV_BASE = 80                                  # amostras por ponto do envelope (10 ms a 8 kHz)
ENV_RATE = da.SR_AUDIO / ENV_BASE              # pontos de envelope por segundo (100)
Cancelado = da.Cancelado


# ----------------------------------------------------------------- ferramentas
def pasta_do_programa():
    """Pasta onde o EternalDub esta: a do .exe (programa empacotado) ou a dos arquivos .py."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _candidatos_ffmpeg(nome):
    """
    Onde procurar o FFmpeg alem do PATH. Devolve (proprios, comuns):
      proprios: a pasta do proprio EternalDub (quem baixa o ffmpeg.exe e o ffprobe.exe e os coloca ao lado
                do EternalDub.exe nao precisa mexer em nada);
      comuns:   pastas onde o winget e outras instalacoes costumam deixa-lo no Windows (o PATH de um
                programa que ja estava aberto nao enxerga uma instalacao feita depois).
    """
    exe = nome + (".exe" if sys.platform == "win32" else "")
    base = pasta_do_programa()
    proprios = [base / exe, base / "ffmpeg" / exe, base / "ffmpeg" / "bin" / exe, base / "bin" / exe]
    comuns = []
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            comuns.append(Path(local) / "Microsoft" / "WinGet" / "Links" / exe)
            try:
                comuns += sorted((Path(local) / "Microsoft" / "WinGet" / "Packages").glob(
                    "Gyan.FFmpeg*/ffmpeg-*/bin/" + exe), reverse=True)
            except OSError:
                pass
        for raiz in (os.environ.get("ProgramFiles", r"C:\Program Files"), "C:\\"):
            comuns += [Path(raiz) / "ffmpeg" / "bin" / exe, Path(raiz) / "ffmpeg" / exe]
    return [str(x) for x in proprios], [str(x) for x in comuns]


@dataclass
class Ferramentas:
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"

    def aplicar(self):
        da.FFMPEG, da.FFPROBE = self.ffmpeg, self.ffprobe


def achar_ferramentas(salvas=None):
    """Caminho salvo nas opcoes > pasta do programa > PATH > pastas comuns do Windows."""
    salvas = salvas or {}
    f = Ferramentas()
    for nome in ("ffmpeg", "ffprobe"):
        salvo = salvas.get(nome) or ""
        proprios, comuns = _candidatos_ffmpeg(nome)
        if salvo and (os.path.isfile(salvo) or shutil.which(salvo)):
            escolhido = salvo
        else:
            escolhido = (next((c for c in proprios if os.path.isfile(c)), None) or shutil.which(nome)
                         or next((c for c in comuns if os.path.isfile(c)), None) or nome)
        setattr(f, nome, escolhido)
    f.aplicar()
    return f


def versoes(f):
    """Texto curto com a versao do FFmpeg (ajuda a diagnosticar problemas)."""
    try:
        p = subprocess.run([f.ffmpeg, "-version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, creationflags=CRIAR_SEM_JANELA, timeout=15)
        linha = p.stdout.decode("utf-8", "replace").strip().splitlines()[0]
        return " ".join(linha.split()[:3])
    except Exception:
        return "ffmpeg (?)"


def ffmpeg_ok(f):
    return bool(shutil.which(f.ffmpeg) or os.path.isfile(f.ffmpeg)) and \
           bool(shutil.which(f.ffprobe) or os.path.isfile(f.ffprobe))


# ----------------------------------------------------------------- arquivos e faixas
@dataclass
class Faixa:
    idx: int            # indice do fluxo no arquivo
    tipo: str           # video / audio / subtitle / attachment ...
    codec: str = ""
    canais: int = 0
    idioma: str = ""
    titulo: str = ""
    pos: int = 0        # posicao dentro do proprio tipo (0 = primeira faixa de audio, etc.)
    inicio: float = 0.0     # onde a faixa comeca (s)
    duracao: float = 0.0    # duracao DA FAIXA (s); 0 = desconhecida (usa a do arquivo)
    disposicao: dict = field(default_factory=dict)   # marcas da faixa: default, forced, comment...
    nome_arquivo: str = ""  # anexo do MKV (fonte, capa...): nome do arquivo anexado
    mime: str = ""          # anexo do MKV: tipo do arquivo (image/webp, font/ttf...)
    largura: int = 0        # video: tamanho da imagem gravada (pixels)
    altura: int = 0
    proporcao: str = ""     # video (1.6.2): a proporcao em que ela e MOSTRADA ("16:9", "4:3"...; "" = desconhecida)

    def forcada(self):
        return bool(self.disposicao.get("forced"))

    def capa(self):
        """Imagem fixa embutida (capa do disco, miniatura): o MKV a receberia como uma segunda faixa de video."""
        return self.tipo == "video" and bool(self.disposicao.get("attached_pic"))

    def rotulo(self):
        partes = [self.codec]
        if self.canais:
            partes.append("%dch" % self.canais)
        if self.idioma:
            partes.append(self.idioma)
        if self.titulo:
            partes.append(self.titulo)
        return " | ".join(p for p in partes if p)


@dataclass
class Arquivo:
    caminho: str
    faixas: list = field(default_factory=list)
    duracao: float = 0.0
    inicio: float = 0.0
    tags: dict = field(default_factory=dict)   # tags do arquivo em minusculas (artist, title, album...)

    def do_tipo(self, tipo):
        return [f for f in self.faixas if f.tipo == tipo]

    def fim_audio(self, pos):
        """Ate onde vai o audio da faixa `pos` (s). Uma dublagem de TV pode acabar antes do video."""
        f = self.audios[pos]
        if f.duracao > 0:
            return min(self.duracao, f.inicio + f.duracao) if self.duracao else f.inicio + f.duracao
        return self.duracao

    @property
    def audios(self):
        return self.do_tipo("audio")

    @property
    def videos(self):
        return self.do_tipo("video")

    @property
    def imagens(self):
        """Videos de verdade (sem as capas embutidas)."""
        return [f for f in self.videos if not f.capa()]

    @property
    def legendas(self):
        return self.do_tipo("subtitle")


# marcas que passam do filme para o arquivo final (a de "padrao" e decidida pela organizacao do arquivo)
DISPOSICOES_PRESERVADAS = ("forced", "hearing_impaired", "visual_impaired", "comment", "original", "captions",
                           "descriptions")


def _flt(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def sondar_arquivo(caminho):
    cmd = [da.FFPROBE, "-v", "error", "-show_entries",
           "stream=index,codec_type,codec_name,channels,start_time,duration,width,height,display_aspect_ratio"
           ":stream_tags=language,title,DURATION,artist,album,album_artist,filename,mimetype"
           ":stream_disposition=" + ",".join(("default", "attached_pic") + DISPOSICOES_PRESERVADAS) +
           ":format=duration,start_time:format_tags", "-of", "json", caminho]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           creationflags=CRIAR_SEM_JANELA)
    except FileNotFoundError:
        raise RuntimeError(tr("ffprobe não encontrado. Instale o FFmpeg (ou indique o caminho em Opções)."))
    if p.returncode != 0:
        raise RuntimeError(tr("Não consegui abrir o arquivo:\n%s\n%s") % (caminho, p.stderr.decode("utf-8", "replace")))
    j = json.loads(p.stdout.decode("utf-8", "replace"))
    arq = Arquivo(caminho=caminho, duracao=_flt(j.get("format", {}).get("duration")),
                  inicio=_flt(j.get("format", {}).get("start_time")),
                  tags={str(k).lower(): str(v) for k, v in (j.get("format", {}).get("tags") or {}).items()})
    for s in j.get("streams", []):           # Ogg/Opus guardam artista e titulo na faixa de audio
        if s.get("codec_type") == "audio":
            for k, v in (s.get("tags") or {}).items():
                if str(k).lower() in ("artist", "album", "album_artist", "title"):
                    arq.tags.setdefault(str(k).lower(), str(v))
            break
    contagem = {}
    for s in j.get("streams", []):
        tipo = s.get("codec_type", "")
        tags = s.get("tags", {}) or {}
        pos = contagem.get(tipo, 0)
        contagem[tipo] = pos + 1
        dur = _flt(s.get("duration")) or _segundos(tags.get("DURATION") or tags.get("duration") or "")
        arq.faixas.append(Faixa(idx=int(s.get("index", 0)), tipo=tipo, codec=s.get("codec_name", ""),
                                canais=int(s.get("channels", 0) or 0),
                                idioma=(tags.get("language") or tags.get("LANGUAGE") or "").lower(),
                                titulo=tags.get("title") or tags.get("TITLE") or "", pos=pos,
                                inicio=_flt(s.get("start_time")), duracao=dur,
                                disposicao={k: int(v) for k, v in (s.get("disposition") or {}).items()
                                            if str(v).isdigit()},
                                nome_arquivo=tags.get("filename") or tags.get("FILENAME") or "",
                                mime=tags.get("mimetype") or tags.get("MIMETYPE") or "",
                                largura=int(s.get("width", 0) or 0), altura=int(s.get("height", 0) or 0),
                                proporcao=_proporcao_sondada(s) if tipo == "video" else ""))
    return arq


def _proporcao_sondada(s):
    """A proporcao em que o video e mostrado ('16:9'), pelo ffprobe; sem ela, a da imagem (pixels quadrados)."""
    p = normalizar_proporcao(s.get("display_aspect_ratio") or "")
    if not p and s.get("width") and s.get("height"):
        p = normalizar_proporcao("%d:%d" % (int(s["width"]), int(s["height"])))
    return p


# ----------------------------------------------------------------- proporcao da imagem (1.6.2)
# Um clipe de TV/VHS (4:3) que chegou esticado em 16:9 (o YouTube ou a captura marcaram errado) volta ao 4:3 so
# mudando a MARCACAO do arquivo: o MKV guarda o tamanho em que a imagem deve ser mostrada, separado da imagem
# gravada. Nada e recodificado: os pacotes de video saem identicos (a verificacao de integridade continua valendo),
# e a marcacao passa para um MP4 feito depois a partir do MKV. Nao corta nem acrescenta bordas: so diz ao player
# a forma certa da tela.
PROPORCOES = [("4:3", N_("4:3 (TV, VHS, clipes até os anos 90)")), ("16:9", N_("16:9 (widescreen, HD)")),
              ("1.85:1", N_("1,85:1 (cinema)")), ("2.39:1", N_("2,39:1 (cinema scope)"))]


def normalizar_proporcao(texto):
    """
    '4:3', '4/3', '4x3', '1.333', '1,85:1', '1.85' -> a proporcao como o FFmpeg aceita ('4:3', '37:20'...); as de
    PROPORCOES ficam com o nome delas ('1.85:1'). '' para vazio, invalido ou absurdo (fora de 0,5 a 4).
    """
    t = str(texto or "").strip().lower().replace(",", ".").replace(" ", "")
    if not t or t in ("0:1", "n/a", "0/1"):
        return ""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(?:[:/x](\d+(?:\.\d+)?))?", t)
    if not m:
        return ""
    try:
        a = Fraction(m.group(1)) / Fraction(m.group(2) or "1")
    except (ZeroDivisionError, ValueError):
        return ""
    if not 0.5 <= a <= 4.0:
        return ""
    for nome, _ in PROPORCOES:
        x, y = nome.split(":")
        if abs(float(a) - float(Fraction(x) / Fraction(y))) < 0.006:
            return nome
    a = a.limit_denominator(1000)
    return "%d:%d" % (a.numerator, a.denominator)


def valor_proporcao(p):
    """'4:3' -> 1.333...; 0.0 se vazia ou invalida."""
    p = normalizar_proporcao(p)
    if not p:
        return 0.0
    x, y = p.split(":")
    return float(Fraction(x) / Fraction(y))


def proporcao_ffmpeg(p):
    """A proporcao em numeros inteiros, como a opcao -aspect do FFmpeg le ('1.85:1' -> '37:20'); '' se invalida."""
    p = normalizar_proporcao(p)
    if not p:
        return ""
    x, y = p.split(":")
    a = (Fraction(x) / Fraction(y)).limit_denominator(1000)
    return "%d:%d" % (a.numerator, a.denominator)


def video_principal(arq):
    """A faixa de video de verdade (nao a capa embutida), ou None."""
    return next((f for f in arq.videos if not f.capa()), None)


def conferir_proporcao(saida, pedida):
    """
    Le o arquivo gerado e confere a proporcao do video (1.6.2). Devolve None se nada foi pedido; senao
    {"pedida", "gravada", "ok"} (ok = mostrada como pedida, com folga de 0,5%).
    """
    pedida = normalizar_proporcao(pedida)
    if not pedida:
        return None
    v = video_principal(sondar_arquivo(saida))
    gravada = v.proporcao if v is not None else ""
    ok = bool(gravada) and abs(valor_proporcao(gravada) / valor_proporcao(pedida) - 1.0) < 0.005
    return {"pedida": pedida, "gravada": gravada, "ok": ok}


def anexos_do_arquivo(arq):
    """Anexos do MKV (fontes das legendas ASS, a capa de um video baixado da internet...)."""
    return [f for f in arq.faixas if f.tipo == "attachment"]


def nome_sugerido(titulo, padrao="Dublagem"):
    """'Herbert Richers - MP3 2.0' -> 'Herbert Richers'."""
    t = re.sub(r"[\s\-_]*\b(MP3|AC3|E-?AC3|DTS(-HD)?|AAC|FLAC|PCM|TRUEHD)\b[\s\-_.0-9]*$", "", titulo or "",
               flags=re.I).strip(" -_")
    return t or padrao


def faixa_ingles(arq):
    for f in arq.audios:
        if f.idioma in ("eng", "en"):
            return f.pos
    return 0


# ----------------------------------------------------------------- idiomas das faixas (1.6)
# O MKV guarda o idioma de cada faixa como um codigo de 3 letras (ISO 639-2, forma bibliografica: "por", "eng",
# "ger", "fre"...); o player mostra o nome do idioma e escolhe a faixa por ele. Uma faixa sem idioma fica "und"
# (indefinido). Ate a 1.5: a musica de um videoclipe saia sempre "und" (um FLAC nao tem idioma, uma captura de VHS
# tambem nao); uma dublagem vinda de um MP4 marcado "und" continuava "und" (o codigo tem 3 letras e passava na
# conferencia); com a interface em outro idioma, toda dublagem sem marca saia "und"; e o idioma das faixas do
# proprio filme nao podia ser corrigido. Agora o idioma e escolhido no assistente de entrada, pode ser corrigido
# em qualquer faixa (Organizacao.idiomas), e sempre gravado normalizado e conferido no arquivo gerado.
IDIOMAS = (("por", N_("Português")), ("eng", N_("Inglês")), ("spa", N_("Espanhol")), ("fre", N_("Francês")),
           ("ita", N_("Italiano")), ("ger", N_("Alemão")), ("jpn", N_("Japonês")), ("kor", N_("Coreano")),
           ("chi", N_("Chinês")), ("rus", N_("Russo")), ("dut", N_("Holandês")), ("swe", N_("Sueco")),
           ("pol", N_("Polonês")), ("tur", N_("Turco")), ("ara", N_("Árabe")), ("hin", N_("Hindi")),
           ("lat", N_("Latim")), ("zxx", N_("Sem letra (instrumental)")), ("mul", N_("Vários idiomas")),
           ("und", N_("Indefinido")))
_APELIDOS_IDIOMA = {
    "pt": "por", "pt-br": "por", "pob": "por", "ptb": "por", "pt-pt": "por", "en": "eng", "es": "spa",
    "esp": "spa", "fr": "fre", "fra": "fre", "it": "ita", "de": "ger", "deu": "ger", "ja": "jpn", "jp": "jpn",
    "ko": "kor", "zh": "chi", "zho": "chi", "ru": "rus", "nl": "dut", "nld": "dut", "sv": "swe", "pl": "pol",
    "tr": "tur", "ar": "ara", "hi": "hin", "la": "lat", "cs": "cze", "ces": "cze", "el": "gre", "ell": "gre",
    "da": "dan", "fi": "fin", "no": "nor", "nb": "nor", "hu": "hun", "he": "heb", "th": "tha", "uk": "ukr",
    "ro": "rum", "ron": "rum", "ca": "cat", "gl": "glg", "eu": "baq", "eus": "baq", "fa": "per", "fas": "per",
    "is": "ice", "isl": "ice", "sk": "slo", "slk": "slo", "hy": "arm", "hye": "arm", "ka": "geo", "kat": "geo",
    "mk": "mac", "mkd": "mac", "ms": "may", "msa": "may", "sq": "alb", "sqi": "alb", "cy": "wel", "cym": "wel",
}


def normalizar_idioma(codigo):
    """
    O codigo de idioma como o MKV espera (3 letras, ISO 639-2): 'pt-BR' -> 'por', 'EN' -> 'eng', 'deu' -> 'ger'.
    Vazio ou que nao e um codigo -> 'und'.
    """
    c = (codigo or "").strip().lower().replace("_", "-")
    if c in _APELIDOS_IDIOMA:
        return _APELIDOS_IDIOMA[c]
    base = c.split("-")[0]
    if base in _APELIDOS_IDIOMA:
        return _APELIDOS_IDIOMA[base]
    return base if len(base) == 3 and base.isascii() and base.isalpha() else "und"


def idioma_definido(codigo):
    """A faixa tem um idioma de verdade? ('und' e vazio nao contam; 'zxx', sem letra, conta: foi uma escolha)."""
    return normalizar_idioma(codigo) != "und"


def nome_do_idioma(codigo):
    """'por' -> 'Português' (traduzido); um codigo fora da lista volta como esta."""
    c = normalizar_idioma(codigo)
    return next((tr(n) for k, n in IDIOMAS if k == c), c)


def fim_do_video(film):
    """Onde a imagem do filme/clipe acaba (s): o fim da primeira faixa de video de verdade, ou a duracao do arquivo."""
    for f in film.imagens:
        if f.duracao > 0:
            fim = f.inicio + f.duracao
            return min(fim, film.duracao) if film.duracao else fim
    return film.duracao


# ----------------------------------------------------------------- audio para ANALISE (leve)
# O audio e lido como mono, 8 kHz, 16 bits (~1 MB por minuto) SO para medir e desenhar a onda.
# O arquivo final nunca usa isto: ele recebe as faixas ORIGINAIS, copiadas sem alteracao.
#
# Onde estava a demora: num remux UHD ~95% dos bytes sao VIDEO, intercalado com o audio no
# disco.  Para tirar o audio do filme inteiro, o FFmpeg precisa ler o arquivo INTEIRO (dezenas
# de GB), nao importa a taxa de amostragem usada.  Por isso:
#   * a DETECCAO le so trechos, pulando direto para eles (trecho());
#   * a ONDA completa e lida uma vez so, em segundo plano, com progresso, e fica guardada
#     (carregar_completo()); varias faixas do mesmo arquivo saem na MESMA leitura.
_TRAVA = threading.Lock()
_MEM = OrderedDict()          # (caminho, pos, ffmpeg) -> audio completo ja carregado (os mais recentes)
_MEM_MAX = 3
_TRECHOS = OrderedDict()      # trechos lidos com salto (cache pequeno)
_EM_ANDAMENTO = {}            # chave -> {"evento": Event, "fracao": float}
_ID_FFMPEG = {}               # nome/caminho do ffmpeg -> identidade (veja _id_ffmpeg)


def _id_ffmpeg():
    """
    Identidade do FFmpeg em uso (caminho real, seguindo atalhos, tamanho e data do programa). Entra na chave de
    todo audio de analise guardado (no disco e na memoria), porque versoes diferentes do FFmpeg poem o MESMO arquivo
    em tempos diferentes quando o audio "comeca antes do zero" por causa do atraso do codec (Opus, AAC em MKV/WebM,
    muito comum em clipes baixados): a 6.x empurra o arquivo todo para frente (+7 ms num Opus) tanto na leitura
    quanto no arquivo final; a 8.x nao empurra. Com uma mesma versao, leitura e arquivo final sempre batem; um audio
    lido por outra versao deixaria a musica ou a dublagem fora por esses milissegundos. Trocou o FFmpeg: le de novo.
    Calculada uma vez por programa aberto (trocar o executavel com o EternalDub aberto vale ao reabrir).
    """
    exe = da.FFMPEG
    ident = _ID_FFMPEG.get(exe)
    if ident is None:
        real = shutil.which(exe) or exe
        try:
            st = os.stat(real)
            ident = "%s|%d|%d" % (os.path.normcase(os.path.realpath(real)), st.st_size, int(st.st_mtime))
        except OSError:
            ident = str(exe)
        _ID_FFMPEG[exe] = ident
    return ident


def _chave(caminho, pos):
    st = os.stat(caminho)
    base = "%s|%d|%d|%d|%d|%s|v4" % (os.path.abspath(caminho), st.st_size, int(st.st_mtime), pos, da.SR_AUDIO,
                                     _id_ffmpeg())
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def arquivo_cache(caminho, pos):
    return CACHE_DIR / (_chave(caminho, pos) + ".s16")


def em_cache(caminho, pos):
    try:
        return arquivo_cache(caminho, pos).is_file()
    except OSError:
        return False


def _do_disco(caminho, pos):
    k = (os.path.abspath(caminho), pos, _id_ffmpeg())
    with _TRAVA:
        if k in _MEM:
            _MEM.move_to_end(k)
            return _MEM[k]
    x = np.fromfile(arquivo_cache(caminho, pos), dtype="<i2")
    with _TRAVA:
        _MEM[k] = x
        while len(_MEM) > _MEM_MAX:
            _MEM.popitem(last=False)
    return x


def _ler_novos(caminho_tmp, inicio_bytes):
    """Le o que o FFmpeg ja escreveu no arquivo temporario a partir de inicio_bytes."""
    try:
        with open(caminho_tmp, "rb") as f:
            f.seek(inicio_bytes)
            dados = f.read()
    except OSError:
        return np.zeros(0, np.int16), inicio_bytes
    n = len(dados) // 2 * 2
    return np.frombuffer(dados[:n], dtype="<i2").copy(), inicio_bytes + n


def _esperar_e_registrar(caminho, posicoes, cancelar, ao_progresso, duracao):
    """
    Se outra parte do programa ja esta lendo estas faixas, espera ela terminar. Depois registra
    as faixas que ainda faltam como "sendo lidas" por quem chamou. Devolve (faltam, registro).
    """
    while True:
        with _TRAVA:
            outros = [_EM_ANDAMENTO[_chave(caminho, p)] for p in posicoes if _chave(caminho, p) in _EM_ANDAMENTO]
            if not outros:
                faltam = [p for p in posicoes if not em_cache(caminho, p)]
                registro = {}
                for p in faltam:
                    registro[p] = {"evento": threading.Event(), "fracao": 0.0}
                    _EM_ANDAMENTO[_chave(caminho, p)] = registro[p]
                return faltam, registro
        while not outros[0]["evento"].wait(0.25):
            if cancelar.is_set():
                raise Cancelado()
            if ao_progresso:
                ao_progresso(outros[0]["fracao"], outros[0]["fracao"] * (duracao or 0))


def _liberar(caminho, registro):
    with _TRAVA:
        for p, reg in registro.items():
            _EM_ANDAMENTO.pop(_chave(caminho, p), None)
            reg["evento"].set()


class LeituraCompleta:
    """
    Leitura COMPLETA de uma ou mais faixas de um arquivo (todas na MESMA passada pelo disco),
    que pode ser PAUSADA e depois CONTINUADA do ponto onde parou: o que ja foi lido fica guardado
    em pedacos no cache, e a continuacao pede ao FFmpeg para pular direto ate la (-ss).
    """

    def __init__(self, caminho, posicoes, codecs=None, duracao=0.0):
        self.caminho = caminho
        self.posicoes = sorted({int(p) for p in posicoes})
        self.codecs = dict(codecs or {})
        self.duracao = float(duracao or 0.0)
        self.amostras = 0                        # amostras ja guardadas (o mesmo em todas as faixas)
        self.segs = {p: [] for p in self.posicoes}
        self._rodada = 0
        self._id = "%d.%x" % (os.getpid(), id(self))

    def concluida(self):
        return all(em_cache(self.caminho, p) for p in self.posicoes)

    def fracao(self):
        return min(1.0, self.amostras / da.SR_AUDIO / self.duracao) if self.duracao else 0.0

    def descartar(self):
        for lista in self.segs.values():
            for arq in lista:
                try:
                    os.remove(arq)
                except OSError:
                    pass
        self.segs = {p: [] for p in self.posicoes}
        self.amostras = 0

    def rodar(self, cancelar=None, ao_progresso=None, ao_parcial=None, ao_cortar=None, intervalo=2.0):
        """
        Le (ou continua lendo) ate o fim e grava o cache. Se `cancelar` for acionado, guarda o
        que ja leu (cortado no mesmo ponto em todas as faixas), chama ao_cortar(amostras_validas)
        e levanta Cancelado; chamar rodar() de novo continua dali.
        """
        cancelar = cancelar or threading.Event()
        faltam, registro = _esperar_e_registrar(self.caminho, self.posicoes, cancelar, ao_progresso, self.duracao)
        for p in self.posicoes:                  # faixas que outra leitura ja terminou
            if p not in faltam and self.segs.get(p):
                for arq in self.segs[p]:
                    try:
                        os.remove(arq)
                    except OSError:
                        pass
                self.segs[p] = []
        if not faltam:
            _liberar(self.caminho, registro)
            return
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._rodada += 1
        inicio = self.amostras / da.SR_AUDIO
        tmp = {p: "%s.%s.%d.part" % (arquivo_cache(self.caminho, p), self._id, self._rodada) for p in faltam}
        cmd = [da.FFMPEG, "-v", "error", "-nostdin", "-nostats", "-y", "-progress", "pipe:1"]
        if any((self.codecs.get(p) or "").lower() == "dts" for p in faltam):
            cmd += da.opcoes_decodificador("dts")   # so o nucleo DTS: mais leve, so para medir
        if inicio > 0:
            cmd += ["-ss", "%.4f" % inicio]        # continua de onde parou (pula direto)
        cmd += ["-i", self.caminho]
        for p in faltam:
            cmd += ["-map", "0:a:%d" % p, "-af", "aresample=async=1:first_pts=0", "-ac", "1",
                    "-ar", str(da.SR_AUDIO), "-c:a", "pcm_s16le", "-f", "s16le", tmp[p]]
        lidos = {p: 0 for p in faltam}
        estado = {"t": 0.0, "ult_prog": 0.0, "ult_parcial": time.monotonic()}

        def entregar_parciais():
            if ao_parcial:
                for p in faltam:
                    novos, lidos[p] = _ler_novos(tmp[p], lidos[p])
                    if len(novos):
                        ao_parcial(p, novos)
            estado["ult_parcial"] = time.monotonic()

        def linha(texto):
            if texto.startswith("out_time_us=") or texto.startswith("out_time_ms="):
                try:
                    estado["t"] = max(estado["t"], int(texto.split("=", 1)[1]) / 1e6)
                except ValueError:
                    return
                agora = time.monotonic()
                total = inicio + estado["t"]
                fr = min(0.999, total / self.duracao) if self.duracao else 0.0
                for reg in registro.values():
                    reg["fracao"] = fr
                if ao_progresso and agora - estado["ult_prog"] >= 0.4:
                    estado["ult_prog"] = agora
                    ao_progresso(fr, total)
                if agora - estado["ult_parcial"] >= intervalo:
                    entregar_parciais()

        sobra = [b""]

        def bloco(dados):
            partes = (sobra[0] + dados).split(b"\n")
            sobra[0] = partes.pop()
            for l in partes:
                linha(l.decode("ascii", "replace").strip())

        try:
            try:
                da._executar(cmd, bloco, cancelar, bloco=4096)
            except Cancelado:
                self._guardar_parcial(faltam, tmp)
                if ao_cortar:
                    ao_cortar(self.amostras)
                raise
            except Exception:
                for arq in tmp.values():
                    try:
                        os.remove(arq)
                    except OSError:
                        pass
                raise
            entregar_parciais()
            for p in faltam:                     # junta os pedacos na ordem e grava o cache final
                self.segs[p].append(tmp[p])
                final = arquivo_cache(self.caminho, p)
                junta = "%s.%s.junta.part" % (final, self._id)
                with open(junta, "wb") as saida:
                    for arq in self.segs[p]:
                        with open(arq, "rb") as f:
                            shutil.copyfileobj(f, saida, 1 << 20)
                os.replace(junta, final)
                for arq in self.segs[p]:
                    try:
                        os.remove(arq)
                    except OSError:
                        pass
                self.segs[p] = []
            if ao_progresso:
                ao_progresso(1.0, self.duracao)
        finally:
            _liberar(self.caminho, registro)

    def _guardar_parcial(self, faltam, tmp):
        tamanhos = []
        for p in faltam:
            try:
                tamanhos.append(os.path.getsize(tmp[p]) // 2)
            except OSError:
                tamanhos.append(0)
        n = min(tamanhos) // ENV_BASE * ENV_BASE if tamanhos else 0
        for p in faltam:
            try:
                if n > 0:
                    with open(tmp[p], "r+b") as f:
                        f.truncate(n * 2)
                    self.segs[p].append(tmp[p])
                elif os.path.exists(tmp[p]):
                    os.remove(tmp[p])
            except OSError:
                pass
        self.amostras += n


def carregar_completo(caminho, posicoes, codecs=None, duracao=0.0, cancelar=None,
                      ao_progresso=None, ao_parcial=None, intervalo_parcial=2.0, devolver=True):
    """
    Audio COMPLETO (mono 8 kHz int16) das faixas `posicoes` do arquivo, numa passada so pelo
    disco, guardado em cache (da 2a vez e instantaneo). Se for cancelada, descarta o que leu.
    """
    leitura = LeituraCompleta(caminho, posicoes, codecs, duracao)
    try:
        leitura.rodar(cancelar, ao_progresso, ao_parcial, None, intervalo_parcial)
    except Cancelado:
        leitura.descartar()
        raise
    return {p: _do_disco(caminho, p) for p in leitura.posicoes} if devolver else {}


def envelope_do_cache(caminho, pos):
    """Onda da faixa completa lida direto do cache no disco (sem guardar o audio na memoria)."""
    mm = np.memmap(arquivo_cache(caminho, pos), dtype="<i2", mode="r")
    try:
        return envelope(mm)
    finally:
        del mm


def trecho(caminho, pos, inicio, duracao, codec="", cancelar=None):
    """
    Audio de um TRECHO (mono 8 kHz int16). Se a faixa completa ja estiver no cache, recorta
    dela; senao pede ao FFmpeg para pular direto ao ponto e ler so aquele pedaco.
    """
    if em_cache(caminho, pos):
        mm = np.memmap(arquivo_cache(caminho, pos), dtype="<i2", mode="r")
        i0 = max(0, int(round(inicio * da.SR_AUDIO)))
        return np.array(mm[i0:i0 + int(round(duracao * da.SR_AUDIO))])
    k = (os.path.abspath(caminho), pos, round(inicio, 3), round(duracao, 3), _id_ffmpeg())
    with _TRAVA:
        if k in _TRECHOS:
            return _TRECHOS[k]
    x = da.ler_pcm(caminho, pos, inicio, duracao, codec, cancelar)
    with _TRAVA:
        _TRECHOS[k] = x
        while len(_TRECHOS) > 48:
            _TRECHOS.popitem(last=False)
    return x


def limpar_cache():
    with _TRAVA:
        _MEM.clear()
        _TRECHOS.clear()
    n = 0
    if CACHE_DIR.exists():
        for f in list(CACHE_DIR.glob("*.s16")) + list(CACHE_DIR.glob("*.npy")) + list(CACHE_DIR.glob("*.part")):
            try:
                f.unlink()
                n += 1
            except OSError:
                pass
    return n


def envelope(pcm):
    """Minimo e maximo a cada 10 ms (para desenhar a onda). Formato: (N, 2) float32."""
    n = len(pcm) // ENV_BASE * ENV_BASE
    if n == 0:
        return np.zeros((0, 2), np.float32)
    x = pcm[:n].reshape(-1, ENV_BASE)
    return np.stack([x.min(axis=1), x.max(axis=1)], axis=1).astype(np.float32) / 32768.0


class EnvelopeIncremental:
    """Monta a onda aos poucos, a medida que o audio vai sendo lido."""

    def __init__(self):
        self.partes = []
        self.resto = np.zeros(0, np.int16)

    def adicionar(self, amostras):
        x = np.concatenate([self.resto, amostras]) if len(self.resto) else amostras
        n = len(x) // ENV_BASE * ENV_BASE
        if n:
            self.partes.append(envelope(x[:n]))
        self.resto = x[n:].copy()

    def valor(self):
        return np.concatenate(self.partes) if self.partes else np.zeros((0, 2), np.float32)

    def truncar(self, n_amostras):
        """Descarta o que passou de n_amostras (usado quando uma leitura pausada guarda menos do que mostrou)."""
        v = self.valor()[:max(0, int(n_amostras) // ENV_BASE)]
        self.partes = [v] if len(v) else []
        self.resto = np.zeros(0, np.int16)


# ----------------------------------------------------------------- deteccao
def resumir(res):
    r = res["r"] * res["extra_r"]
    return {"metodo": res["metodo"], "status": res["status"], "confianca": res["confianca"],
            "atraso_ms": int(round(res["atraso"] * 1000)), "atempo": 1.0 / r,
            "descricao_velocidade": res["escolhido"]["desc"], "deriva_s_por_hora": 3600.0 * (res["extra_r"] - 1.0),
            "grupos": [{"ini": g["ini"], "fim": g["fim"], "atraso_ms": int(round(g["atraso"] * 1000))}
                       for g in res["grupos"]],
            "boas": res["n_boas"], "total": res["n_total"], "z": res["z_mediano"],
            "modo": res.get("modo", "completo"), "lido_filme_s": res.get("lido_filme_s"),
            "lido_dub_s": res.get("lido_dub_s"), "falhas": res.get("falhas", []),
            "tempo_grupos": res.get("tempo_grupos", "dublagem"), "musica": bool(res.get("musica")),
            "fita_ms": res.get("fita_ms"), "motivo": res.get("motivo", ""),
            # 1.6 (musica): o alinhamento guiado por referencia ja traz os pedacos e a prova de cada corte
            "pedacos": [[round(float(v), 4) for v in ped] for ped in res.get("pedacos", [])],
            "atempo_pedacos": float(res.get("atempo", 1.0 / r)),
            "relatorio": relatorio_do_alinhamento(res) if res.get("motor") == "referencia" else None}


def relatorio_do_alinhamento(res):
    """
    O que o alinhamento guiado por referencia provou, para o Registro, a aba Emendas e o projeto:
    cortes (provados), rejeitados (candidatos sem prova: a master segue inteira), defeitos (trechos do clipe sem a
    musica), cobertura (fracao da musica em que o clipe bate com a master), forma_de_onda (a conferencia amostra
    a amostra foi possivel), polaridade (-1: o som do clipe esta invertido) e resto_ms (o que sobra da sincronia).
    """
    return {"cortes": [dict(c) for c in res.get("cortes", [])],
            "rejeitados": [dict(c) for c in res.get("rejeitados", [])],
            "defeitos": [dict(c) for c in res.get("defeitos", [])],
            "cobertura": float(res.get("cobertura", 0.0)), "forma_de_onda": bool(res.get("forma_de_onda")),
            "polaridade": float(res.get("polaridade", 1.0)), "resto_ms": float(res.get("resto_ms", 0.0))}


def _args_deteccao(faixa_dub=0, dur_s=None):
    """Parametros da analise completa (dublagens). Arquivos curtos usam trechos menores (da.janela_para)."""
    return SimpleNamespace(max_offset=180.0, janela=da.janela_para(dur_s) if dur_s else 60.0, tolerancia=80.0,
                           faixa_dub=faixa_dub)


CURTO_S = 4 * 60.0        # mais curto que isto, a analise rapida nao funciona: le tudo (e pouco)


_SONDAS = {}


def _sondar_cache(caminho):
    st = os.stat(caminho)
    k = (os.path.abspath(caminho), st.st_size, int(st.st_mtime))
    if k not in _SONDAS:
        _SONDAS[k] = sondar_arquivo(caminho)
    return _SONDAS[k]


def detectar(film_caminho, film_pos, dub_caminho, dub_pos, cancelar=None, msg=None, prog=None, completo=False,
             completo_se_falhar=False, musica=False, fluxo_da_faixa=None, ao_vivo=False):
    """
    Detecta o atraso pelo FLUXO da faixa (fluxo_da_faixa: 'dublagem' ou 'musica'; `musica=True` e o jeito antigo de
    dizer 'musica'). O resultado leva "fluxo": so pode ser aplicado a faixas desse fluxo (fluxo.conferir_resultado).

    DUBLAGEM. Padrao: analise RAPIDA (le ~4 min do filme, em trechos). Se ela nao achar, devolve status
    BAIXA_CONFIANCA com o motivo; a analise COMPLETA (le os arquivos inteiros) so acontece se pedida (completo=True)
    ou com completo_se_falhar=True. Se as duas faixas completas ja estiverem no cache, usa-as direto (sem ler
    nada). Arquivos curtos (menos de 4 min) sempre usam a analise completa.

    MUSICA (videoclipe). Le os dois arquivos inteiros (sao curtos) e usa o alinhamento guiado por referencia
    (EternalDub_alinhamento): alem do atraso e da velocidade, o resultado ja traz os pedacos e a prova de cada corte.
    ao_vivo (1.7, SHOW): depois, cada pedaco precisa da prova da forma de onda (alinhamento.resultado_ao_vivo); o
    resultado leva "vivo" (pedacos tirados e aparados).
    """
    fluxo_da_faixa = fluxo_da_faixa or (fluxo.MUSICA if musica else fluxo.DUBLAGEM)
    fluxo.exigir(fluxo_da_faixa, "alinhar_referencia" if fluxo_da_faixa == fluxo.MUSICA else "detectar_dublagem")
    res = _detectar(film_caminho, film_pos, dub_caminho, dub_pos, cancelar, msg, prog, completo, completo_se_falhar,
                    fluxo_da_faixa == fluxo.MUSICA, bool(ao_vivo) and fluxo_da_faixa == fluxo.MUSICA)
    res["fluxo"] = fluxo_da_faixa
    return res


def _detectar(film_caminho, film_pos, dub_caminho, dub_pos, cancelar, msg, prog, completo, completo_se_falhar,
              musica, ao_vivo=False):
    cancelar = cancelar or threading.Event()
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    fa, fd = _sondar_cache(film_caminho), _sondar_cache(dub_caminho)
    if film_pos >= len(fa.audios) or dub_pos >= len(fd.audios):
        raise RuntimeError(tr("Faixa de áudio inexistente."))
    cf, cd = fa.audios[film_pos].codec, fd.audios[dub_pos].codec
    fim_f, fim_d = fa.fim_audio(film_pos), fd.fim_audio(dub_pos)
    if fim_d and fim_f and fim_d < fim_f - 120 and not musica:      # (uma musica mais curta que o video e normal)
        msg(tr("Aviso: a faixa da dublagem termina em %s, mas o filme vai até %s (dublagem incompleta ou de "
               "versão cortada?).") % (da.mmss(fim_d), da.mmss(fim_f)))
    if em_cache(film_caminho, film_pos) and em_cache(dub_caminho, dub_pos):
        completo = True
    if musica or (fim_f and fim_d and min(fim_f, fim_d) < CURTO_S):
        completo = True
    if not completo:
        res, motivo = da.detectar_rapido(
            lambda t0, d: trecho(film_caminho, film_pos, t0, d, cf, cancelar),
            lambda t0, d: trecho(dub_caminho, dub_pos, t0, d, cd, cancelar),
            fim_f, fim_d, msg=msg, prog=lambda f: prog(int(f * 100)))
        if res is not None:
            res["faixa_dub"] = dub_pos
            return resumir(res)
        if not completo_se_falhar:
            return {"metodo": "audio", "status": "BAIXA_CONFIANCA", "confianca": "BAIXA", "atraso_ms": 0,
                    "atempo": 1.0, "descricao_velocidade": "", "deriva_s_por_hora": 0.0, "grupos": [],
                    "boas": 0, "total": 0, "z": 0.0, "modo": "rapido", "motivo": motivo,
                    "lido_filme_s": None, "lido_dub_s": None, "falhas": []}
        msg(tr("A análise rápida não foi suficiente (%s). Lendo os arquivos inteiros "
               "(em UHD pode levar vários minutos; o resultado fica guardado)...") % motivo)
    a = carregar_completo(film_caminho, [film_pos], {film_pos: cf}, fa.duracao, cancelar,
                          ao_progresso=lambda f, s: prog(int(f * 60)))[film_pos]
    b = carregar_completo(dub_caminho, [dub_pos], {dub_pos: cd}, fd.duracao, cancelar,
                          ao_progresso=lambda f, s: prog(60 + int(f * 30)))[dub_pos]
    if musica:
        msg(tr("Alinhando a música pelo som do clipe (continuidade primeiro; um corte só vale com prova dos dois "
               "lados)..."))
        xa, xb = a.astype(np.float32) / 32768.0, b.astype(np.float32) / 32768.0
        res = da.analisar_musica(xa, xb, faixa_dub=dub_pos, cancelar=cancelar, prog=lambda f: prog(90 + int(9 * f)))
        if ao_vivo:                                            # 1.7: show: cada pedaco com a prova da onda
            msg(tr("Conferindo cada pedaço pela forma de onda (onde o áudio do show não está, fica o som do "
                   "vídeo)..."))
            res = alinhamento.resultado_ao_vivo(res, xa, xb, cancelar=cancelar)
        out = resumir(res)
        out["vivo"] = res.get("vivo")
        out["ao_vivo"] = bool(ao_vivo)
        return out
    msg(tr("Comparando as duas faixas inteiras..."))
    fa_ = da.caracteristicas_audio(a.astype(np.float32) / 32768.0)
    fb_ = da.caracteristicas_audio(b.astype(np.float32) / 32768.0)
    prog(95)
    return resumir(da.analisar("audio", fa_, fb_, da.TAXA_AUDIO,
                               _args_deteccao(dub_pos, min(len(a), len(b)) / da.SR_AUDIO)))


def detectar_video(arquivo_filme, arquivo_dub, msg=None, cancelar=None, fluxo_da_faixa=fluxo.DUBLAGEM):
    fluxo.exigir(fluxo_da_faixa, "detectar_video")
    res = _detectar_video(arquivo_filme, arquivo_dub, msg, cancelar)
    res["fluxo"] = fluxo_da_faixa
    return res


def _detectar_video(arquivo_filme, arquivo_dub, msg=None, cancelar=None):
    if msg:
        msg(tr("Lendo o vídeo do filme (UHD pode levar muito tempo)..."))
    a = da.caracteristicas_video(da.carregar_video(arquivo_filme, cancelar))
    if msg:
        msg(tr("Lendo o vídeo da dublagem..."))
    b = da.caracteristicas_video(da.carregar_video(arquivo_dub, cancelar))
    return resumir(da.analisar("video", a, b, da.TAXA_VIDEO, _args_deteccao()))


def _energia_10ms(pcm):
    """RMS a cada 10 ms (80 amostras a 8 kHz) do audio leve de analise."""
    n = len(pcm) // ENV_BASE * ENV_BASE
    if n == 0:
        return np.zeros(0, np.float32)
    x = np.asarray(pcm[:n], dtype=np.float32).reshape(-1, ENV_BASE) / 32768.0
    return np.sqrt(np.mean(x * x, axis=1))


def mapa_da_musica(r, dur_musica=0.0):
    """
    O resultado de detectar() no fluxo de MUSICA (os pedacos provados pelo alinhamento guiado por referencia) no
    mesmo formato do mapa por trechos das dublagens, para a interface mostrar e aplicar do mesmo jeito.
    """
    pedacos = [list(ped) for ped in r.get("pedacos", [])]
    atempo = float(r.get("atempo_pedacos", r.get("atempo", 1.0)) or 1.0)
    rel = r.get("relatorio") or {}
    cortes = rel.get("cortes", [])
    trechos = [{"ini": fi, "fim": ff, "atraso": fi - di / atempo, "boas": 1, "z": 0.0} for fi, ff, di in pedacos]
    fim_usado = max((di + (ff - fi) * atempo for fi, ff, di in pedacos), default=0.0)
    return {"pedacos": pedacos, "trechos": trechos, "atempo": atempo, "fluxo": fluxo.MUSICA,
            "cortes": [{"t": c["t"], "delta": c["silencio_s"] - c["salto_s"] / atempo} for c in cortes],
            "concordancia": 100.0 * float(rel.get("cobertura", 0.0)),
            "silencio_s": float(sum(c["silencio_s"] for c in cortes)),
            "removido_s": float(sum(c["salto_s"] for c in cortes if c["salto_s"] > 0)),
            "repetido_s": float(-sum(c["salto_s"] for c in cortes if c["salto_s"] < 0)),
            "inicio_fora_s": float(min((di for _fi, _ff, di in pedacos), default=0.0)),
            "fim_fora_s": float(max(0.0, dur_musica - fim_usado)) if dur_musica else 0.0,
            "centro_ms": float(r.get("atraso_ms", 0)), "relatorio": rel, "status": r.get("status"),
            "confianca": r.get("confianca"), "resultado": r}


def aplicar_alinhamento(d, r, cortar=True):
    """
    Leva para a musica `d` o resultado `r` do alinhamento guiado por referencia (detectar() no fluxo de musica).
      cortar=True:  os pedacos provados (os cortes de edicao do clipe) viram os trechos da faixa;
      cortar=False: um atraso so, o do trecho principal (a master segue inteira; onde o clipe pula, ela sai do lugar).
    A velocidade medida e corrigida como fita. A curva da fita e as pontas medidas com a sincronia antiga deixam de
    valer (medir_fita / medir_pontas de novo). Devolve o mapa (mapa_da_musica). Um resultado do outro fluxo, ou
    uma faixa que nao e musica, levanta FluxoInvalido.
    """
    fluxo.exigir(d.tipo, "alinhar_referencia")
    fluxo.conferir_resultado(d, r)
    m = mapa_da_musica(r, duracao_da_faixa(d))
    d.atempo, d.modo_velocidade = m["atempo"], fluxo.MODO_VELOCIDADE[fluxo.MUSICA]
    d.deriva, d.fita_sinc = None, ""
    d.fade_entrada = d.fade_saida = None
    d.pontas_sinc, d.pontas_info = "", None
    d.relatorio = relatorio_do_alinhamento(m["relatorio"]) if m["relatorio"] else None
    if d.relatorio is not None and r.get("vivo"):
        d.relatorio["vivo"] = r["vivo"]
    if cortar and (len(m["pedacos"]) > 1 or (getattr(d, "ao_vivo", False) and m["pedacos"] and
                                             not _um_atraso_basta(m["pedacos"][0], m["atempo"], r))):
        d.trechos, d.atraso_ms = [list(x) for x in m["pedacos"]], 0
    else:
        d.trechos, d.atraso_ms = None, int(r["atraso_ms"])
    return m


def _um_atraso_basta(ped, atempo, r):
    """
    1.7 (show): um pedaco so pode virar "um atraso" (copia exata) se for exatamente o que o atraso faz: a master desde o
    comeco dela (ou desde o comeco do video) ate o fim dela ou do video, sem nada aparado pela prova da onda.
    """
    fi, ff, di = ped
    aj = int(r["atraso_ms"]) / 1000.0
    if (r.get("vivo") or {}).get("aparados"):
        return False
    return abs(max(0.0, aj) - fi) < 0.01 and abs(max(0.0, -aj) * float(atempo or 1.0) - di) < 0.01


def cortes_dos_pedacos(pedacos, atempo):
    """
    1.6.8: as emendas entre pedacos [[ini_filme, fim_filme, ini_dub], ...] (ini_dub no tempo original):
    [{"t", "delta", "silencio", "remocao"}] (s, tempo do filme; remocao no tempo esticado da dublagem).
    """
    at = float(atempo or 1.0)
    out = []
    for A, B in zip(pedacos, pedacos[1:]):
        dA, dB = A[0] - A[2] / at, B[0] - B[2] / at
        fim_dub_a = A[2] / at + (A[1] - A[0])
        out.append({"t": float(A[1]), "delta": float(dB - dA), "silencio": float(max(0.0, B[0] - A[1])),
                    "remocao": float(max(0.0, B[2] / at - fim_dub_a)), "lo": float(A[1]), "hi": float(B[0])})
    return out


def mapear(film_caminho, film_pos, dub_caminho, dub_pos, atempo=1.0, centro_ms=None, grupos_ms=None,
           cancelar=None, msg=None, prog=None, musica=False, fluxo_da_faixa=None, video=True, ao_vivo=False):
    """
    Sincronia POR TRECHOS, pelo FLUXO da faixa (o resultado leva "fluxo").

    MUSICA: os cortes vem do alinhamento guiado por referencia (os mesmos de detectar()); atempo, centro_ms e
    grupos_ms nao sao usados. Veja mapa_da_musica().

    DUBLAGEM (versoes com cortes diferentes, ou dublagem remontada por quem a publicou):
    Le as duas faixas inteiras (o que ja esta no cache das ondas e instantaneo), mede o atraso a cada
    segundo e devolve os pedacos para montar a dublagem na linha do tempo do filme.
      atempo/centro_ms: velocidade e atraso principal da deteccao (centro_ms=None: mede aqui).
      grupos_ms: atrasos dos trechos vistos na deteccao (so para saber ate onde procurar; 1.6.8: o censo dos atrasos
                 acha os outros sozinho).
      video: 1.6.8: com video no filme e no arquivo da dublagem, as emendas grandes sao conferidas pela imagem
             (EternalDub_video): o quadro exato do corte. O resultado leva "video" (o relatorio).
    Devolve dict: pedacos [[ini_filme, fim_filme, ini_dub(tempo original)]], trechos, cortes, atempo,
    concordancia, silencio_s, removido_s, inicio_fora_s, fim_fora_s.
    """
    fluxo_da_faixa = fluxo_da_faixa or (fluxo.MUSICA if musica else fluxo.DUBLAGEM)
    if fluxo_da_faixa == fluxo.MUSICA:
        r = detectar(film_caminho, film_pos, dub_caminho, dub_pos, cancelar, msg, prog, fluxo_da_faixa=fluxo.MUSICA,
                     ao_vivo=ao_vivo)
        if r["status"] == "BAIXA_CONFIANCA" or not r.get("pedacos"):
            raise RuntimeError(tr("Não encontrei a música no som do clipe."))
        return mapa_da_musica(r, _sondar_cache(dub_caminho).fim_audio(dub_pos))
    fluxo.exigir(fluxo_da_faixa, "mapa_trechos")
    cancelar = cancelar or threading.Event()
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    fa, fd = _sondar_cache(film_caminho), _sondar_cache(dub_caminho)
    if film_pos >= len(fa.audios) or dub_pos >= len(fd.audios):
        raise RuntimeError(tr("Faixa de áudio inexistente."))
    cf, cd = fa.audios[film_pos].codec, fd.audios[dub_pos].codec
    msg(tr("Sincronia por trechos: lendo as duas faixas inteiras (o que já está no cache é instantâneo; "
           "um UHD num HD pode levar vários minutos)..."))
    a = carregar_completo(film_caminho, [film_pos], {film_pos: cf}, fa.duracao, cancelar,
                          ao_progresso=lambda f, s: prog(int(f * 45)))[film_pos]
    b = carregar_completo(dub_caminho, [dub_pos], {dub_pos: cd}, fd.duracao, cancelar,
                          ao_progresso=lambda f, s: prog(45 + int(f * 15)))[dub_pos]
    msg(tr("Medindo o atraso a cada segundo do filme..."))
    fa_ = da.caracteristicas_audio(a.astype(np.float32) / 32768.0)
    fb_ = da.caracteristicas_audio(b.astype(np.float32) / 32768.0)
    if cancelar.is_set():
        raise Cancelado()
    if centro_ms is None:                      # sem deteccao antes: mede o atraso principal e a velocidade
        res = da.analisar("audio", fa_, fb_, da.TAXA_AUDIO,
                          _args_deteccao(dub_pos, min(len(a), len(b)) / da.SR_AUDIO))
        if res["status"] == "BAIXA_CONFIANCA":
            raise RuntimeError(tr("Não encontrei uma correspondência confiável entre a dublagem e o filme."))
        atempo = 1.0 / (res["r"] * res["extra_r"])
        centro_ms = res["atraso"] * 1000.0
        grupos_ms = [g["atraso"] * 1000.0 for g in res["grupos"]]
    r = 1.0 / float(atempo or 1.0)
    alcance = da.MAPA_ALCANCE
    if grupos_ms:                              # os trechos vistos na deteccao cabem na busca (ate 60 s)
        alcance = min(60.0, max(alcance, max(abs(g - centro_ms) for g in grupos_ms) / 1000.0 + 5.0))
    dur_f = fa.fim_audio(film_pos) or len(a) / da.SR_AUDIO
    dur_d = len(b) / da.SR_AUDIO
    # 1.6.8: censo dos atrasos da dublagem inteira (cortes de censura grandes, longe do atraso principal): o mapa
    # passa a examinar tambem as faixas de atraso que o censo viu, venha a sincronia de onde vier (antes, sem os
    # trechos da deteccao, so +-20 s em volta do atraso principal)
    msg(tr("Procurando cortes grandes (trechos da dublagem muito longe do atraso principal)..."))
    alc_censo = da.alcance_do_censo(dur_f, dur_d * r)
    presentes = da.atrasos_presentes(fa_, da.reamostrar(fb_, r), da.TAXA_AUDIO, centro_ms / 1000.0, alc_censo,
                                     cancelar=cancelar, prog=lambda f: prog(60 + int(f * 5)))
    bandas = da.bandas_do_mapa(centro_ms / 1000.0, alcance, presentes)
    janelas = max(1, int((dur_f - da.MAPA_JANELA) / da.MAPA_PASSO))
    if len(bandas) > 1 and janelas * (bandas[-1][1] - bandas[0][0]) * da.TAXA_AUDIO <= da.MAPA_CELULAS_MAX:
        bandas = [(bandas[0][0], bandas[-1][1])]             # cabe: um intervalo continuo so
    longe = [p for p in presentes if abs(p["atraso"] - centro_ms / 1000.0) > alcance]
    if longe:
        msg(tr("   atrasos achados longe do principal: %s") % ", ".join(
            "%+.1f s" % p["atraso"] for p in longe))
    m, r = da.mapa_com_velocidade(fa_, fb_, da.TAXA_AUDIO, r, centro_ms / 1000.0, energia=_energia_10ms(b),
                                  taxa_energia=100.0, dur_filme=dur_f, dur_dub=dur_d, alcance_s=alcance, msg=msg,
                                  prog=lambda f: prog(65 + int(f * 34)), cancelar=cancelar, bandas=bandas)
    atempo = 1.0 / r
    if not m["pedacos"]:
        raise RuntimeError(tr("O mapa por trechos não encontrou nenhum pedaço da dublagem dentro do filme."))
    pedacos = [[round(fi, 4), round(ff, 4), round(ui / r, 4)] for fi, ff, ui in m["pedacos"]]
    m["video"] = []
    vf, vd = video_principal(fa), video_principal(fd)
    if video and len(pedacos) > 1 and vf is not None and vd is not None:
        msg(tr("Conferindo as emendas grandes pela imagem (o vídeo do filme e o da fonte da dublagem)..."))
        try:
            pedacos, m["video"] = video_mod.refinar_pedacos(da.FFMPEG, film_caminho, dub_caminho, pedacos, atempo,
                                                            cancelar, msg, None, vf.pos, vd.pos)
        except video_mod.Cancelado:
            raise Cancelado()
        for linha in video_mod.descrever(m["video"]):
            msg(linha)
        if any(x["ok"] for x in m["video"]):
            m["cortes"] = cortes_dos_pedacos(pedacos, atempo)
    ult = pedacos[-1]
    usado_fim = ult[2] + (ult[1] - ult[0]) / r
    m.update(pedacos=pedacos, atempo=float(atempo), centro_ms=float(centro_ms), fluxo=fluxo_da_faixa,
             silencio_s=float(sum(c["delta"] for c in m["cortes"] if c["delta"] > 0)),
             removido_s=float(-sum(c["delta"] for c in m["cortes"] if c["delta"] < 0)),
             inicio_fora_s=float(pedacos[0][2]), fim_fora_s=float(max(0.0, dur_d - usado_fim)))
    prog(100)
    return m


# ----------------------------------------------------------------- pontas de uma musica (videoclipe)
def _hash_curto(obj):
    t = json.dumps(obj, separators=(",", ":")) if obj else ""
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:12] if t else "-"


def assinatura_sinc(d):
    """A sincronia de `d` resumida num texto: as pontas medidas so valem para a sincronia com que foram medidas."""
    base = "%d|%.9f|%s|%s" % (int(d.atraso_ms), float(d.atempo), d.modo_velocidade, _hash_curto(d.trechos))
    base += "|" + _hash_curto(d.deriva) if d.segue_fita() else ""            # (sem curva: igual a 1.4)
    return base + ("|" + d.pontas_modo if d.pontas_modo != "sempre" else "")  # (1.6: o modo das pontas)


# ----------------------------------------------------------------- a fita de um VHS (videoclipe, 1.5)
def assinatura_fita(d):
    """A curva da fita e medida em volta da velocidade e do modo atuais. O atraso pode mudar: ela vai junto."""
    return "%.9f|%s|%s" % (float(d.atempo), d.modo_velocidade, _hash_curto(d.trechos))


def fita_desatualizada(d):
    """Musica que segue a fita, mas a curva ainda nao foi medida para a velocidade (e os trechos) atuais."""
    return d.eh_musica() and bool(d.seguir_fita) and d.fita_sinc != assinatura_fita(d)


def curva_fita(d):
    """A CurvaFita que a montagem, a previa e a medicao das pontas aplicam a `d` (None: nao segue a fita)."""
    return musica.CurvaFita(d.deriva) if d.segue_fita() else None


def _audio_leve_do_clipe_e_da_musica(film, ref_pos, d, cancelar=None, prog=None, com_polaridade=False):
    """
    O audio leve de analise (mono 8 kHz, float32) do som do clipe e da musica `d` (o que ja esta no cache e
    instantaneo). Se o som do clipe estiver com a polaridade invertida em relacao a master (algumas capturas
    invertem), ele volta desinvertido: as medidas pela forma de onda (fita, pontas) precisam disso.
    com_polaridade (1.6.3): devolve tambem a polaridade encontrada (+1 ou -1).
    """
    prog = prog or (lambda v: None)
    fa, fd = _sondar_cache(film.caminho), _sondar_cache(d.arquivo)
    if ref_pos >= len(fa.audios) or d.faixa >= len(fd.audios):
        raise RuntimeError(tr("Faixa de áudio inexistente."))
    cf, cd = fa.audios[ref_pos].codec, fd.audios[d.faixa].codec
    a = carregar_completo(film.caminho, [ref_pos], {ref_pos: cf}, fa.duracao, cancelar,
                          ao_progresso=lambda f, s: prog(int(f * 45)))[ref_pos]
    b = carregar_completo(d.arquivo, [d.faixa], {d.faixa: cd}, fd.duracao, cancelar,
                          ao_progresso=lambda f, s: prog(45 + int(f * 25)))[d.faixa]
    a, b = a.astype(np.float32) / 32768.0, b.astype(np.float32) / 32768.0
    pol = 1.0
    if alinhamento.polaridade(a, b, pedacos_efetivos(d), d.atempo, da.SR_AUDIO, cancelar) < 0:
        a, pol = -a, -1.0
    return (a, b, pol) if com_polaridade else (a, b)


def medir_fita(film, ref_pos, d, cancelar=None, msg=None, prog=None):
    """
    Mede no clipe (faixa de referencia `ref_pos`) como a velocidade da fita variou ao longo da musica `d`, em volta
    da sincronia atual (EternalDub_musica.medir_fita). Le o audio leve dos dois arquivos (o que ja esta no cache e
    instantaneo). Nao muda `d`: veja aplicar_fita(). O resultado traz 'sinc' e 'atraso_ms' (a base da medida).
    """
    fluxo.exigir(d.tipo, "seguir_fita")
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    a, b = _audio_leve_do_clipe_e_da_musica(film, ref_pos, d, cancelar, prog)
    msg(tr("Medindo a velocidade da fita ao longo da música (compara o clipe com a música a cada segundo)..."))
    pedacos = pedacos_efetivos(d)
    if len(pedacos) > 1:                         # 1.6: com cortes de edicao, a fita tambem e seguida (uma curva so)
        res = alinhamento.medir_fita(a, b, pedacos, d.atempo, da.SR_AUDIO, fim_do_video(film), cancelar)
    else:
        res = musica.medir_fita(a, b, pedacos, d.atempo, da.SR_AUDIO, fim_do_video(film), cancelar)
    if cancelar is not None and cancelar.is_set():
        raise Cancelado()
    res["sinc"] = assinatura_fita(d)
    res["atraso_ms"] = int(d.atraso_ms)
    prog(100)
    return res


def aplicar_fita(d, res):
    """
    Grava em `d` a curva medida (medir_fita) e leva o desvio tipico dela para o Atraso (que continua mostrando onde
    a musica esta, em media). Sem curva (fita estavel ou nao deu para medir), a musica segue sem ela.
    """
    d.deriva = res.get("curva")
    if d.deriva and res.get("ajuste_s"):
        d.atraso_ms = int(res.get("atraso_ms", d.atraso_ms)) - int(round(res["ajuste_s"] * 1000.0))
    d.fita_sinc = res.get("sinc") or assinatura_fita(d)


# ----------------------------------------------------------------- 1.6.1: trechos curtos deslocados (a correcao)
def micro_desvios_da_musica(film, ref_pos, d, cancelar=None, msg=None, prog=None):
    """
    A CORRECAO PELA CONFERENCIA (1.6.1). Com a sincronia ATUAL da musica `d` (pedacos, velocidade, curva da fita),
    procura trechos curtos do clipe em que a musica esta deslocada alguns milissegundos (o som do clipe salta ali:
    quadros perdidos na captura, uma emenda da fita): EternalDub_alinhamento.micro_desvios, com a mesma prova do
    alinhamento (quadro a quadro, dos dois lados, confirmada na banda larga). E a causa de a conferencia final
    achar a musica fora em poucos segundos seguidos. Le o audio leve (o que ja esta no cache e instantaneo).
    Nao muda `d`: veja aplicar_micro(). Devolve dict:
      achados: [{"ini", "fim", "d", ...}] os trechos (s do clipe; d em s: a master toca d mais tarde ali);
      trechos: os pedacos novos (o formato de d.trechos) ou None (nada provado: nao ha o que corrigir assim);
      cortes:  os cortes 'micro' novos, no formato do relatorio do alinhamento;
      sinc:    a sincronia em que foi medido (assinatura_sinc): so vale para ela.
    """
    fluxo.exigir(d.tipo, "alinhar_referencia")
    msg = msg or (lambda m: None)
    a, b = _audio_leve_do_clipe_e_da_musica(film, ref_pos, d, cancelar, prog)     # (o clipe ja desinvertido)
    msg(tr("Procurando, quadro a quadro, trechos curtos do clipe com a música deslocada..."))
    pedacos = pedacos_efetivos(d)
    atr, inis, fins = alinhamento._trilhas_dos_pedacos(pedacos, d.atempo)
    achados, _recusados = alinhamento.micro_desvios(a, b, da.SR_AUDIO, d.atempo, atr, inis, fins, curva_fita(d),
                                                    1.0, cancelar)
    res = {"achados": achados, "trechos": None, "cortes": [], "sinc": assinatura_sinc(d)}
    if not achados:
        return res
    aj = d.atraso_ms / 1000.0
    res["trechos"] = [[round(fi - aj, 6), round(ff - aj, 6), round(di, 6)]
                      for fi, ff, di in alinhamento.pedacos_com_micro(pedacos, d.atempo, achados)]
    for x in achados:                            # (salto_s > 0: a master pula para frente, como no relatorio)
        if not x["ponta_ini"]:
            res["cortes"].append({"t": float(x["ini"]), "salto_s": float(-x["d"] * d.atempo), "silencio_s": 0.0,
                                  "tipo": "micro", "ncc_antes": float(x["s_antes"]), "ncc_depois": float(x["s_dentro"]),
                                  "ganho_antes": float(x["ganho_antes"]), "ganho_depois": float(x["ganho"])})
        if not x["ponta_fim"]:
            res["cortes"].append({"t": float(x["fim"]), "salto_s": float(x["d"] * d.atempo), "silencio_s": 0.0,
                                  "tipo": "micro", "ncc_antes": float(x["s_dentro"]), "ncc_depois": float(x["s_depois"]),
                                  "ganho_antes": float(x["ganho"]), "ganho_depois": float(x["ganho_depois"])})
    res["cortes"].sort(key=lambda c: c["t"])
    return res


def aplicar_micro(d, prop):
    """
    Leva para `d` a correcao de micro_desvios_da_musica(): os pedacos novos (cada trecho deslocado vira um pedaco,
    com um corte 'micro' em cada ponta) e esses cortes no relatorio. A curva da fita continua valendo (ela e da fita
    do clipe, nao dos pedacos); as pontas (fades) sao medidas de novo ao gerar. So vale para a sincronia em que a
    correcao foi medida. Devolve True se mudou `d`.
    """
    if not prop or not prop.get("trechos") or prop.get("sinc") != assinatura_sinc(d):
        return False
    curva_valida = d.segue_fita()
    d.trechos = [list(x) for x in prop["trechos"]]
    if curva_valida:
        d.fita_sinc = assinatura_fita(d)
    rel = dict(d.relatorio or {})
    rel["cortes"] = sorted([dict(c) for c in rel.get("cortes", [])] + [dict(c) for c in prop.get("cortes", [])],
                           key=lambda c: c["t"])
    d.relatorio = rel
    return True


# ----------------------------------------------------------------- 1.6.3: camadas (falas do clipe por cima)
CAMADAS_COBERTURA_MAX = 0.3       # mais que isto do tempo da musica com "sobra": sincronia errada, nao fala
CAMADAS_TRECHO_MAX_S = 60.0


def assinatura_camadas(d, ref_pos):
    """
    O que as camadas medidas dependem: a sincronia da musica (onde a master entra), as pontas (fades) que a montagem
    aplica e a faixa do clipe usada. Mudou: os trechos sao achados de novo (as escolhas feitas continuam valendo).
    """
    fades = [d.fade_entrada, d.fade_saida] if d.tem_fades() else None
    return "%s|%d|%s" % (assinatura_sinc(d), int(ref_pos), _hash_curto(fades))


def camadas_mantidas(d):
    """Os trechos de camada que a pessoa escolheu manter (vazio: a musica e so a master)."""
    if not d.eh_musica() or not d.camadas:
        return []
    return [t for t in d.camadas.get("trechos") or [] if t.get("manter")]


def camadas_valem(d, ref_pos):
    """As camadas de `d` foram achadas com a sincronia, as pontas e a faixa do clipe atuais?"""
    return bool(d.camadas) and d.camadas.get("sinc") == assinatura_camadas(d, ref_pos)


def _sobreposicao(a, b):
    """Quanto dois trechos se cobrem, em fracao do menor (0 a 1)."""
    comum = min(a["fim"], b["fim"]) - max(a["ini"], b["ini"])
    menor = min(a["fim"] - a["ini"], b["fim"] - b["ini"])
    return comum / menor if comum > 0 and menor > 0 else 0.0


def herdar_escolhas(novos, antigos):
    """
    Cada trecho novo que cobre um trecho ja decidido (metade do menor ou mais) herda a escolha dele ("manter") e fica
    marcado como decidido. Os outros vem marcados se forem claros ("claro") e ficam como novos (a pessoa decide).
    """
    for t in novos:
        par = max(antigos or [], key=lambda x: _sobreposicao(t, x), default=None)
        if par is not None and par.get("decidido") and _sobreposicao(t, par) >= 0.5:
            t["manter"], t["decidido"] = bool(par.get("manter")), True
            if par.get("modo") in ("inteiro", "voz"):
                t["modo"] = par["modo"]
        else:
            t["manter"], t["decidido"] = bool(t.get("claro")), False
    return novos


def falas_da_musica(film, ref_pos, d, cancelar=None, msg=None, prog=None):
    """
    1.6.3: procura no som do clipe (faixa `ref_pos`) falas e sons que a master `d` NAO tem
    (EternalDub_camadas.procurar), com a master colocada como vai para o arquivo (pedacos, velocidade, curva da
    fita, fades). Le o audio leve (o que ja esta no cache e instantaneo). Nao muda `d`: veja aplicar_camadas().
    Devolve o dict que vai para d.camadas: sinc, faixa, pol, ganho_db, abaixar, trechos (com "manter" e
    "decidido" herdados das escolhas anteriores) e "novos" (quantos trechos ninguem decidiu ainda).
    """
    fluxo.exigir(d.tipo, "camadas")
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    a, b, pol = _audio_leve_do_clipe_e_da_musica(film, ref_pos, d, cancelar, lambda v: prog(int(0.6 * v)), True)
    msg(tr("Procurando no som do clipe falas e sons que a música não tem..."))
    sr = da.SR_AUDIO
    toc = master.TocadorMusica(b.reshape(-1, 1), sr, pedacos_efetivos(d), d.atempo, curva_fita(d),
                               limite_da_faixa(d, film))
    n = len(a)
    mus = np.zeros(n, np.float32)
    k = min(n, toc.total)
    if k > 0:
        mus[:k] = toc.gerar(0, k)[:, 0]
    if d.tem_fades():
        g = musica.CurvaGanho(d.fade_entrada, d.fade_saida, sr)(0, n)
        if g is not None:
            mus *= g
    if preenche_com_original(d, film):
        # 1.7 (show): onde o audio do show nao tem o trecho, o arquivo leva o som do proprio video: a comparacao e
        # com o que vai para o arquivo, entao esses trechos nao viram "falas que a musica nao tem"
        toc_v = master.TocadorMusica(b.reshape(-1, 1), sr, pedacos_efetivos(d), d.atempo, curva_fita(d),
                                     limite_da_faixa(d, film), transicao_s=master.CRUZA_SHOW_S,
                                     rampas_nas_pontas=True)
        w = 1.0 - toc_v.cobertura(0, n)
        pos_o = faixa_do_original(film, ref_pos, d)
        g_v = 10.0 ** (ganho_do_original(film.caminho, pos_o, d, cancelar) / 20.0) if pos_o is not None else 1.0
        mus = mus * (1.0 - w).astype(np.float32) + a.astype(np.float32) * (g_v * w).astype(np.float32)
    try:
        res = camadas.procurar(a, mus, sr, cancelar, lambda v: prog(60 + int(0.4 * v)))
    except camadas.Cancelado:
        raise Cancelado()
    antes = d.camadas or {}
    trechos = herdar_escolhas(res["trechos"], antes.get("trechos"))
    prog(100)
    # Sobra demais (mais de 30% do tempo em que a musica toca, ou um trecho de mais de um minuto) quase sempre e
    # sincronia errada ou outra versao da musica no clipe, e nao fala: ao gerar, isso nao e perguntado
    com_musica = max(1.0, toc.total / float(sr))
    # (o comeco antes de a master entrar nao conta: ali o clipe vai inteiro, nao e "o clipe nao bate com a musica")
    def _com_master(t):
        return max(0.0, t["fim"] - max(t["ini"], float(t.get("inteiro_s", 0.0))))
    cobertura = sum(_com_master(t) for t in trechos) / com_musica
    suspeito = bool(trechos) and (cobertura > CAMADAS_COBERTURA_MAX or
                                  max(_com_master(t) for t in trechos) > CAMADAS_TRECHO_MAX_S)
    return {"sinc": assinatura_camadas(d, ref_pos), "faixa": int(ref_pos), "pol": float(pol),
            "ganho_db": float(res["ganho_db"]), "abaixar": bool(antes.get("abaixar", True)), "trechos": trechos,
            "novos": sum(1 for t in trechos if not t["decidido"]), "cobertura": round(float(cobertura), 3),
            "suspeito": suspeito}


def aplicar_camadas(d, res, escolhas=None, abaixar=None, modos=None):
    """
    Grava em `d` as camadas achadas (falas_da_musica). escolhas: {indice do trecho: manter (bool)} decididas pela
    pessoa (os trechos citados ficam decididos); abaixar: abaixar a master como o clipe faz (None = como estava);
    modos (1.6.5): {indice: 'inteiro' ou 'voz'}, o que vai antes de a musica entrar (o clipe inteiro ou so a voz).
    """
    c = {k: v for k, v in res.items() if k not in ("novos", "suspeito", "cobertura")}
    c["trechos"] = [dict(t) for t in res.get("trechos") or []]
    for i, manter in (escolhas or {}).items():
        if 0 <= i < len(c["trechos"]):
            c["trechos"][i]["manter"], c["trechos"][i]["decidido"] = bool(manter), True
    for i, modo in (modos or {}).items():
        if 0 <= i < len(c["trechos"]) and modo in ("inteiro", "voz"):
            c["trechos"][i]["modo"] = modo
    if abaixar is not None:
        c["abaixar"] = bool(abaixar)
    d.camadas = c


def especificacao_camadas(film, d):
    """O que a montagem (EternalDub_master.montar_musica) precisa para as camadas de `d` (None: nenhuma)."""
    mantidos = camadas_mantidas(d)
    if not mantidos:
        return None
    c = d.camadas
    return {"filme": film.caminho, "faixa": int(c.get("faixa", 0)), "trechos": mantidos,
            "todos": c.get("trechos") or [], "abaixar": bool(c.get("abaixar", True)),
            "ganho_db": float(c.get("ganho_db", 0.0)), "pol": float(c.get("pol", 1.0))}


_MASTER_PREVIA = {}
_TRAVA_PREVIA = threading.Lock()


def _master_para_previa(d, ferr, cancelar=None):
    """A master inteira (EternalDub_master.ler_master), guardada: ouvir outro trecho da mesma musica e instantaneo."""
    try:
        st = os.stat(d.arquivo)
        chave = (os.path.abspath(d.arquivo), int(d.faixa), st.st_size, int(st.st_mtime), ferr.ffmpeg)
    except OSError:
        chave = None
    with _TRAVA_PREVIA:
        if chave is not None and chave in _MASTER_PREVIA:
            return _MASTER_PREVIA[chave]
    m = master.ler_master(d.arquivo, d.faixa, ferr, cancelar)
    if chave is not None:
        with _TRAVA_PREVIA:
            _MASTER_PREVIA.clear()                    # uma so (uma master de 5 min ocupa uns 100 MB)
            _MASTER_PREVIA[chave] = m
    return m


def previa_camada(film, d, i, ferr, modo="resultado", sr_saida=48000, antes_s=2.0, depois_s=2.0, cancelar=None,
                  abaixar=None):
    """
    1.6.3: o trecho `i` das camadas de `d` como vai ficar (modo 'resultado': a master com a fala do clipe por cima),
    ou como e no clipe (modo 'clipe'), com antes_s/depois_s de folga. Mono float32 na taxa sr_saida (a previa).
    abaixar: None = a escolha guardada em d.camadas. Devolve (audio, tempo do clipe em que ele comeca).
    """
    c = d.camadas or {}
    t = (c.get("trechos") or [])[i]
    m = _master_para_previa(d, ferr, cancelar)
    lim = limite_da_faixa(d, film)
    toc = master.TocadorMusica(m.pcm, m.sr, pedacos_efetivos(d), d.atempo, curva_fita(d), lim)
    total = toc.total
    p0 = max(0, int(round((float(t["ini_r"]) - antes_s) * m.sr)))
    p1 = max(p0 + 1, int(round((float(t["fim_r"]) + depois_s) * m.sr)))
    if modo == "clipe":
        x = master.ler_janelas_do_clipe(film.caminho, int(c.get("faixa", 0)), ferr, m.sr, m.canais, [(p0, p1)],
                                        cancelar)[0]
    else:
        y = np.zeros((p1 - p0, m.canais))
        k1 = min(p1, total)
        if k1 > p0:
            y[:k1 - p0] = toc.gerar(p0, k1).astype(np.float64) / master._escala(m.pcm)
        ganho = musica.CurvaGanho(d.fade_entrada, d.fade_saida, m.sr) if d.tem_fades() else None
        if ganho is not None:
            g = ganho(p0, p1 - p0)
            if g is not None:
                y *= g[:, None]
        espec = especificacao_camadas(film, d) or {}
        espec.update(filme=film.caminho, faixa=int(c.get("faixa", 0)), trechos=[t], todos=c.get("trechos") or [],
                     abaixar=bool(c.get("abaixar", True)) if abaixar is None else bool(abaixar),
                     ganho_db=float(c.get("ganho_db", 0.0)), pol=float(c.get("pol", 1.0)))
        try:
            regioes = master.preparar_camadas(m, toc, ganho, espec, ferr, cancelar)
        except camadas.Cancelado:
            raise Cancelado()
        x, _n = master.aplicar_regioes(y, p0, regioes, 1.0)
    x = np.asarray(x, dtype=np.float64).mean(1)
    x = camadas.reamostrar(x, m.sr, sr_saida)
    F = max(1, int(0.02 * sr_saida))                  # 20 ms de entrada e saida (a previa comeca no meio do som)
    if len(x) > 2 * F:
        x[:F] *= np.linspace(0.0, 1.0, F)
        x[-F:] *= np.linspace(1.0, 0.0, F)
    return np.clip(x, -1.0, 1.0).astype(np.float32), p0 / float(m.sr)


def filtro_fita(atempo, modo):
    """
    Para seguir a fita: (filtro do FFmpeg, k, q). A faixa e decodificada sem mudar a velocidade (ou com atempo, no
    modo 'tempo'), e a velocidade toda (base x curva) e feita pelo TocadorFita: tempo_na_faixa = ini_dub * q +
    (t + deriva(t) - ini_filme) * k.
    """
    a = float(atempo or 1.0)
    base = "aresample=async=1:first_pts=0"
    if modo != "fita" and abs(1.0 / a - 1.0) > 1e-9:
        return base + ",atempo=%.8f" % a, 1.0, 1.0 / a
    return base, a, 1.0


class TocadorFita:
    """
    (Desde a 1.6 as musicas sao montadas pelo EternalDub_master.TocadorMusica, com a master inteira na memoria: o
    mesmo reamostrador, mais cortes de edicao e copia exata. Este tocador, que le a musica em sequencia de um
    pipe, continua para musicas longas demais para a memoria ou com mais de 2 canais.)

    Toca uma musica seguindo a curva da fita, na linha do tempo do FILME. Reamostragem continua
    (EternalDub_musica.ReamostradorFita): sem emendas, o tom acompanha a velocidade como numa fita.
      ler_bytes, canais, sr: a faixa decodificada (float32 intercalado) com filtro_fita(); a saida tem a mesma taxa;
      pedaco: [ini_filme, fim_filme, ini_dub] (o unico; a fita nao e seguida com sincronia por trechos);
      inicio_s: tempo (na faixa decodificada) da 1a amostra que ler_bytes entrega (0 no arquivo final);
      limite_s: a musica para aqui (fim do video), sumindo em 8 ms.
    """

    def __init__(self, ler_bytes, canais, sr, pedaco, atempo, modo, fita, inicio_s=0.0, limite_s=None):
        self.C, self.sr, self.fita = int(canais), int(sr), fita
        self.fi, _ff, di = (float(v) for v in pedaco)
        _, self.k, q = filtro_fita(atempo, modo)
        self.di_q = di * q
        self.inicio = float(inicio_s)
        self.N = int(round(limite_s * self.sr)) if limite_s else None
        # maior taxa de leitura da musica (velocidade base x subida mais rapida da curva): acima de 1, o filtro corta
        # um pouco antes da metade da taxa, para os agudos lidos mais rapido nao dobrarem (aliasing)
        subida = max(0.0, float(np.max(np.diff(fita.d))) / fita.passo) if len(fita.d) > 1 else 0.0
        taxa = self.k * (1.0 + subida)
        self._ler_bytes = ler_bytes
        self.R = musica.ReamostradorFita(self._ler, self.C, corte=min(1.0, 1.0 / taxa) if taxa > 1.001 else 1.0)
        F = max(1, int(round(0.008 * self.sr)))           # 8 ms, como nas emendas do MontadorPedacos
        x = (np.arange(F, dtype=np.float32) + 0.5) / F
        self.F, self.sobe, self.desce = F, np.sin(0.5 * np.pi * x), np.cos(0.5 * np.pi * x)
        self._t0_tocando = self.fonte_s(np.array([0.0]))[0] > 0.0   # a musica ja tocava no tempo 0 do filme

    def _ler(self, n):
        nb, dados = n * 4 * self.C, bytearray()
        while len(dados) < nb:
            parte = self._ler_bytes(nb - len(dados))
            if not parte:
                break
            dados += parte
        k = len(dados) // (4 * self.C)
        return np.frombuffer(bytes(dados[:k * 4 * self.C]), dtype="<f4").reshape(k, self.C)

    def fonte_s(self, t):
        """Tempo (s, na faixa decodificada inteira) que toca no tempo `t` do filme."""
        return self.di_q + (t + self.fita(t) - self.fi) * self.k

    def acabou(self, n):
        """A musica ja terminou (ou passou do limite) na amostra `n` da saida."""
        if self.N is not None and n >= self.N:
            return True
        return self.R.acabou((self.fonte_s(np.array([n / self.sr]))[0] - self.inicio) * self.sr)

    def gerar(self, n0, n1, cortar_no_fim=False):
        """
        Saida (float32 (n1 - n0, canais)) das amostras [n0, n1) do filme. Pedidos sempre em ordem.
        cortar_no_fim: se a musica acabar dentro do bloco, devolve so ate ali (o arquivo final nao ganha silencio).
        """
        n = np.arange(n0, n1, dtype=np.float64)
        pos = (self.fonte_s(n / self.sr) - self.inicio) * self.sr
        y = self.R.gerar(pos)
        if cortar_no_fim and self.R.fim:
            y = y[:int(np.searchsorted(pos, self.R.lidos + self.R.h))]
            n1 = n0 + len(y)
        if self._t0_tocando and n0 < self.F:              # o filme comeca no meio da musica: ela aparece suave
            a, b = n0, min(n1, self.F)
            y[a - n0:b - n0] *= self.sobe[a:b, None]
        if self.N is not None:
            if n1 > self.N - self.F:                      # o fim do video: some suave e nada passa dali
                a, b = max(n0, self.N - self.F), min(n1, self.N)
                if b > a:
                    y[a - n0:b - n0] *= self.desce[a - (self.N - self.F):b - (self.N - self.F), None]
            if n1 > self.N:
                y[max(0, self.N - n0):] = 0.0
        return y


def pontas_desatualizadas(d):
    """A musica segue as pontas do clipe, mas elas foram medidas com outra sincronia (ou ainda nao foram medidas)."""
    return d.eh_musica() and d.seguir_pontas and d.pontas_sinc != assinatura_sinc(d)


def medir_pontas(film, ref_pos, d, cancelar=None, msg=None, prog=None):
    """
    Mede no clipe (faixa de referencia `ref_pos` do filme) como a musica `d` comeca e termina, com a sincronia atual
    de `d`: fade-in, fade-out ou corte seco (EternalDub_musica.medir_pontas). Le o audio leve dos dois arquivos (o
    que ja esta no cache e instantaneo). Nao muda `d`: veja aplicar_pontas(). O resultado traz 'sinc'.
    """
    fluxo.exigir(d.tipo, "pontas")
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    a, b = _audio_leve_do_clipe_e_da_musica(film, ref_pos, d, cancelar, prog)
    msg(tr("Medindo como o clipe faz a música começar e terminar (fade-in, fade-out ou corte)..."))
    res = musica.medir_pontas(a, b, pedacos_efetivos(d), d.atempo, da.SR_AUDIO, fim_do_video(film), cancelar,
                              curva_fita(d))
    if cancelar is not None and cancelar.is_set():
        raise Cancelado()
    res = filtrar_pontas(_sem_fades_em_cortes(res, d), d, film)
    res["sinc"] = assinatura_sinc(d)
    prog(100)
    return res


def _sem_fades_em_cortes(res, d):
    """
    A musica esta com UM atraso so, mas o alinhamento provou cortes de edicao no clipe (a pessoa escolheu nao
    aplica-los). Depois do primeiro corte o clipe continua com a musica, so que em outro ponto dela: para a medida
    das pontas isso parece "a musica sumiu", e ela mediria um fade-out no lugar do corte (que, seguido, deixaria o
    resto do clipe em silencio). Um fade ali nao e um fade: fica recusado.
    """
    cortes = [c["t"] for c in (d.relatorio or {}).get("cortes", []) if c.get("tipo") != "micro"]
    if d.trechos or not cortes or not res.get("ok"):
        return res
    res = dict(res, recusadas=list(res.get("recusadas", [])))
    saida, entrada = res.get("saida"), res.get("entrada")
    if saida and saida[0] < max(cortes) + 1.0:            # "some" antes do ultimo corte: a musica continua depois
        res["saida"] = None
        res["recusadas"].append("saida")
    if entrada and entrada[1] > min(cortes) - 1.0:        # "aparece" depois do primeiro corte: ja tocava antes
        res["entrada"] = None
        res["recusadas"].append("entrada")
    return res


def onde_o_video_corta(d, film):
    """
    (no_comeco, no_fim): o VIDEO corta a musica `d`? No comeco: o clipe ja comeca com ela tocando (a master comecou
    antes da imagem). No fim: a imagem acaba antes de a master acabar. Fora desses dois casos a master cabe inteira
    no video, e o comeco e o fim DELA sao os que valem.
    """
    primeiro = min(pedacos_efetivos(d), key=lambda x: x[0])
    no_comeco = primeiro[0] <= 0.05 and primeiro[2] > 0.05
    fim_v, fim_m = fim_do_video(film) if film is not None else 0.0, fim_da_musica_no_clipe(d)
    return no_comeco, bool(fim_v and fim_m and fim_m > fim_v + 0.05)


def fim_da_musica_no_clipe(d):
    """Em que tempo do clipe a master acabaria (pelo ultimo pedaco), se o video nao a cortasse. 0 = nao sei."""
    ultimo = max(pedacos_efetivos(d), key=lambda x: x[0])
    dur = duracao_da_faixa(d)
    return ultimo[0] + (dur - ultimo[2]) / float(d.atempo or 1.0) if dur else 0.0


def filtrar_pontas(res, d, film):
    """
    As pontas medidas (medir_pontas) que valem pelo MODO da musica (Dublagem.pontas_modo):
      'auto':   so onde o video corta a musica (onde_o_video_corta). A master que cabe inteira no video entra inteira:
                um fade que o clipe faz por cima do comeco ou do fim DELA nao e copiado (a TV abaixou o som; a master
                "cura" isso). Era ai que a 1.5 punha fades onde a musica nao tem;
      'sempre': tudo que o clipe faz (como na 1.4 e na 1.5): a musica aparece e some junto com o clipe;
      'nunca':  nada.
    O que foi medido e nao vale fica em res["ignoradas"] (['entrada', 'saida']) e res["fades_ignorados"]
    ({ponta: [t0, t1, forma]}), para o Registro e para avisar a pessoa; res["fim_da_master"]: onde a master acabaria.
    """
    res = dict(res)
    res["ignoradas"], res["fades_ignorados"] = [], {}
    res["fim_da_master"] = fim_da_musica_no_clipe(d)
    modo = d.pontas_modo if d.seguir_pontas else "nunca"
    if modo == "sempre":
        return res
    no_comeco, no_fim = onde_o_video_corta(d, film) if modo == "auto" else (False, False)
    for ponta, vale in (("entrada", no_comeco), ("saida", no_fim)):
        if res.get(ponta) and not vale:
            res["ignoradas"].append(ponta)
            res["fades_ignorados"][ponta] = list(res[ponta])
            res[ponta] = None
    return res


def aplicar_pontas(d, res):
    """Grava em `d` as pontas medidas (medir_pontas)."""
    d.fade_entrada = list(res["entrada"]) if res.get("entrada") else None
    d.fade_saida = list(res["saida"]) if res.get("saida") else None
    d.pontas_sinc = res.get("sinc") or assinatura_sinc(d)
    d.pontas_info = {"ok": bool(res.get("ok")), "motivo": res.get("motivo") or "",
                     "musica_entra": res.get("musica_entra"), "musica_sai": res.get("musica_sai")}


# ----------------------------------------------------------------- projeto
@dataclass(eq=False)                 # cada dublagem e um objeto proprio (duas iguais continuam sendo duas)
class Dublagem:
    arquivo: str
    faixa: int                 # numero da faixa de audio dentro do arquivo (0 = primeira)
    nome: str = "Dublagem PT-BR"
    idioma: str = "por"
    atraso_ms: int = 0
    padrao: bool = False       # (projetos antigos; a faixa padrao agora fica na Organizacao)
    atempo: float = 1.0        # 1.0 = sem correcao de velocidade
    status: str = ""
    detalhe: str = ""
    # Sincronia POR TRECHOS (versoes com cortes diferentes): [[ini_filme, fim_filme, ini_dub], ...] em
    # segundos (ini_dub no tempo ORIGINAL da dublagem). Com trechos, atraso_ms vira um AJUSTE FINO somado
    # a todos. None = um atraso so (atraso_ms), montado por copia exata.
    trechos: list = None
    # --- 1.4: videoclipes
    tipo: str = "dublagem"           # "dublagem" ou "musica" (a musica em alta qualidade no lugar do som do clipe)
    ao_vivo: bool = False            # 1.7 (musica): SHOW / AO VIVO: o video e uma apresentacao (TV, VHS) e a faixa e um
    #                                  audio melhor da MESMA apresentacao. Cada pedaco precisa da prova da forma de onda
    #                                  e, onde o audio do show nao tem o trecho, entra o som do proprio video
    #                                  (preservar_original); os textos falam de video/show, nao de clipe
    modo_velocidade: str = "tempo"   # correcao de velocidade: "tempo" (atempo: o tom nao muda) ou "fita" (reamostra:
    #                                  o tom acompanha a velocidade, como numa fita; tempo exato e sem artefatos)
    seguir_pontas: bool = True       # (musica) copiar do clipe o fade-in/fade-out (ou corte seco) do comeco e do fim
    pontas_modo: str = "auto"        # 1.6: 'auto' (so onde o VIDEO corta a musica), 'sempre' (tudo que o clipe faz,
    #                                  como na 1.5) ou 'nunca'; veja filtrar_pontas()
    fade_entrada: list = None        # [t0, t1, forma] no tempo do filme: silencio ate t0, volume normal a partir de t1
    fade_saida: list = None          # [t0, t1, forma]: volume normal ate t0, silencio a partir de t1
    pontas_sinc: str = ""            # sincronia (assinatura_sinc) com que as pontas foram medidas
    pontas_info: dict = None         # 1.6.7: como a medida foi: {"ok", "motivo", "musica_entra", "musica_sai"} (o painel
    #                                  nao diz mais "a master cabe inteira" quando nem deu para medir)
    # --- 1.5: a velocidade de um VHS varia ao longo da musica
    seguir_fita: bool = True         # (musica) seguir a variacao de velocidade da fita medida no clipe
    deriva: dict = None              # a curva da fita (EternalDub_musica.CurvaFita: {"t0", "passo", "d"}) ou None
    fita_sinc: str = ""              # velocidade/modo (assinatura_fita) com que a curva foi medida
    # --- 1.6: o que o alinhamento guiado por referencia provou (relatorio_do_alinhamento), para mostrar e guardar
    relatorio: dict = None
    # --- 1.6.3: CAMADAS (musica): falas e sons do clipe que a master nao tem, achados no clipe (falas_da_musica), e o
    #     que a pessoa escolheu: {"sinc", "faixa", "pol", "ganho_db", "abaixar", "trechos": [{..., "manter"}]}
    camadas: dict = None
    # --- 1.6.8: o AUDIO ORIGINAL onde a dublagem nao tem o trecho (censura, corte diferente, comeco ou fim que ela
    #     nao tem): numa dublagem montada (velocidade corrigida ou por trechos), os buracos recebem a faixa do idioma
    #     original do filme, na mesma linha do tempo (nada de silencio no meio do filme)
    preservar_original: bool = True
    original_faixa: int = -1         # faixa de audio do filme usada (-1 = automatico: faixa_do_original)
    original_igualar: bool = True    # levar o original ao volume da dublagem (medido; False = as amostras iguais)
    original_ganho_db: float = None  # o ganho medido (medir_ganho_original) ...
    original_sinc: str = ""          # ... para esta sincronia e esta faixa (assinatura_original)
    # --- 1.6.9: a LEGENDA DOS TRECHOS SEM DUBLAGEM (EternalDub_legendas): de onde vem, as traducoes de cada fala e
    #     quais faixas saem. Nao some quando a sincronia muda: as traducoes ficam presas a cada fala da legenda de
    #     origem, e as falas que entram sao escolhidas de novo pelos trechos da sincronia nova.
    legenda_trechos: dict = None

    def chave(self):
        return (os.path.abspath(self.arquivo), self.faixa)

    def eh_musica(self):
        return self.tipo == "musica"

    def tem_fades(self):
        """Uma musica que segue as pontas do clipe e tem fade-in ou fade-out medido."""
        return self.eh_musica() and bool(self.seguir_pontas) and bool(self.fade_entrada or self.fade_saida)

    def fades(self):
        """(fade_entrada, fade_saida) que a montagem aplica (None, None se nao houver)."""
        return (self.fade_entrada, self.fade_saida) if self.tem_fades() else (None, None)

    def segue_fita(self):
        """Musica que segue a curva da fita, medida para a velocidade e os trechos atuais (1.6: tambem com trechos)."""
        return self.eh_musica() and bool(self.seguir_fita) and bool(self.deriva) and \
            self.fita_sinc == assinatura_fita(self)


EXT_LEGENDA_TEXTO = (".srt", ".ass", ".ssa", ".vtt")
LEGENDAS_PARA_SRT = ("mov_text",)          # legendas de MP4: o MKV nao as aceita como estao
EXT_LEGENDA = EXT_LEGENDA_TEXTO + (".sup", ".idx", ".mks")


@dataclass(eq=False)
class LegendaExterna:
    """Uma legenda que vem de fora do filme (.srt, .ass, .sup... ou uma faixa de legenda de outro MKV/MP4)."""
    arquivo: str
    faixa: int = 0             # posicao da faixa de legenda dentro do arquivo (0 = primeira)
    nome: str = ""             # titulo da faixa no arquivo final
    idioma: str = "por"
    atraso_ms: int = 0         # >0: a legenda aparece mais tarde; <0: mais cedo
    forcada: bool = False
    codec: str = ""
    detalhe: str = ""
    # 1.6.9: legenda feita pelo EternalDub para os trechos sem dublagem: {"dub": [arquivo, faixa], "papel":
    # "traducao" ou "original"}. O arquivo e escrito de novo a cada geracao (legendas_dos_trechos_em_dia).
    trechos: dict = None

    def chave(self):
        return (os.path.abspath(self.arquivo), self.faixa)


PROJETO_VERSAO = 12       # 12: o show / ao vivo (Dublagem.ao_vivo);
#                          11: a legenda dos trechos sem dublagem (Dublagem.legenda_trechos, LegendaExterna.trechos);
#                          10: o audio original nos buracos da dublagem (preservar_original e companhia);
#                           9: camadas (falas do clipe por cima da master);
#                           8: fluxos, idiomas das faixas do filme, modo das pontas, relatorio do alinhamento;
#                           7: a curva da fita; 6: musicas (videoclipes); 5: legendas externas; le os anteriores


def _indice(lista, obj):
    return next((i for i, x in enumerate(lista) if x is obj), None)


def chave_para_json(k, dubs, legendas):
    """("dub", objeto) -> ["dub", posicao na lista] (para gravar no projeto). None se a faixa nao existe mais."""
    if k is None:
        return None
    if k[0] == "filme":
        return ["filme", int(k[1])]
    i = _indice(dubs if k[0] == "dub" else legendas, k[1])
    return None if i is None else [k[0], i]


def chave_do_json(v, dubs, legendas):
    try:
        tipo, i = v[0], int(v[1])
    except (TypeError, ValueError, IndexError):
        return None
    if tipo == "filme":
        return ("filme", i)
    lista = dubs if tipo == "dub" else (legendas if tipo == "leg" else [])
    return (tipo, lista[i]) if 0 <= i < len(lista) else None


def salvar_projeto(caminho, filme, ref, dubs, manter=None, legendas=(), org=None, idioma_original="",
                   organizacao_manual=False):
    legendas = list(legendas)
    lista = [asdict(d) for d in dubs]
    if org is not None:      # 'padrao' da dublagem acompanha a organizacao (versoes antigas leem so ele)
        for d, j in zip(dubs, lista):
            j["padrao"] = org.padrao_audio is not None and org.padrao_audio[0] == "dub" and org.padrao_audio[1] is d
    dados = {"versao": PROJETO_VERSAO, "filme": filme, "faixa_referencia": ref,
             "dublagens": lista, "manter": sorted(manter) if manter is not None else None,
             "legendas": [asdict(x) for x in legendas], "idioma_original": idioma_original or "",
             "organizacao_manual": bool(organizacao_manual)}
    if org is not None:
        dados["ordem"] = [c for c in (chave_para_json(k, dubs, legendas) for k in org.ordem) if c is not None]
        dados["padrao_audio"] = chave_para_json(org.padrao_audio, dubs, legendas)
        dados["padrao_legenda"] = chave_para_json(org.padrao_legenda, dubs, legendas)
        dados["idiomas_filme"] = {str(k): normalizar_idioma(v) for k, v in sorted((org.idiomas or {}).items())}
        dados["proporcao"] = normalizar_proporcao(getattr(org, "proporcao", ""))
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)


def abrir_projeto(caminho):
    """
    Devolve um dicionario: filme, ref, dublagens, legendas, manter, ordem, padrao_audio, padrao_legenda,
    idioma_original, organizacao_manual (os que um projeto antigo nao tem vem vazios). Campos que nao existem
    mais sao ignorados.
    """
    with open(caminho, "r", encoding="utf-8") as f:
        j = json.load(f)
    campos = Dublagem.__dataclass_fields__.keys()
    dubs = [Dublagem(**{k: v for k, v in d.items() if k in campos}) for d in j.get("dublagens", [])]
    for d, bruto in zip(dubs, j.get("dublagens", [])):
        if "pontas_modo" not in bruto:                # projeto de antes da 1.6: as pontas valiam em tudo
            d.pontas_modo = "sempre"
        if d.eh_musica() and d.modo_velocidade != "fita":
            d.modo_velocidade = "fita"                # 1.6: musica so corrige a velocidade como fita (o tempo e o mesmo)
            d.fita_sinc = d.pontas_sinc = ""          # (a curva e as pontas sao medidas de novo)
    campos_l = LegendaExterna.__dataclass_fields__.keys()
    legendas = [LegendaExterna(**{k: v for k, v in x.items() if k in campos_l}) for x in j.get("legendas", [])]
    manter = j.get("manter")
    ordem = None
    if j.get("ordem") is not None:
        ordem = [c for c in (chave_do_json(v, dubs, legendas) for v in j["ordem"]) if c is not None]
    if "padrao_audio" in j:                           # projeto 1.3 (None = o primeiro audio)
        padrao_audio = chave_do_json(j["padrao_audio"], dubs, legendas) if j["padrao_audio"] else None
    else:                                             # projetos antigos: a dublagem marcada como padrao
        padrao_audio = next((("dub", d) for d in dubs if d.padrao), None)
    return {"filme": j.get("filme", ""), "ref": int(j.get("faixa_referencia", 0)), "dublagens": dubs,
            "legendas": legendas, "manter": set(manter) if manter is not None else None, "ordem": ordem,
            "padrao_audio": padrao_audio,
            "padrao_legenda": chave_do_json(j["padrao_legenda"], dubs, legendas) if j.get("padrao_legenda") else None,
            "idioma_original": j.get("idioma_original", "") or "",
            "organizacao_manual": bool(j.get("organizacao_manual", False)),
            "idiomas_filme": {int(k): normalizar_idioma(v) for k, v in (j.get("idiomas_filme") or {}).items()
                              if str(k).lstrip("-").isdigit()},
            "proporcao": normalizar_proporcao(j.get("proporcao", "")),
            "versao": int(j.get("versao", 0) or 0)}


# ----------------------------------------------------------------- executar programas
def _rodar(cmd, ao_ler_linha=None, tolerar=(0,), cancelar=None):
    """Roda um programa, repassando cada linha de saida; respeita o cancelamento."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         universal_newlines=True, encoding="utf-8", errors="replace",
                         creationflags=CRIAR_SEM_JANELA)
    parado = {"v": False}

    def vigiar():                            # encerra em ~0,2 s ao cancelar, mesmo sem saida do programa
        while p.poll() is None:
            if cancelar.wait(0.2):
                parado["v"] = True
                try:
                    p.terminate()
                except OSError:
                    pass
                return
    if cancelar is not None:
        threading.Thread(target=vigiar, daemon=True).start()
    cauda = []
    try:
        for linha in p.stdout:
            linha = linha.rstrip()
            if linha:
                cauda.append(linha)
                cauda = cauda[-25:]
                if ao_ler_linha:
                    ao_ler_linha(linha)
            if cancelar is not None and cancelar.is_set():
                parado["v"] = True
                break
    finally:
        if parado["v"] and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass
        try:
            p.stdout.close()
        except Exception:
            pass
        rc = p.wait()
    if parado["v"]:
        raise Cancelado()
    if rc not in tolerar:
        raise RuntimeError(tr("O programa terminou com erro (código %s):\n%s\n\n%s")
                           % (rc, " ".join(cmd[:1]), "\n".join(cauda[-12:])))
    return cauda


def _segundos(texto):
    m = re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", texto)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


# ----------------------------------------------------------------- montagem
def validar(film, dubs, legendas=()):
    """Arquivos existem e nada foi adicionado duas vezes. (Sem dublagem tambem vale: so reorganizar o filme.)"""
    vistos = set()
    for d in dubs:
        errado = fluxo.problemas(d)                   # 1.6: nada de um fluxo dentro de uma faixa do outro
        if errado:
            raise fluxo.FluxoInvalido(tr("A faixa \"%s\" está com dados do fluxo errado: %s.\nRefaça a sincronia "
                                         "dela (Detectar atraso).") % (d.nome, "; ".join(errado)))
        if not os.path.isfile(d.arquivo):
            raise RuntimeError(tr("Arquivo da dublagem não encontrado:\n%s") % d.arquivo)
        if d.chave() in vistos:
            raise RuntimeError(tr("A mesma faixa foi adicionada duas vezes: %s (faixa %d)") % (d.arquivo, d.faixa))
        vistos.add(d.chave())
    vistas = set()
    for x in legendas:
        if not os.path.isfile(x.arquivo):
            raise RuntimeError(tr("Arquivo da legenda não encontrado:\n%s") % x.arquivo)
        if x.chave() in vistas:
            raise RuntimeError(tr("A mesma legenda foi adicionada duas vezes: %s (faixa %d)") % (x.arquivo, x.faixa))
        vistas.add(x.chave())


def _sondar_faixa_audio(caminho, pos, ferr):
    """Codec, taxa de amostragem, canais e bits da faixa de audio `pos` (para escolher o FLAC certo)."""
    p = subprocess.run([ferr.ffprobe, "-v", "error", "-select_streams", "a:%d" % pos, "-show_entries",
                        "stream=codec_name,sample_rate,channels,bits_per_raw_sample,bits_per_sample,sample_fmt",
                        "-of", "json", caminho], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       stdin=subprocess.DEVNULL, creationflags=CRIAR_SEM_JANELA)
    try:
        st = json.loads(p.stdout.decode("utf-8", "replace")).get("streams", [])[0]
    except (ValueError, IndexError):
        raise RuntimeError(tr("Não consegui ler a faixa de áudio %d de:\n%s") % (pos, caminho))
    bits = int(_flt(st.get("bits_per_raw_sample")) or _flt(st.get("bits_per_sample")) or 0)
    return {"codec": st.get("codec_name", ""), "sr": int(_flt(st.get("sample_rate")) or 48000),
            "canais": int(st.get("channels", 2) or 2), "bits": bits}


_TAXAS = {}


def taxa_da_faixa(caminho, pos, ferr):
    """Taxa de amostragem da faixa de audio `pos` (guardada: a previa pede a cada vez que toca)."""
    try:
        st = os.stat(caminho)
        k = (os.path.abspath(caminho), int(pos), st.st_size, int(st.st_mtime))
    except OSError:
        k = None
    if k is None or k not in _TAXAS:
        sr = _sondar_faixa_audio(caminho, pos, ferr)["sr"]
        if k is None:
            return sr
        _TAXAS[k] = sr
    return _TAXAS[k]


def _cabecalho_wav(f):
    """Le o cabecalho WAV que o FFmpeg escreve num pipe. Devolve (bytes_do_fmt, canais, bits)."""
    def ler(n):
        dados = b""
        while len(dados) < n:
            parte = f.read(n - len(dados))
            if not parte:
                raise RuntimeError(tr("O FFmpeg não entregou o áudio da dublagem."))
            dados += parte
        return dados
    cab = ler(12)
    if cab[:4] not in (b"RIFF", b"RF64") or cab[8:12] != b"WAVE":
        raise RuntimeError(tr("O FFmpeg não entregou o áudio da dublagem."))
    fmt = None
    while True:
        cid, tam = ler(4), int.from_bytes(ler(4), "little")
        if cid == b"data":
            break
        corpo = ler(tam + (tam & 1))
        if cid == b"fmt ":
            fmt = corpo[:tam]
    if fmt is None:
        raise RuntimeError(tr("O FFmpeg não entregou o áudio da dublagem."))
    canais, bits = int.from_bytes(fmt[2:4], "little"), int.from_bytes(fmt[14:16], "little")
    return fmt, canais, bits


def filtro_velocidade(sr, atempo, modo="tempo", dur_s=None):
    """
    Filtro do FFmpeg que decodifica a faixa na mesma linha do tempo da analise e corrige a velocidade.
    Devolve (filtro, atempo_efetivo): o tempo "esticado" e tempo_original / atempo_efetivo.
      'tempo': atempo (o tom nao muda: e o certo para falas). O filtro escolhe onde sobrepor os pedacinhos de som,
               entao o tempo de cada som pode variar alguns ms, e em musica sustentada aparecem artefatos.
      'fita':  reamostra, como uma fita tocando mais rapido ou mais devagar: o tom acompanha a velocidade (0,1% =
               1,7 cents, inaudivel), o tempo fica exato e o som nao ganha artefatos. E o padrao para musica.
               A taxa da "fita" tem de ser um numero inteiro: o audio e antes levado a K vezes a taxa (K ate 16),
               para o arredondamento nao passar de ~0,5 ms ao longo da faixa (dur_s); a montagem usa o atempo efetivo.
    """
    base = "aresample=async=1:first_pts=0"
    a = float(atempo or 1.0)
    if abs(1.0 / a - 1.0) <= 1e-9:
        return base, 1.0
    if modo != "fita":
        return base + ",atempo=%.8f" % a, a
    sr = int(sr)
    dur = float(dur_s or 3600.0)
    K = 1
    while K < 16 and dur / (2.0 * K * sr) > 0.0005:
        K *= 2
    R = int(round(a * K * sr))
    return (base + (",aresample=%d" % (K * sr) if K > 1 else "") + ",asetrate=%d,aresample=%d" % (R, sr),
            R / float(K * sr))


def duracao_da_faixa(d):
    """Duracao (s) da faixa de audio da dublagem/musica `d` (sondagem guardada)."""
    try:
        return _sondar_cache(d.arquivo).fim_audio(d.faixa) or 0.0
    except (OSError, IndexError, RuntimeError):
        return 0.0


def plano_de_pedacos(pedacos, atempo, sr, limite_s=None):
    """
    Converte os pedacos [[ini_filme, fim_filme, ini_dub], ...] (segundos; ini_dub no tempo ORIGINAL da
    dublagem) no plano de montagem, em amostras: [[o0, o1, i0], ...] = a saida [o0, o1) vem da entrada a
    partir de i0, ja depois da correcao de velocidade (o tempo esticado da dublagem: ini_dub / atempo).
    """
    r = 1.0 / float(atempo or 1.0)
    lim = int(round(limite_s * sr)) if limite_s else None
    plano = []
    for fi, ff, di in sorted(pedacos, key=lambda x: x[0]):
        o0, o1, i0 = int(round(fi * sr)), int(round(min(ff, 1e7) * sr)), int(round(di * r * sr))
        if lim is not None:
            o1 = min(o1, lim)
        if o1 > o0:
            plano.append([o0, o1, i0])
    return plano


class MontadorPedacos:
    """
    Monta o audio da dublagem na linha do tempo do FILME a partir de UMA leitura sequencial da dublagem
    (o que e usado tanto para gerar o FLAC final quanto para a previa dentro do programa: o que se ouve
    na previa e o que vai para o arquivo).

      plano:       [[o0, o1, i0], ...] em amostras (veja plano_de_pedacos): a saida [o0, o1) vem da entrada
                   a partir de i0. Entre os pedacos fica silencio; o que fica de fora da dublagem nao entra.
      canais, sr:  formato das amostras (float32) que `ler_bytes` entrega.
      ler_bytes:   ler_bytes(n) devolve ate n bytes da entrada (menos que n so no fim da dublagem).
      escrever:    escrever(array float32 (k, canais)) recebe a saida, em ordem, sem lacunas.
      cancelar:    Event; acionado, a montagem para com Cancelado.
      prog:        prog(0..99), chamado ~1x por segundo.
      ganho:       ganho(pos, n) -> ganhos (n,) ou None (= 1): volume aplicado a saida (fade-in/fade-out de uma musica,
                   EternalDub_musica.CurvaGanho), pela posicao na linha do tempo do filme.
      preencher:   1.6.8: Preenchedor (o audio original onde a dublagem nao tem som) ou None (silencio, como antes).
                   Cada bloco escrito leva o "envelope" da dublagem nele (1 = dublagem inteira; 0 = silencio; as
                   rampas de 8 ms das emendas no meio); o Preenchedor soma o original no complemento. Com ele, um
                   pedaco depois de um buraco sempre ganha a subida de 8 ms (o original cruza com a dublagem) e
                   completar() segue com o original depois do fim da dublagem.
    Cada emenda ganha um cruzamento de 8 ms (sem estalos) e a dublagem nunca volta no tempo. Um pedaco que comeca
    na PRIMEIRA amostra da faixa nao ganha a subida de 8 ms (1.6): o comeco da propria faixa ja e um comeco.
    """

    def __init__(self, plano, canais, sr, ler_bytes, escrever, cancelar=None, prog=None, bloco=None, ganho=None,
                 preencher=None):
        self.ganho = ganho
        self.preencher = preencher
        self.P = plano
        self.C = int(canais)
        self.sr = int(sr)
        self.ler_bytes = ler_bytes
        self.escrever_saida = escrever
        self.cancelar = cancelar or threading.Event()
        self.prog = prog or (lambda v: None)
        self.bloco = int(bloco or sr)                  # amostras por vez (1 s por padrao)
        self.total = plano[-1][1] if plano else 0
        self.entrada = 0                               # amostras ja lidas da entrada
        self.saida = 0                                 # amostras ja escritas na saida
        self.fim = False                               # a entrada acabou
        self.env_final = 0.0                           # envelope da dublagem na ultima amostra escrita
        self._t = time.monotonic()
        F = max(1, int(round(0.008 * self.sr)))        # cruzamento de 8 ms nas emendas
        x = (np.arange(F, dtype=np.float32) + 0.5) / F
        self.F = F
        self.sobe, self.desce = np.sin(0.5 * np.pi * x)[:, None], np.cos(0.5 * np.pi * x)[:, None]

    # ---- entrada e saida
    def _ler(self, n):
        nb = n * 4 * self.C
        dados = bytearray()
        while len(dados) < nb:
            parte = self.ler_bytes(nb - len(dados))
            if not parte:
                self.fim = True
                break
            dados += parte
        k = len(dados) // (4 * self.C)
        self.entrada += k
        return np.frombuffer(bytes(dados[:k * 4 * self.C]), dtype="<f4").reshape(k, self.C)

    def _escrever(self, arr, env=None):
        """env: envelope da dublagem no bloco (None = 1 em tudo). So o Preenchedor usa."""
        if self.cancelar.is_set():
            raise Cancelado()
        if not len(arr):
            return
        if self.preencher is not None:
            arr = self.preencher.misturar(arr, env, self.saida)
            self.env_final = 1.0 if env is None else float(env[-1])
        if self.ganho is not None:
            g = self.ganho(self.saida, len(arr))
            if g is not None:
                arr = arr * g[:, None]
        self.escrever_saida(arr)
        self.saida += len(arr)
        agora = time.monotonic()
        if agora - self._t > 1.0:
            self._t = agora
            self.prog(min(99, int(100 * self.saida / max(1, self.total))))

    def _silencio(self, n):
        while n > 0:
            k = min(n, self.bloco)
            self._escrever(np.zeros((k, self.C), np.float32), np.zeros(k, np.float32))
            n -= k

    def _pular(self, n):
        while n > 0 and not self.fim:
            n -= len(self._ler(min(n, self.bloco)))

    # ---- montagem
    def executar(self):
        P, F, sobe, desce = self.P, self.F, self.sobe, self.desce
        com_env = self.preencher is not None
        cauda = None                               # fim do pedaco anterior (sumindo), para cruzar com o proximo
        for k, (o0, o1, i0) in enumerate(P):
            if cauda is not None and o0 != self.saida:
                self._escrever(cauda * desce[:len(cauda)], desce[:len(cauda), 0])   # nao emenda direto: so some
                cauda = None
            if o0 > self.saida:
                self._silencio(o0 - self.saida)
            elif o0 < self.saida:                  # (arredondamentos) nunca volta no tempo
                i0 += self.saida - o0
                o0 = self.saida
            if i0 > self.entrada:
                self._pular(i0 - self.entrada)
            elif i0 < self.entrada:                # a dublagem nunca volta: o que ja passou vira silencio
                self._silencio(self.entrada - i0)
                o0 += self.entrada - i0
            if self.fim or o1 <= o0:
                break
            n = o1 - o0
            prox = P[k + 1] if k + 1 < len(P) else None
            emenda_direta = prox is not None and prox[0] == o1 and prox[2] - (self.entrada + n) >= F
            # a primeira amostra da faixa: sem subida (1.6.8: com o original antes, sobe sempre)
            do_comeco = self.entrada == 0 and cauda is None and (not com_env or self.saida == 0)
            feitos = 0
            while feitos < n:
                y = self._ler(min(self.bloco, n - feitos)).copy()
                if not len(y):
                    break
                env = np.ones(len(y), np.float32) if com_env else None
                if feitos == 0 and not do_comeco:  # comeco do pedaco: cruza com a cauda ou aparece suave
                    m = min(F, len(y))
                    y[:m] *= sobe[:m]
                    if cauda is not None:
                        y[:m] += cauda[:m] * desce[:m]
                    elif env is not None:          # (cruzando com a cauda, a dublagem continua inteira)
                        env[:m] = sobe[:m, 0]
                    cauda = None
                feitos += len(y)
                if feitos >= n and not emenda_direta:
                    m = min(F, len(y))             # fim do pedaco: some suave
                    y[-m:] *= desce[F - m:]
                    if env is not None:
                        env[-m:] *= desce[F - m:, 0]
                self._escrever(y, env)
            if emenda_direta and feitos >= n:
                cauda = self._ler(F).copy()        # o que vem logo depois (vai sair): so para o cruzamento
        if cauda is not None:
            self._escrever(cauda * desce[:len(cauda)], desce[:len(cauda), 0])

    def completar(self, ate):
        """
        1.6.8: depois de executar(), segue so com o original (Preenchedor) ate a amostra `ate` da saida ou ate o
        original acabar. Se a dublagem terminou sem sumir (acabou o arquivo dela no meio do som), o original entra
        numa subida de 8 ms.
        """
        if self.preencher is None:
            return
        F = self.F
        primeiro = True
        while self.saida < ate and not self.preencher.acabou():
            k = min(self.bloco, ate - self.saida)
            env = np.zeros(k, np.float32)
            if primeiro and self.env_final >= 0.5:      # (um fim normal de pedaco ja sumiu numa rampa)
                m = min(F, k)
                env[:m] = self.env_final * self.desce[:m, 0]
            primeiro = False
            antes = self.saida
            self._escrever(np.zeros((k, self.C), np.float32), env)
            if self.saida == antes:
                break


class FonteOriginal:
    """
    1.6.8: a faixa `pos` do filme decodificada em sequencia na MESMA linha do tempo da analise e da montagem
    (aresample first_pts=0, sem -copyts) e ja no formato da dublagem montada (taxa e canais: o FFmpeg converte,
    ex.: estereo -> 5.1 vai para os canais da frente). ler(n) devolve ate n amostras (k, canais) float32 (menos so
    no fim do audio do filme). inicio_s > 0: pula direto para la (a previa).
    """

    def __init__(self, ferr, caminho, pos, sr, canais, inicio_s=0.0, cancelar=None):
        self.C, self.sr = int(canais), int(sr)
        cmd = [ferr.ffmpeg, "-v", "error", "-nostdin"]
        if inicio_s and inicio_s > 0:
            cmd += ["-ss", "%.6f" % inicio_s]
        cmd += ["-i", caminho, "-map", "0:a:%d" % int(pos), "-vn", "-sn", "-dn",
                "-af", "aresample=async=1:first_pts=0", "-ac", str(self.C), "-ar", str(self.sr),
                "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
        self.erro = tempfile.TemporaryFile()
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=self.erro, stdin=subprocess.DEVNULL,
                                  creationflags=CRIAR_SEM_JANELA)
        self.lidas = 0
        self.terminou = False
        self._cancelar = cancelar

    def ler(self, n):
        nb = int(n) * 4 * self.C
        dados = bytearray()
        while len(dados) < nb and not self.terminou:
            if self._cancelar is not None and self._cancelar.is_set():
                raise Cancelado()
            parte = self.p.stdout.read(nb - len(dados))
            if not parte:
                self.terminou = True
                break
            dados += parte
        k = len(dados) // (4 * self.C)
        self.lidas += k
        return np.frombuffer(bytes(dados[:k * 4 * self.C]), dtype="<f4").reshape(k, self.C)

    def texto_do_erro(self):
        try:
            self.erro.seek(0)
            return self.erro.read().decode("utf-8", "replace").strip()[-600:]
        except (OSError, ValueError):
            return ""

    def fechar(self):
        if self.p.poll() is None:
            try:
                self.p.kill()
            except OSError:
                pass
        try:
            self.p.wait(10)
        except Exception:
            pass
        try:
            self.p.stdout.close()
        except Exception:
            pass
        try:
            self.erro.close()
        except Exception:
            pass


class Preenchedor:
    """
    1.6.8: soma o audio original (FonteOriginal) onde a dublagem montada nao tem som. Le o original JUNTO com a
    saida (n amostras de original para cada n amostras escritas), entao a amostra k do original vai sempre na amostra
    k do arquivo. Onde a dublagem esta inteira (envelope 1) o bloco sai IDENTICO ao de antes; no buraco (envelope 0)
    sai o original vezes o ganho; nas rampas de 8 ms, potencia constante (o original com sqrt(1 - env^2)).
      ganho:   ganho linear (1.0 = as amostras do original, sem mudar nada)
      ganhos:  [(o0, o1, g)] em amostras: um ganho menor em buracos onde o ganho cheio distorceria (picos)
    """

    def __init__(self, fonte, ganho=1.0, ganhos=()):
        self.fonte = fonte
        self.g = float(ganho)
        self.ganhos = sorted(ganhos)
        self.preenchidas = 0                     # amostras com o original inteiro (envelope 0)
        self.misturadas = 0                      # amostras com o original em parte (rampas)

    def acabou(self):
        return self.fonte.terminou

    def _ganho(self, pos, n):
        g = np.full(n, self.g, np.float32)
        for o0, o1, gi in self.ganhos:
            if o1 <= pos or o0 >= pos + n:
                continue
            a, b = max(o0, pos) - pos, min(o1, pos + n) - pos
            g[a:b] = gi
        return g

    def misturar(self, arr, env, pos):
        orig = self.fonte.ler(len(arr))
        if env is None:
            return arr
        w = np.sqrt(np.clip(1.0 - np.asarray(env, np.float32) ** 2, 0.0, 1.0))
        if len(orig) < len(arr):                     # o audio do filme acabou: o que falta fica como estava
            w[len(orig):] = 0.0
            orig = np.vstack([orig, np.zeros((len(arr) - len(orig), arr.shape[1]), np.float32)])
        if not w.any():
            return arr
        self.preenchidas += int((w >= 0.999).sum())
        self.misturadas += int(((w > 0) & (w < 0.999)).sum())
        return arr + orig * (w * self._ganho(pos, len(arr)))[:, None]


def _executar_fita(ler_bytes, escrever, C, sr, pedaco, atempo, modo, fita, limite_s, ganho, cancelar, prog):
    """A musica inteira seguindo a curva da fita (TocadorFita), em blocos de 1 s, ate o fim dela ou o limite."""
    toc = TocadorFita(ler_bytes, C, sr, pedaco, atempo, modo, fita, 0.0, limite_s)
    total = toc.N or 1
    n0, t_prog = 0, time.monotonic()
    while toc.N is None or n0 < toc.N:
        if cancelar.is_set():
            raise Cancelado()
        if toc.acabou(n0):
            break
        n1 = n0 + sr if toc.N is None else min(toc.N, n0 + sr)
        y = toc.gerar(n0, n1, cortar_no_fim=True)
        cortado = len(y) < n1 - n0                      # a musica acabou dentro deste bloco
        if len(y):
            if ganho is not None:
                g = ganho(n0, len(y))
                if g is not None:
                    y = y * g[:, None]
            escrever(y)
        n0 += len(y)
        if cortado:
            break
        if time.monotonic() - t_prog > 1.0:
            t_prog = time.monotonic()
            prog(min(99, int(100 * n0 / total)))


def montar_por_pedacos(src, idx, pedacos, atempo, saida, ferr, msg=None, prog=None, cancelar=None,
                       limite_s=None, modo_velocidade="tempo", fades=None, dur_s=None, fita=None, original=None):
    """
    Monta UMA dublagem (ou musica) na linha do tempo do FILME, em FLAC (sem perdas):
      pedacos: [[ini_filme, fim_filme, ini_dub], ...] em segundos (ini_dub no tempo ORIGINAL da dublagem).
      Entre os pedacos fica silencio; o que fica de fora da dublagem nao entra; nada passa de limite_s.
    A faixa e decodificada UMA vez, com a mesma linha do tempo da analise (aresample first_pts=0, que
    respeita o atraso embutido no arquivo), passa pela correcao de velocidade se houver (filtro_velocidade:
    modo 'tempo' ou 'fita'), e cada emenda ganha um cruzamento de 8 ms (sem estalos): veja MontadorPedacos.
      fades: (fade_entrada, fade_saida) de uma musica (EternalDub_musica.ganho_fades), no tempo do filme.
      dur_s: duracao da faixa (so para a precisao do modo 'fita').
      fita:  CurvaFita (1.5): a musica segue a variacao de velocidade da fita (um pedaco so): em vez dos pedacos
             do MontadorPedacos, o TocadorFita reamostra a musica inteira continuamente.
      original: 1.6.8: {"caminho", "pos", "ganho_db"} = o audio original do filme vai onde a dublagem nao tem som
             (antes do primeiro pedaco, nos buracos entre eles e depois do ultimo, ate o fim do audio do filme ou
             limite_s), no lugar do silencio. ganho_db: o volume igualado (0 = as amostras do original). Onde ele
             distorceria (pico acima de ORIGINAL_PICO_MAX), aquele buraco leva um ganho menor. O que foi feito volta
             em original["relatorio"].
    O arquivo final comeca no tempo 0 do filme.
    """
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    cancelar = cancelar or threading.Event()
    info = _sondar_faixa_audio(src, idx, ferr)
    sr = info["sr"]
    if fita is not None and len(pedacos) == 1:
        filtro, P = filtro_fita(atempo, modo_velocidade)[0], None
    else:
        fita = None
        filtro, atempo_ef = filtro_velocidade(sr, atempo, modo_velocidade, dur_s)
        P = plano_de_pedacos(pedacos, atempo_ef, sr, limite_s)
        if not P:
            raise RuntimeError(tr("Nenhum pedaço da dublagem cai dentro do filme."))
    ganho = musica.CurvaGanho(fades[0], fades[1], sr) if fades and (fades[0] or fades[1]) else None
    bits_flac = ["-sample_fmt", "s16"] if info["codec"] in ("pcm_s16le", "pcm_s16be", "flac", "alac") \
        and 0 < info["bits"] <= 16 else ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"]
    dec = [ferr.ffmpeg, "-v", "error", "-nostdin", "-i", src, "-map", "0:a:%d" % idx, "-vn", "-sn", "-dn",
           "-af", filtro, "-c:a", "pcm_f32le", "-fflags", "+bitexact", "-map_metadata", "-1", "-f", "wav", "pipe:1"]
    enc = [ferr.ffmpeg, "-v", "error", "-nostdin", "-y", "-ignore_length", "1", "-f", "wav", "-i", "pipe:0",
           "-map", "0:a:0", "-c:a", "flac", "-compression_level", "5"] + bits_flac + [saida]
    err_dec, err_enc = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    p_dec = subprocess.Popen(dec, stdout=subprocess.PIPE, stderr=err_dec, stdin=subprocess.DEVNULL,
                             creationflags=CRIAR_SEM_JANELA)
    p_enc = None
    ok = False
    try:
        fmt, C, bits = _cabecalho_wav(p_dec.stdout)
        if bits != 32:
            raise RuntimeError(tr("O FFmpeg não entregou o áudio da dublagem."))
        p_enc = subprocess.Popen(enc, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err_enc,
                                 creationflags=CRIAR_SEM_JANELA)
        p_enc.stdin.write(b"RIFF\xff\xff\xff\xffWAVEfmt " + len(fmt).to_bytes(4, "little") + fmt +
                          (b"\0" if len(fmt) & 1 else b"") + b"data\xff\xff\xff\xff")
        escrever = lambda arr: p_enc.stdin.write(np.ascontiguousarray(arr, dtype="<f4").tobytes())   # noqa: E731
        if fita is not None:
            _executar_fita(p_dec.stdout.read, escrever, C, sr, pedacos[0], atempo, modo_velocidade, fita, limite_s,
                           ganho, cancelar, prog)
        elif original is not None:
            fonte = FonteOriginal(ferr, original["caminho"], original["pos"], sr, C, cancelar=cancelar)
            try:
                dur_dub = _sondar_cache(src).fim_audio(idx) if os.path.isfile(src) else 0.0
                rel = preparar_preenchimento(P, sr, C, limite_s, original, ferr, cancelar,
                                             int(dur_dub / atempo_ef * sr) if dur_dub else None)
                pre = Preenchedor(fonte, rel["ganho"], rel["ganhos"])
                mont = MontadorPedacos(P, C, sr, p_dec.stdout.read, escrever, cancelar, prog, ganho=ganho,
                                       preencher=pre)
                mont.executar()
                mont.completar(int(round(limite_s * sr)) if limite_s else 1 << 62)
                if fonte.lidas == 0:
                    raise RuntimeError(tr("O FFmpeg não entregou o áudio original do filme.") + "\n" +
                                       fonte.texto_do_erro())
                rel.update(preenchido_s=pre.preenchidas / float(sr), misturado_s=pre.misturadas / float(sr),
                           total_s=mont.saida / float(sr))
                original["relatorio"] = rel
            finally:
                fonte.fechar()
        else:
            MontadorPedacos(P, C, sr, p_dec.stdout.read, escrever, cancelar, prog, ganho=ganho).executar()
        p_enc.stdin.close()
        rc = p_enc.wait()
        if rc != 0:
            err_enc.seek(0)
            raise RuntimeError(tr("O FFmpeg falhou ao gravar o FLAC da dublagem:\n%s")
                               % err_enc.read().decode("utf-8", "replace")[-800:])
        prog(100)
        ok = True
        return saida
    except RuntimeError as e:                    # junta o que o FFmpeg disse (arquivo ruim, faixa estranha...)
        if cancelar.is_set():
            raise Cancelado()
        try:
            p_dec.wait(5)
        except Exception:
            pass
        err_dec.seek(0)
        detalhe = err_dec.read().decode("utf-8", "replace").strip()[-600:]
        raise RuntimeError(str(e) + ("\n" + detalhe if detalhe else ""))
    except (BrokenPipeError, OSError):
        if cancelar.is_set():
            raise Cancelado()
        err_dec.seek(0)
        err_enc.seek(0)
        raise RuntimeError(tr("O FFmpeg falhou ao montar a dublagem:\n%s\n%s") % (
            err_dec.read().decode("utf-8", "replace")[-600:], err_enc.read().decode("utf-8", "replace")[-600:]))
    finally:
        for pr in (p_dec, p_enc):
            if pr is not None and pr.poll() is None:
                try:
                    pr.kill()
                except OSError:
                    pass
        for pr in (p_dec, p_enc):
            if pr is not None:
                try:
                    pr.wait(10)
                except Exception:
                    pass
                for fl in (pr.stdout, pr.stdin):
                    try:
                        if fl:
                            fl.close()
                    except Exception:
                        pass
        err_dec.close()
        err_enc.close()
        if not ok and os.path.exists(saida):
            try:
                os.remove(saida)
            except OSError:
                pass


# ----------------------------------------------------------------- 1.6.8: o audio original nos buracos da dublagem
ORIGINAL_GANHO_MAX_DB = 12.0      # o volume igualado nunca muda o original mais do que isto
ORIGINAL_PICO_MAX = 0.98          # o original igualado nunca passa disto (nada de distorcer)
ORIGINAL_QUADRO_S = 0.4           # quadros da medicao do volume
ORIGINAL_MIN_QUADROS = 10


def faixa_do_original(film, ref_pos=None, d=None):
    """
    Posicao (entre as faixas de AUDIO do filme) da faixa que vai nos buracos da dublagem `d`: a escolhida nela
    (d.original_faixa >= 0, se existir) ou, no automatico, a faixa de referencia (a mesma da sincronia), se ela nao
    for comentario/audiodescricao nem portugues; senao a primeira faixa no idioma original que nao seja extra; senao
    a referencia. None se o filme nao tem audio.
    """
    audios = list(film.audios) if film is not None else []
    if not audios:
        return None
    escolhida = getattr(d, "original_faixa", -1) if d is not None else -1
    if escolhida is not None and 0 <= int(escolhida) < len(audios):
        return int(escolhida)
    ref = ref_pos if ref_pos is not None and 0 <= int(ref_pos) < len(audios) else None
    if eh_show(d):                                     # 1.7: num show, o som do proprio video (a referencia)
        return int(ref) if ref is not None else audios[0].pos
    if ref is not None and not eh_extra(audios[ref]) and not eh_portugues(audios[ref].idioma):
        return int(ref)
    orig = idioma_original_auto(film)
    for f in audios:
        if orig and f.idioma == orig and not eh_extra(f):
            return f.pos
    for f in audios:
        if not eh_extra(f) and not eh_portugues(f.idioma):
            return f.pos
    return int(ref) if ref is not None else audios[0].pos


def eh_show(d):
    """1.7: a faixa e o audio de um SHOW (musica ao vivo)?"""
    return d is not None and d.tipo == fluxo.MUSICA and bool(getattr(d, "ao_vivo", False))


def preenche_com_original(d, film=None):
    """
    A faixa `d` leva o audio original nos buracos? Dublagem (1.6.8) ou show (1.7: o som do proprio video onde o audio
    do show nao tem o trecho), com a opcao ligada e que vira FLAC montado.
    """
    return (d.tipo == fluxo.DUBLAGEM or eh_show(d)) and bool(getattr(d, "preservar_original", False)) and \
        vai_virar_flac(d, film)


def buracos(d, film, limite_s=None, minimo_s=0.0):
    """
    1.6.8: onde a dublagem MONTADA nao tem som, no tempo do filme (s): antes do primeiro pedaco, entre pedacos que nao
    se emendam e depois do ultimo (ate o fim do filme ou `limite_s`). [(t0, t1), ...] com t1 - t0 >= minimo_s.
    So vale para dublagens que viram FLAC montado (vai_virar_flac); as outras devolvem [].
    """
    if not vai_virar_flac(d, film):
        return []
    return _lacunas(d, film, limite_s, minimo_s)


def _lacunas(d, film, limite_s=None, minimo_s=0.0):
    """Os buracos de buracos() pela geometria dos pedacos, sem perguntar se a faixa vira FLAC."""
    fim = float(limite_s) if limite_s else float(getattr(film, "duracao", 0.0) or 0.0)
    try:
        fim_a = max((film.fim_audio(f.pos) or 0.0) for f in film.audios) if film is not None and film.audios else 0
    except (AttributeError, IndexError):
        fim_a = 0.0
    if fim_a:
        fim = min(fim, fim_a) if fim else fim_a
    dur = duracao_da_faixa(d)
    a = float(d.atempo or 1.0)
    cobertos = []
    for fi, ff, di in sorted(pedacos_efetivos(d)):
        fim_ped = min(ff, fi + (dur - di) / a) if dur else ff
        if fim_ped > fi:
            cobertos.append((max(0.0, fi), fim_ped))
    out, t = [], 0.0
    for c0, c1 in cobertos:
        if c0 - t > max(minimo_s, 1e-3):
            out.append((t, min(c0, fim) if fim else c0))
        t = max(t, c1)
    if fim and fim - t > max(minimo_s, 1e-3):
        out.append((t, fim))
    return [(a_, b_) for a_, b_ in out if b_ > a_]


def assinatura_original(d, pos):
    """O volume do original e medido para esta sincronia e esta faixa do filme."""
    return "%s|%d" % (assinatura_sinc(d), -1 if pos is None else int(pos))


_GANHOS_ORIGINAL = OrderedDict()


def medir_ganho_original(film_caminho, pos, d, cancelar=None):
    """
    1.6.8: dB que levam o audio original (faixa `pos` do filme) ao volume da dublagem `d` ja sincronizada: a MEDIANA,
    quadro a quadro (0,4 s), da diferenca de nivel entre os dois onde ambos tem som, dentro dos pedacos da dublagem
    (0,5 s longe das emendas). Usa o audio leve de 8 kHz (o do cache das ondas). Limitado a +-ORIGINAL_GANHO_MAX_DB;
    com poucos quadros, 0. Devolve (ganho_db, quadros).
    """
    chave = (os.path.abspath(film_caminho), int(pos), os.path.abspath(d.arquivo), int(d.faixa),
             assinatura_original(d, pos))
    if chave in _GANHOS_ORIGINAL:
        return _GANHOS_ORIGINAL[chave]
    fa, fd = _sondar_cache(film_caminho), _sondar_cache(d.arquivo)
    a = carregar_completo(film_caminho, [pos], {pos: fa.audios[pos].codec}, fa.duracao, cancelar)[pos]
    b = carregar_completo(d.arquivo, [d.faixa], {d.faixa: fd.audios[d.faixa].codec}, fd.duracao, cancelar)[d.faixa]
    sr, Q, at = da.SR_AUDIO, ORIGINAL_QUADRO_S, float(d.atempo or 1.0)
    nq, nd = int(Q * sr), max(1, int(round(Q * at * sr)))
    difs = []
    for fi, ff, di in pedacos_efetivos(d):
        ff = min(ff, len(a) / sr, fi + (len(b) / sr - di) / at)
        t = max(0.0, fi) + 0.5
        while t + Q <= ff - 0.5:
            x = a[int(t * sr):int(t * sr) + nq].astype(np.float32)
            j = int(round((di + (t - fi) * at) * sr))
            y = b[j:j + nd].astype(np.float32) if j >= 0 else np.zeros(0, np.float32)
            t += Q
            if len(x) < nq // 2 or len(y) < nd // 2:
                continue
            ex, ey = float(np.mean(x * x)), float(np.mean(y * y))
            if ex > 32768.0 ** 2 * 1e-6 and ey > 32768.0 ** 2 * 1e-6:       # os dois acima de -60 dBFS
                difs.append(10.0 * np.log10(ey / ex))
    if len(difs) < ORIGINAL_MIN_QUADROS:
        res = (0.0, len(difs))
    else:
        res = (round(float(np.clip(np.median(difs), -ORIGINAL_GANHO_MAX_DB, ORIGINAL_GANHO_MAX_DB)), 1), len(difs))
    _GANHOS_ORIGINAL[chave] = res
    while len(_GANHOS_ORIGINAL) > 16:
        _GANHOS_ORIGINAL.popitem(last=False)
    return res


def ganho_do_original(film_caminho, pos, d, cancelar=None):
    """O ganho (dB) que a montagem usa: 0 sem igualar; senao o medido (guardado em d, ou medido agora e guardado)."""
    if not getattr(d, "original_igualar", True):
        return 0.0
    sinc = assinatura_original(d, pos)
    if d.original_ganho_db is not None and d.original_sinc == sinc:
        return float(d.original_ganho_db)
    g, _ = medir_ganho_original(film_caminho, pos, d, cancelar)
    d.original_ganho_db, d.original_sinc = g, sinc
    return g


def _buracos_do_plano(P, limite, fim_entrada=None):
    """
    [(o0, o1)] em amostras onde o plano nao tem dublagem (antes, entre e depois dos pedacos, ate `limite`).
    fim_entrada: quantas amostras a dublagem (ja na velocidade do filme) tem: um pedaco nao vai alem dela.
    """
    out, t = [], 0
    for o0, o1, i0 in P:
        if fim_entrada is not None:
            o1 = min(o1, o0 + max(0, fim_entrada - i0))
        if o1 <= o0:
            continue
        if o0 > t:
            out.append((t, o0))
        t = max(t, o1)
    if limite is not None and limite > t:
        out.append((t, limite))
    return out


def _pico_do_trecho(ferr, caminho, pos, sr, C, t0, t1, cancelar=None):
    """Pico (amplitude, 0..) do audio da faixa `pos` do filme em [t0, t1] s, no formato da montagem (taxa, canais)."""
    ini = max(0.0, t0 - 0.3)
    cmd = [ferr.ffmpeg, "-v", "error", "-nostdin", "-ss", "%.6f" % ini, "-t", "%.6f" % (t1 - ini + 0.3),
           "-i", caminho, "-map", "0:a:%d" % int(pos), "-vn", "-sn", "-dn", "-af", "aresample=async=1:first_pts=0",
           "-ac", str(int(C)), "-ar", str(int(sr)), "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=CRIAR_SEM_JANELA)
    pico = 0.0
    try:
        while True:
            if cancelar is not None and cancelar.is_set():
                raise Cancelado()
            dados = p.stdout.read(1 << 20)
            if not dados:
                break
            x = np.frombuffer(dados[:len(dados) // 4 * 4], dtype="<f4")
            if len(x):
                pico = max(pico, float(np.abs(x).max()))
    finally:
        if p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
        p.wait()
        p.stdout.close()
    return pico


def preparar_preenchimento(P, sr, C, limite_s, original, ferr, cancelar=None, fim_entrada=None):
    """
    O ganho de cada buraco do plano P (amostras) e o relatorio: {"ganho", "ganho_db", "ganhos" [(o0, o1, g)],
    "buracos" [(t0, t1)] (s), "reduzidos" [(t0, t1, db)], "pos"}. Com o volume igualado acima de 0 dB, cada buraco
    tem o pico conferido no proprio original e, se fosse distorcer, leva so o ganho que cabe (nunca abaixo de 0 dB:
    o original sem mudanca nunca distorce).
    """
    lim = int(round(limite_s * sr)) if limite_s else None
    buracos_ = [(a, b) for a, b in _buracos_do_plano(P, lim, fim_entrada) if b > a]
    return ganhos_dos_buracos(ferr, original["caminho"], original["pos"], sr, C, buracos_,
                              original.get("ganho_db"), cancelar)


def ganhos_dos_buracos(ferr, caminho, pos, sr, C, buracos_, ganho_db, cancelar=None, folga_s=0.008):
    """
    O ganho de cada buraco [(o0, o1)] (amostras) do audio da faixa `pos` de `caminho`: com o volume igualado acima de
    0 dB, cada buraco tem o pico conferido no proprio audio e, se fosse distorcer, leva so o ganho que cabe (nunca
    abaixo de 0 dB). Devolve o relatorio de preparar_preenchimento.
    """
    g_db = float(ganho_db or 0.0)
    g = float(10.0 ** (g_db / 20.0))
    F = max(1, int(round(folga_s * sr)))
    ganhos, reduzidos = [], []
    if g > 1.0 + 1e-9:
        for a, b in buracos_:
            pico = _pico_do_trecho(ferr, caminho, pos, sr, C, a / sr, b / sr, cancelar)
            if pico * g > ORIGINAL_PICO_MAX:
                gi = max(1.0, ORIGINAL_PICO_MAX / pico)
                ganhos.append((max(0, a - F), b + F, gi))
                reduzidos.append((a / sr, b / sr, 20.0 * np.log10(gi)))
    return {"ganho": g, "ganho_db": g_db, "ganhos": ganhos, "reduzidos": reduzidos, "pos": int(pos),
            "buracos": [(a / sr, b / sr) for a, b in buracos_]}


def pedacos_efetivos(d):
    """Pedacos de uma dublagem processada: o mapa (com o ajuste fino) ou, so com velocidade, um pedaco unico."""
    aj = d.atraso_ms / 1000.0
    if d.trechos:
        return [[fi + aj, ff + aj, di] for fi, ff, di in d.trechos]
    # tempo_filme = tempo_dub / atempo + atraso
    return [[max(0.0, aj), 1e7, max(0.0, -aj) * d.atempo]]


def limite_da_faixa(d, film, teste=False):
    """Ate onde (s do filme) a faixa montada vai: a musica termina junto com a imagem; a dublagem, 1 s depois do fim."""
    if d.eh_musica():
        fim = fim_do_video(film) or ((film.duracao or 0) + 1.0)
        return min(300.0, fim) if teste else fim
    return 300.0 if teste else (film.duracao or 0) + 1.0


LACUNA_SHOW_MIN_S = 0.1           # 1.7: trecho do video sem o audio do show mais curto que isto nao e preenchido


def vai_virar_flac(d, film=None):
    """
    A faixa entra no arquivo como FLAC montado (e nao por copia exata)? Com correcao de velocidade, sincronia por
    trechos e, numa musica, com as pontas copiadas do clipe ou quando ela passaria do fim do video.
    """
    if d.trechos or abs(d.atempo - 1.0) > 1e-9:
        return True
    if eh_show(d) and d.preservar_original and film is not None and \
            _lacunas(d, film, limite_da_faixa(d, film), LACUNA_SHOW_MIN_S):
        return True                # 1.7: o som do video entra onde o show nao tem o trecho: a faixa e montada
    if d.eh_musica():
        if d.tem_fades() or d.segue_fita() or camadas_mantidas(d):     # 1.6.3: a fala do clipe por cima
            return True
        if d.atraso_ms < 0:        # 1.6: o clipe comeca no meio da musica: ela entra na amostra exata (a copia so
            return True            # corta entre quadros do FLAC, ate ~90 ms depois), com uma subida de 8 ms
        if film is not None:
            fim, dur = fim_do_video(film), duracao_da_faixa(d)
            if fim and dur and d.atraso_ms / 1000.0 + dur > fim + 0.05:
                return True
    return False


def _preparar_dublagens(dubs, film, tmp, ferr, msg, prog=None, cancelar=None, teste=False, ref_pos=None):
    """
    Dublagens com correcao de velocidade ou sincronia por trechos (e musicas com pontas ou mais longas que o video)
    viram FLAC ja na linha do tempo do filme (atraso 0). As outras seguem por copia exata, com o atraso aplicado
    na juncao.
    1.6.8: numa dublagem montada com preservar_original, onde ela nao tem som vai o audio original do filme (a faixa
    de faixa_do_original(film, ref_pos, d)); o relatorio da fonte leva "original" (preparar_preenchimento + o quanto
    foi preenchido).
    """
    prog = prog or (lambda v: None)
    fontes = []
    for i, d in enumerate(dubs, 1):
        src, idx, atraso = d.arquivo, d.faixa, d.atraso_ms
        if vai_virar_flac(d, film):
            if d.eh_musica():
                if eh_show(d) and preenche_com_original(d, film) and not d.trechos:
                    msg(tr("Show %d: montando o áudio do show com o som do vídeo onde ele não tem o trecho (só esta "
                           "faixa vira FLAC, sem perdas)...") % i)
                elif d.trechos:
                    msg(tr("Música %d: montando trecho por trecho (%d trechos; só esta faixa vira FLAC, sem "
                           "perdas)...") % (i, len(d.trechos)))
                elif camadas_mantidas(d) and not (d.segue_fita() or abs(d.atempo - 1.0) > 1e-9 or d.tem_fades()):
                    msg(tr("Música %d: pondo a fala do clipe por cima da master nos trechos escolhidos (só esta faixa "
                           "vira FLAC, sem perdas fora deles)...") % i)
                elif d.segue_fita():
                    msg(tr("Música %d: seguindo a velocidade da fita ao longo da música (só esta faixa vira FLAC, "
                           "sem perdas)...") % i)
                elif abs(d.atempo - 1.0) > 1e-9:
                    msg(tr("Música %d: corrigindo a velocidade (só esta faixa vira FLAC, sem perdas)...") % i)
                else:
                    msg(tr("Música %d: seguindo o clipe no começo e no fim (só esta faixa vira FLAC, sem perdas)...")
                        % i)
            elif d.trechos:
                msg(tr("Dublagem %d: montando trecho por trecho (%d trechos; só esta dublagem vira FLAC, "
                       "sem perdas)...") % (i, len(d.trechos)))
            else:
                msg(tr("Dublagem %d: corrigindo a velocidade (só esta dublagem vira FLAC, sem perdas)...") % i)
            novo = os.path.join(tmp, "dub%d_sincronizada.mka" % i)
            relatorio = None
            if d.eh_musica() and master.cabe_na_memoria(src, idx, ferr, duracao_da_faixa(d)):
                # 1.6: a master inteira na memoria, conferida, e cada amostra tirada dela pelo indice
                fluxo.exigir(d.tipo, "montar_musica")
                espec = especificacao_camadas(film, d)
                if espec:
                    msg(tr("Música %d: lendo o som do clipe nos trechos das camadas e separando a fala da música "
                           "dele...") % i)
                original_m = _original_do_show(film, d, ref_pos, ferr, cancelar, msg, i)
                relatorio = master.montar_musica(src, idx, pedacos_efetivos(d), d.atempo, novo, ferr, prog, cancelar,
                                                 limite_s=limite_da_faixa(d, film, teste), fades=d.fades(),
                                                 fita=curva_fita(d), camadas=espec, original=original_m)
                for linha in descrever_montagem(i, d, relatorio):
                    msg(linha)
                if relatorio.get("original"):
                    for linha in descrever_preenchimento(i, relatorio["original"], show=True):
                        msg(linha)
            else:
                if camadas_mantidas(d):
                    msg(tr("Música %d: ATENÇÃO: as camadas (fala do clipe por cima) não foram aplicadas: esta música "
                           "é longa demais ou tem mais de 2 canais para ser montada na memória.") % i)
                fita = d.modo_velocidade == "fita"
                original = None
                if preenche_com_original(d, film):
                    fluxo.exigir(d.tipo, "preservar_original")
                    pos_o = faixa_do_original(film, ref_pos, d)
                    if pos_o is not None:
                        g_db = ganho_do_original(film.caminho, pos_o, d, cancelar)
                        original = {"caminho": film.caminho, "pos": pos_o, "ganho_db": g_db}
                        f_o = film.audios[pos_o]
                        if eh_show(d):
                            msg(tr("Show %d: onde o áudio do show não tem o trecho do vídeo, entra o som do próprio "
                                   "vídeo (faixa %d: %s)%s.") % (i, pos_o, f_o.rotulo(), (
                                       tr(", igualado ao volume do show (%+.1f dB)") % g_db) if abs(g_db) >= 0.05
                                    else tr(", com as amostras do vídeo")))
                        else:
                            msg(tr("Dublagem %d: onde ela não tem o trecho do filme, entra o áudio original (faixa "
                                   "%d: %s)%s.") % (i, pos_o, f_o.rotulo(), (
                                       tr(", igualado ao volume da dublagem (%+.1f dB)") % g_db) if abs(g_db) >= 0.05
                                    else tr(", com as amostras do original")))
                montar_por_pedacos(src, idx, pedacos_efetivos(d), d.atempo, novo, ferr, msg, prog, cancelar,
                                   limite_s=limite_da_faixa(d, film, teste), modo_velocidade=d.modo_velocidade,
                                   fades=d.fades(),
                                   dur_s=duracao_da_faixa(d) if fita else None, fita=curva_fita(d),
                                   original=original)
                if original is not None and original.get("relatorio"):
                    relatorio = {"original": original["relatorio"]}
                    for linha in descrever_preenchimento(i, original["relatorio"], show=eh_show(d)):
                        msg(linha)
            src, idx, atraso = novo, 0, 0
            fontes.append({"d": d, "src": src, "idx": idx, "atraso": atraso, "relatorio": relatorio})
            continue
        if d.eh_musica():
            msg(tr("Música %d: entra por cópia exata (o arquivo original da música, sem recodificar).") % i)
        fontes.append({"d": d, "src": src, "idx": idx, "atraso": atraso})
    return fontes


# ----------------------------------------------------------------- exportar so o audio (1.6.6)
FORMATOS_AUDIO = ("flac", "wav", "original")
EXT_FORMATO = {"flac": ".flac", "wav": ".wav", "original": ".mka"}
_PCM = {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}
CODECS_SEM_PERDAS = ("flac", "alac", "truehd", "mlp", "wavpack", "tta", "ape") + tuple(
    "pcm_" + x for x in ("s16le", "s16be", "s24le", "s24be", "s32le", "s32be", "u8", "s8", "bluray", "dvd"))


def formato_do_caminho(caminho):
    """.flac -> flac, .wav -> wav, .mka/.mkv -> original (copia exata)."""
    ext = os.path.splitext(caminho)[1].lower()
    return {".flac": "flac", ".wav": "wav", ".mka": "original", ".mkv": "original"}.get(ext)


_PCM_FLUTUANTE = {"pcm_f32le": "pcm_f32le", "pcm_f32be": "pcm_f32le", "pcm_f64le": "pcm_f64le", "pcm_f64be": "pcm_f64le"}


def bits_da_exportacao(info):
    """
    Profundidade do FLAC/WAV: a da fonte, se ela for sem perdas (16, 24 ou 32 bits inteiros); 24 bits para fontes
    com perdas (AC3, DTS, AAC, MP3...), cujo decodificador entrega ponto flutuante (24 bits ficam muito abaixo do
    ruido de qualquer gravacao). FLAC e WAV levam sempre as MESMAS amostras.
    """
    b = int(info.get("bits") or 0)
    if info.get("codec") not in CODECS_SEM_PERDAS:
        return 24
    if 0 < b <= 16:
        return 16
    return 32 if b > 24 else 24


def _md5_pcm(caminho, idx, filtro, pcm, ferr, cancelar=None):
    """MD5 das amostras decodificadas (no formato `pcm`: pcm_s16le, pcm_s24le, pcm_f32le...), depois do filtro."""
    cmd = [ferr.ffmpeg, "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:%d" % idx, "-af", filtro,
           "-c:a", pcm, "-f", "md5", "-"]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                       creationflags=CRIAR_SEM_JANELA)
    if cancelar is not None and cancelar.is_set():
        raise Cancelado()
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip()[-800:])
    return p.stdout.decode("ascii", "replace").strip().replace("MD5=", "")


def _parcial(saida):
    """Nome provisorio ao lado do arquivo pedido (o nome final so depois de conferido): x.flac -> x.parcial.flac."""
    raiz, ext = os.path.splitext(saida)
    return raiz + ".parcial" + ext


def _nao_conferido(saida):
    raiz, ext = os.path.splitext(saida)
    return raiz + "_NAO_CONFERIDO" + ext


def faixa_do_filme_como_dublagem(film, pos):
    """
    1.6.8: uma faixa de audio do PROPRIO filme vista como "dublagem" de atraso 0 (para exportar so o audio dela: o
    arquivo comeca no instante 0 do filme e as amostras sao as da faixa).
    """
    f = film.audios[pos]
    nome = f.titulo or (nome_do_idioma(f.idioma) if idioma_definido(f.idioma) else "") or \
        tr("Faixa %d do filme") % pos
    return Dublagem(arquivo=film.caminho, faixa=int(pos), nome=nome, idioma=f.idioma or "", atraso_ms=0,
                    tipo=fluxo.DUBLAGEM, preservar_original=False)


# o MKA nao aceita o LPCM do DVD e do Blu-ray como ele esta (o EternalRemux faz o mesmo: vira FLAC, mesmas amostras)
CODECS_LPCM_DE_DISCO = ("pcm_dvd", "pcm_bluray")


def exportar_audio(film, d, saida, formato, ferr, msg=None, prog=None, cancelar=None, ref_pos=None):
    """
    Grava SO a faixa sincronizada (sem o video), na linha do tempo do filme: a amostra 0 do arquivo e o instante 0
    do filme. E a mesma faixa que entraria no MKV (velocidade, trechos, pontas, fita e camadas aplicados).

      flac / wav: as amostras decodificadas; o atraso vira silencio no comeco (ou o comeco cortado), contado em
                  AMOSTRAS. Conferido: o MD5 das amostras exportadas (depois do silencio) e igual ao da fonte.
                  1.6.7: PCM em ponto flutuante (WAV de 32 bits float, comum no Audacity) vai em WAV float, igual;
                  o FLAC so guarda inteiros, entao nele ele vai em 24 bits (com aviso).
      original:   o formato da propria faixa (MKA, copia exata dos pacotes, sem recodificar). O atraso fica nas
                  marcas de tempo do MKA (como no MKV gerado); atraso negativo corta entre quadros e devolve o resto
                  pelo tempo inicial, como na geracao. Faixas que precisam ser montadas (velocidade, trechos...) ja
                  sao um FLAC na linha do tempo do filme: vao nele.
    1.6.7: o arquivo e escrito com nome provisorio (.parcial) e so recebe o nome pedido depois de conferido; se a
    conferencia falhar, fica com _NAO_CONFERIDO no nome (um arquivo bom que ja existia com o nome pedido nao e
    apagado); erro ou cancelamento no meio apagam o provisorio.
    1.6.8: `d` tambem pode ser uma faixa do proprio filme (faixa_do_filme_como_dublagem). No formato original, o LPCM
    de DVD/Blu-ray (que o MKA nao aceita como esta) vai em FLAC dentro do MKA, com as mesmas amostras (conferidas).
    Numa dublagem montada com o audio original nos buracos, o relatorio traz "original". ref_pos: veja montar().
    Devolve um relatorio (dict): ... conferido, exata (as amostras/pacotes sao os da fonte, sem arredondar nada),
    aviso (texto para a pessoa, ou "").
    """
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    cancelar = cancelar or threading.Event()
    if formato not in FORMATOS_AUDIO:
        raise ValueError(formato)
    validar(film, [d])
    final = saida
    saida = _parcial(final)
    tmp = tempfile.mkdtemp(prefix="eternaldub_audio_")
    try:
        montada = vai_virar_flac(d, film)
        fontes = _preparar_dublagens([d], film, tmp, ferr, msg, lambda v: prog(int(v * 0.6)),
                                     cancelar, ref_pos=ref_pos)
        f = fontes[0]
        src, idx, atraso = f["src"], f["idx"], int(f["atraso"])
        info = _sondar_faixa_audio(src, idx, ferr)
        if formato == "original" and info["codec"] in CODECS_LPCM_DE_DISCO:
            formato_pedido, formato = "original", "flac"            # (vai em FLAC, dentro do MKA pedido)
        else:
            formato_pedido = formato
        sr = info["sr"]
        base_prog = 60 if montada else 0
        rel = {"formato": formato, "saida": final, "sr": sr, "canais": info["canais"], "codec_fonte": info["codec"],
               "montada": montada, "atraso_ms": atraso, "amostras_atraso": 0, "bits": None, "conferido": False,
               "copia_exata": False, "relatorio_montagem": f.get("relatorio"), "exata": False, "aviso": "",
               "flutuante": False, "com_perdas": info["codec"] not in CODECS_SEM_PERDAS + tuple(_PCM_FLUTUANTE),
               "original": (f.get("relatorio") or {}).get("original"), "lpcm_em_flac": formato_pedido != formato}
        if rel["lpcm_em_flac"]:
            rel["aviso"] = tr("O formato original (%s, o LPCM do disco) não cabe num MKA como ele está: foi em FLAC "
                              "dentro do MKA, com as mesmas amostras (conferidas uma a uma).") % info["codec"]

        def conferido(ok, texto):
            """Nome final se conferido; senao _NAO_CONFERIDO no nome e o erro."""
            rel["conferido"] = bool(ok)
            if ok:
                os.replace(saida, final)
                return
            ruim = _nao_conferido(final)
            os.replace(saida, ruim)
            raise RuntimeError(texto + "\n" + tr("O arquivo ficou com o nome: %s") % ruim)
        meta = ["-metadata", "title=%s" % d.nome]
        if d.idioma:
            meta += ["-metadata", "language=%s" % normalizar_idioma(d.idioma)]
        if formato == "original":
            cmd = [ferr.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "error", "-y"]
            if atraso > 0:
                cmd += ["-itsoffset", "%dms" % atraso]
            cmd += ["-i", src]
            if atraso < 0:
                msg(tr("Cortando o começo da faixa (cópia exata, sem recodificar)..."))
                corte = os.path.join(tmp, "corte.mka")
                _rodar([ferr.ffmpeg, "-y", "-v", "error", "-nostdin", "-i", src, "-map", "0:a:%d" % idx, "-c", "copy",
                        "-ss", "%dms" % (-atraso), corte], cancelar=cancelar)
                resto = inicio_do_arquivo(corte, ferr)
                cmd = [ferr.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "error", "-y"]
                if resto > 0:
                    cmd += ["-itsoffset", "%.6f" % resto]
                cmd += ["-i", corte]
                idx = 0
            cmd += ["-map", "0:a:%d" % idx, "-c", "copy", "-map_metadata", "-1", "-map_chapters", "-1",
                    "-metadata:s:a:0", "title=%s" % d.nome]
            if d.idioma:
                cmd += ["-metadata:s:a:0", "language=%s" % normalizar_idioma(d.idioma)]
            cmd += ["-f", "matroska", saida]
            _rodar(cmd, cancelar=cancelar)
            rel["copia_exata"] = rel["exata"] = atraso >= 0
            # os pacotes tem de ser os mesmos da fonte (ou do FLAC montado); com o comeco cortado, os do corte
            # (1.6.7: antes, este caso nao era conferido)
            h1 = _hashes(src if atraso >= 0 else os.path.join(tmp, "corte.mka"), ["0:a:%d" % idx], ferr,
                         cancelar=cancelar)
            h2 = _hashes(saida, ["0:a:0"], ferr, cancelar=cancelar)
            conferido(bool(h1) and h1 == h2, tr("A conferência falhou: os pacotes exportados não são iguais aos da "
                                                "faixa."))
            prog(100)
            return rel
        bits = bits_da_exportacao(info)
        pcm = _PCM[bits]                                 # o formato das amostras na conferencia (e no WAV)
        flutuante = _PCM_FLUTUANTE.get(info["codec"])
        if flutuante:
            rel["flutuante"] = True
            if formato == "wav":                         # o WAV guarda ponto flutuante: as amostras vao iguais
                pcm = flutuante
                bits = 64 if "64" in flutuante else 32
            else:
                rel["aviso"] = tr("A faixa é PCM em ponto flutuante e o FLAC só guarda números inteiros: as amostras "
                                  "foram arredondadas para 24 bits (bem abaixo do ruído de qualquer gravação, mas não "
                                  "são as mesmas). Para a cópia exata, exporte em WAV ou no formato original.")
        rel["bits"] = bits
        rel["exata"] = not rel["com_perdas"] and not (flutuante and formato != "wav")
        n = int(round(atraso * sr / 1000.0))
        rel["amostras_atraso"] = n
        base = "aresample=async=1:first_pts=0"           # a mesma linha do tempo da analise e da montagem
        filtro = base
        if n > 0:
            filtro += ",adelay=delays=%dS:all=1" % n
        elif n < 0:
            filtro += ",atrim=start_sample=%d,asetpts=N/SR/TB" % -n
        if formato == "flac":
            codec = ["-c:a", "flac", "-sample_fmt", "s16" if bits == 16 else "s32"]
            if bits == 24:
                codec += ["-bits_per_raw_sample", "24"]
            elif bits == 32:
                codec += ["-strict", "experimental"]
            if rel["lpcm_em_flac"]:
                codec += ["-f", "matroska"]
        else:
            codec = ["-c:a", pcm, "-rf64", "auto"]
        msg(tr("Exportando a faixa como %s (%d bits, %d Hz; atraso de %d ms = %d amostras)...")
            % (formato.upper(), bits, sr, atraso, n))
        if rel["aviso"]:
            msg(rel["aviso"])
        total = max(1.0, (film.duracao or 0) + 1.0)
        cmd = [ferr.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "error", "-progress", "pipe:1", "-y",
               "-i", src, "-map", "0:a:%d" % idx, "-vn", "-sn", "-dn", "-map_metadata", "-1", "-af", filtro] + \
            codec + meta + [saida]

        def ler(l):
            if l.startswith("out_time="):
                prog(base_prog + int((100 - base_prog) * 0.8 * min(1.0, _segundos(l[9:]) / total)))
        _rodar(cmd, ler, cancelar=cancelar)
        if not os.path.isfile(saida):
            raise RuntimeError(tr("O arquivo de áudio não foi criado."))
        # conferencia: depois do silencio do atraso, as amostras exportadas sao as da faixa, uma a uma
        msg(tr("Conferindo amostra por amostra..."))
        md5_saida = _md5_pcm(saida, 0, "atrim=start_sample=%d,asetpts=N/SR/TB" % n if n > 0 else "anull", pcm,
                             ferr, cancelar)
        filtro_fonte = base + (",atrim=start_sample=%d,asetpts=N/SR/TB" % -n if n < 0 else "")
        md5_fonte = _md5_pcm(src, idx, filtro_fonte, pcm, ferr, cancelar)
        rel["md5"] = md5_saida
        conferido(md5_saida == md5_fonte, tr("A conferência falhou: as amostras exportadas não são iguais às da "
                                             "faixa sincronizada."))
        prog(100)
        return rel
    finally:
        if os.path.isfile(saida):                  # erro ou cancelamento no meio: o provisorio sai
            try:
                os.remove(saida)
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


def fmt_trecho(t0, t1):
    return "%s-%s" % (fmt_tempo_curto(t0), fmt_tempo_curto(t1))


def descrever_preenchimento(i, rel, show=False):
    """
    1.6.8: o relatorio do audio original nos buracos (preparar_preenchimento + montagem) em linhas do Registro.
    show (1.7): o som do proprio video onde o audio do show nao tem o trecho.
    """
    linhas = []
    b = [x for x in rel.get("buracos", []) if x[1] - x[0] >= 0.0005]
    if not b:
        linhas.append(tr("Show %d: o áudio do show cobre o vídeo inteiro: o som do vídeo não foi usado.") % i if show
                      else tr("Dublagem %d: ela cobre o filme inteiro: o áudio original não foi usado.") % i)
        return linhas
    total = sum(x[1] - x[0] for x in b)
    if show:
        linhas.append(tr("Show %d: o som do próprio vídeo em %d trecho(s), %.1f s no total (o resto é o áudio do "
                         "show; cruzamentos de %.2f s nas passagens).") % (i, len(b), total, master.CRUZA_SHOW_S))
    else:
        linhas.append(tr("Dublagem %d: áudio original em %d trecho(s), %.1f s no total (o resto é a dublagem, amostra "
                         "por amostra como antes).") % (i, len(b), total))
    longos = sorted(b, key=lambda x: x[1] - x[0], reverse=True)[:8]
    linhas.append("   " + ", ".join("%s (%.1f s)" % (fmt_trecho(t0, t1), t1 - t0) for t0, t1 in sorted(longos)) +
                  (" ..." if len(b) > len(longos) else ""))
    for t0, t1, db in rel.get("reduzidos", []):
        linhas.append((tr("   em %s o som do vídeo foi igualado só até %+.1f dB (com mais, ele distorceria).") if show
                       else tr("   em %s o original foi igualado só até %+.1f dB (com mais, ele distorceria)."))
                      % (fmt_trecho(t0, t1), db))
    return linhas


def _original_do_show(film, d, ref_pos, ferr, cancelar, msg, i):
    """
    1.7: o som do proprio video para montar_musica (o argumento `original`), se o show `d` o usa; senao None. O ganho
    e o medido (ganho_do_original: o audio do show sobre o som do video onde os dois tocam).
    """
    if not preenche_com_original(d, film):
        return None
    fluxo.exigir(d.tipo, "preservar_original")
    pos_o = faixa_do_original(film, ref_pos, d)
    if pos_o is None:
        return None
    g_db = ganho_do_original(film.caminho, pos_o, d, cancelar)
    caminho = film.caminho
    f_o = film.audios[pos_o]
    msg(tr("Show %d: onde o áudio do show não tem o trecho do vídeo, entra o som do próprio vídeo (faixa %d: %s)%s.")
        % (i, pos_o, f_o.rotulo(), (tr(", igualado ao volume do show (%+.1f dB)") % g_db) if abs(g_db) >= 0.05
           else tr(", com as amostras do vídeo")))

    def abrir(sr, C):
        return FonteOriginal(ferr, caminho, pos_o, sr, C, cancelar=cancelar)

    def preparar(sr, C, buracos_):
        rel = ganhos_dos_buracos(ferr, caminho, pos_o, sr, C, buracos_, g_db, cancelar)
        return rel["ganhos"], rel
    return {"abrir": abrir, "preparar": preparar, "ganho_db": g_db, "pos": pos_o}


def descrever_montagem(i, d, rel):
    """O relatorio de EternalDub_master.montar_musica em linhas para o Registro."""
    linhas = []
    if rel["exata"] and rel["md5_master"]:
        linhas.append(tr("Música %d: master lida inteira e conferida com o MD5 gravado no próprio FLAC (%d amostras, "
                         "%d bits, %d Hz).") % (i, rel["amostras_master"], rel["bits_master"], rel["sr"]))
    elif rel["exata"]:
        linhas.append(tr("Música %d: master lida inteira, sem nenhum filtro (%d amostras, %d bits, %d Hz).")
                      % (i, rel["amostras_master"], rel["bits_master"], rel["sr"]))
    else:
        linhas.append(tr("Música %d: a fonte (%s) não é um formato sem perdas; foi lida em ponto flutuante.")
                      % (i, rel["codec"] or "?"))
    if rel.get("aviso"):
        linhas.append(tr("Música %d: ATENÇÃO: %s.") % (i, rel["aviso"]))
    if rel["copia_exata"]:
        usadas = rel["identicas"] + rel["transicao"] + rel["alteradas_por_fade"] + rel.get("alteradas_por_camada", 0)
        if rel.get("original") is not None and rel.get("transicao_s", 0.008) > 0.02:     # 1.7: o show
            linhas.append(tr("Música %d: %d das %d amostras da música no arquivo final são cópias exatas da master "
                             "(%.4f%%); %d nos cruzamentos de %.2f s com o som do vídeo; %d no fade do clipe.")
                          % (i, rel["identicas"], usadas, 100.0 * rel["identicas"] / max(1, usadas), rel["transicao"],
                             rel["transicao_s"], rel["alteradas_por_fade"]))
        else:
            linhas.append(tr("Música %d: %d das %d amostras da música no arquivo final são cópias exatas da master "
                             "(%.4f%%); %d em transições de 8 ms; %d no fade do clipe.")
                          % (i, rel["identicas"], usadas, 100.0 * rel["identicas"] / max(1, usadas), rel["transicao"],
                             rel["alteradas_por_fade"]))
    elif not rel.get("reamostrada", True):
        linhas.append(tr("Música %d: a fonte não é sem perdas: as amostras decodificadas dela entram sem reamostrar "
                         "(mesma velocidade), gravadas em 24 bits.") % i)
    else:
        linhas.append(tr("Música %d: reamostrada para acompanhar o clipe (velocidade x%.6f%s). Cada amostra é calculada "
                         "da master por um filtro longo (erro abaixo de -130 dB: do tamanho do passo dos 24 bits em "
                         "que ela é gravada); não é mais uma cópia amostra a amostra.")
                      % (i, 1.0 / float(d.atempo or 1.0), tr(" e a curva da fita") if d.segue_fita() else ""))
    for c in rel.get("camadas") or []:
        if c.get("inteiro_s", 0.0) > 0.05 and c["fim"] <= c["inteiro_s"] + 0.25:     # 1.6.7: so o comeco do clipe
            linhas.append(tr("Música %d: de 0:00 a %s, antes de a música entrar: o som do clipe inteiro, sem separar "
                             "nada, %+.1f dB (o mesmo equilíbrio com a música que ele tem no clipe).")
                          % (i, fmt_tempo_curto(c["inteiro_s"]), c["ganho_db"]))
            continue
        if c.get("abaixa_db", 0.0) < -0.5:
            linhas.append(tr("Música %d: camada de %s a %s: a fala do clipe (%s a %s) por cima da master, %+.1f dB; a "
                             "master abaixada como no clipe (até %.1f dB).")
                          % (i, fmt_tempo_curto(c["ini_r"]), fmt_tempo_curto(c["fim_r"]), fmt_tempo_curto(c["ini"]),
                             fmt_tempo_curto(c["fim"]), c["ganho_db"], c["abaixa_db"]))
        else:
            linhas.append(tr("Música %d: camada de %s a %s: a fala do clipe por cima da master, %+.1f dB (a master no "
                             "volume dela).")
                          % (i, fmt_tempo_curto(c["ini"]), fmt_tempo_curto(c["fim"]), c["ganho_db"]))
        if c.get("modo") == "voz" and c.get("antes_s", 0.0) > 0.05:
            linhas.append("   " + tr("(de 0:00 até a música entrar, %.1f s: só a voz do clipe, isolada)") % c["antes_s"])
        if c.get("inteiro_s", 0.0) > 0.05:
            linhas.append("   " + tr("(de 0:00 até a música entrar, %.1f s, o som do clipe vai inteiro, sem separar nada)")
                          % c["inteiro_s"])
        if c.get("reduzido_db", 0.0) > 0.05:
            linhas.append("   " + tr("(a fala foi abaixada %.1f dB para a soma não passar do volume máximo)")
                          % c["reduzido_db"])
        if c.get("regiao_db", 0.0) < -0.05:
            linhas.append("   " + tr("(a master já está no volume máximo ali: o trecho inteiro desceu %.1f dB para a "
                                     "fala caber)") % -c["regiao_db"])
    if rel.get("alteradas_por_camada"):
        linhas.append(tr("Música %d: %d amostras nas camadas não são mais cópia da master (a soma com a fala); fora "
                         "delas, nada mudou.") % (i, rel["alteradas_por_camada"]))
    linhas.append(tr("Música %d: FLAC gravado e conferido (lido de volta, idêntico ao que foi montado).") % i)
    return linhas


def fmt_tempo_curto(s):
    """0:04.2 (minutos:segundos com um decimo)."""
    s = max(0.0, float(s))
    m = int(s // 60)
    return "%d:%04.1f" % (m, s - 60 * m)


def conferir_musica(saida, pos_musica, pos_clipe, ferr, cancelar=None, clipe=None):
    """
    A PROVA FINAL de uma musica, no arquivo gerado: le inteira a faixa da musica (`pos_musica`, entre os audios do
    arquivo gerado) e o som original do clipe, e mede a diferenca entre os dois a cada segundo, pela forma de onda
    (EternalDub_alinhamento.conferir_sincronia). Devolve o dict de la (n, mediana_ms, min_ms, max_ms, fora, janelas,
    sem_musica, ok) mais "referencia":
      'arquivo'  o som do clipe foi lido do proprio arquivo gerado (`pos_clipe`): e o que o player vai tocar;
      'original' o som do clipe NAO entrou no arquivo gerado (pos_clipe None): ele e lido do clipe original
                 (`clipe` = (caminho, posicao da faixa)). As duas leituras sao postas na mesma linha do tempo pelo
                 comeco do VIDEO de cada arquivo (o que os dois tem em comum).
    """
    vazio = {"n": 0, "mediana_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0, "fora": [], "sem_musica": 0, "janelas": 0,
             "ok": False, "referencia": "arquivo" if pos_clipe is not None else "original"}
    arq = sondar_arquivo(saida)
    dur = arq.duracao or 0.0
    if arq.imagens and arq.imagens[0].duracao > 0:
        dur = min(dur, arq.imagens[0].duracao) if dur else arq.imagens[0].duracao
    if dur <= 0 or pos_musica >= len(arq.audios):
        return vazio
    limite = max(120.0, 0.5 * dur)
    if pos_clipe is not None:
        if pos_clipe >= len(arq.audios):
            return vazio
        janela = _ler_janela_varias(saida, [pos_musica, pos_clipe], 0.0, dur, ferr, cancelar, limite_s=limite)
        ref, mus = janela.get(pos_clipe, np.zeros(0, np.int16)), janela.get(pos_musica, np.zeros(0, np.int16))
    else:
        if not clipe:
            return vazio
        fonte = sondar_arquivo(clipe[0])
        if clipe[1] >= len(fonte.audios):
            return vazio

        def video_em(a):                # onde o video comeca na leitura (que conta do primeiro instante do arquivo)
            return (a.imagens[0].inicio - a.inicio) if a.imagens else 0.0
        k = int(round((video_em(arq) - video_em(fonte)) * da.SR_AUDIO))
        mus = _ler_janela_varias(saida, [pos_musica], 0.0, dur, ferr, cancelar,
                                 limite_s=limite).get(pos_musica, np.zeros(0, np.int16))
        ref = _ler_janela_varias(clipe[0], [clipe[1]], 0.0, dur, ferr, cancelar,
                                 limite_s=limite).get(clipe[1], np.zeros(0, np.int16))
        if k > 0:                       # o video do arquivo gerado comeca k amostras depois: a musica volta k
            mus = mus[k:]
        elif k < 0:
            mus = np.concatenate([np.zeros(-k, mus.dtype), mus])
    res = alinhamento.conferir_sincronia(ref, mus, da.SR_AUDIO, cancelar)
    res["referencia"] = vazio["referencia"]
    return res


TIPOS_ESCOLHIVEIS = ("video", "audio", "subtitle")


def faixas_mantidas(film, manter=None):
    """Faixas do filme que vao para o arquivo final, na ordem original. manter=None: todas."""
    return [f for f in film.faixas if f.tipo in TIPOS_ESCOLHIVEIS and (manter is None or f.idx in manter)]


def validar_manter(film, manter):
    reais = film.imagens                       # (uma capa embutida nao conta como video)
    if manter is not None and not any(f.tipo == "video" and (f in reais or not reais)
                                      for f in faixas_mantidas(film, manter)):
        raise RuntimeError(tr("Mantenha pelo menos uma faixa de vídeo do filme."))


def faixas_padrao(film):
    """Indices das faixas do filme que entram quando nada foi escolhido: todas, menos as capas embutidas."""
    return set(f.idx for f in film.faixas if f.tipo in TIPOS_ESCOLHIVEIS and not f.capa())


# ----------------------------------------------------------------- organizacao do arquivo final
# Uma faixa do arquivo final e identificada por uma CHAVE:
#   ("filme", indice_do_fluxo)   faixa do proprio filme
#   ("dub", Dublagem)            dublagem adicionada
#   ("leg", LegendaExterna)      legenda externa adicionada
# O arquivo final sempre tem os videos, depois os audios, depois as legendas; DENTRO de cada tipo vale a
# ordem da lista `ordem`. Faixas do filme fora de `manter` nao entram (dublagens e legendas da lista entram).
IDIOMAS_PT = ("por", "pt", "pob", "pt-br", "ptb")
_SINAIS_PORTUGAL = ("portugal", "pt-pt", "european", "europeu", "europeo", "européen", "europäisch")
_SINAIS_COMENTARIO = ("comment", "coment", "kommentar", "commento", "commentaire")
_SINAIS_DESCRICAO = ("descri", "audiodesc", "audio desc", "hörfilm")


@dataclass
class Organizacao:
    ordem: list = field(default_factory=list)   # chaves em ordem (as que faltarem entram no fim do seu tipo)
    manter: set = None                          # indices das faixas do FILME que entram (None = todas)
    padrao_audio: tuple = None                  # chave do audio que toca sozinho (None = o primeiro)
    padrao_legenda: tuple = None                # chave da legenda que aparece sozinha (None = nenhuma)
    idiomas: dict = field(default_factory=dict)  # 1.6: idioma corrigido de faixas do FILME {indice do fluxo: codigo}
    proporcao: str = ""                          # 1.6.2: proporcao em que o video deve ser mostrado ("" = como esta)


def eh_portugues(idioma):
    return (idioma or "").strip().lower() in IDIOMAS_PT


def eh_ptbr(idioma, titulo=""):
    """Portugues do Brasil: portugues sem sinal de ser de Portugal no titulo ('pob' e 'pt-BR' contam)."""
    t = (titulo or "").lower()
    return eh_portugues(idioma) and not any(x in t for x in _SINAIS_PORTUGAL)


def eh_comentario(f):
    """Faixa de comentarios (diretor, elenco...): marcada assim no arquivo ou com isso no titulo."""
    return bool(f.disposicao.get("comment")) or any(x in (f.titulo or "").lower() for x in _SINAIS_COMENTARIO)


def eh_extra(f):
    """Comentarios ou audiodescricao: faixas que o padrao nao poe no arquivo."""
    return eh_comentario(f) or bool(f.disposicao.get("visual_impaired")) or \
        any(x in (f.titulo or "").lower() for x in _SINAIS_DESCRICAO)


def idioma_original_auto(film):
    """
    Idioma original do filme: o da primeira faixa de audio que nao e portugues nem comentario (num remux, a
    primeira faixa costuma ser a do idioma original). Filme nacional (so audio em portugues): 'por'.
    """
    for f in film.audios:
        if f.idioma and f.idioma not in ("und", "zxx", "mul", "mis") and not eh_portugues(f.idioma) \
                and not eh_extra(f):
            return f.idioma
    return next((f.idioma for f in film.audios if f.idioma), "")


def _faixa_por_idx(film):
    return {f.idx: f for f in film.faixas}


def tipo_da_chave(film, k, _cache=None):
    if k[0] == "dub":
        return "audio"
    if k[0] == "leg":
        return "subtitle"
    f = (_cache or _faixa_por_idx(film)).get(k[1])
    return f.tipo if f else None


def completar_ordem(film, dubs=(), legendas=(), ordem=None):
    """
    A ordem com todas as faixas que existem agora: tira o que saiu da lista (dublagem removida...) e poe no fim
    o que ainda nao estava (faixas do filme na ordem do arquivo, depois dublagens e legendas na ordem da lista).
    """
    fx = _faixa_por_idx(film)
    validas = [("filme", f.idx) for f in film.faixas if f.tipo in TIPOS_ESCOLHIVEIS] + \
              [("dub", d) for d in dubs] + [("leg", x) for x in legendas]
    nova = []
    for k in ordem or []:
        if k in validas and k not in nova and tipo_da_chave(film, k, fx):
            nova.append(k)
    return nova + [k for k in validas if k not in nova]


def itens_saida(film, dubs=(), legendas=(), org=None):
    """{"video": [...], "audio": [...], "subtitle": [...]}: as chaves que entram no arquivo final, em ordem."""
    org = org or Organizacao()
    fx = _faixa_por_idx(film)
    grupos = {t: [] for t in TIPOS_ESCOLHIVEIS}
    for k in completar_ordem(film, dubs, legendas, org.ordem):
        if k[0] == "filme" and org.manter is not None and k[1] not in org.manter:
            continue
        grupos[tipo_da_chave(film, k, fx)].append(k)
    return grupos


def padroes_efetivos(itens, org):
    """(chave do audio padrao, chave da legenda padrao ou None) do que realmente entra no arquivo."""
    a = org.padrao_audio if org.padrao_audio is not None and org.padrao_audio in itens["audio"] else \
        (itens["audio"][0] if itens["audio"] else None)
    s = org.padrao_legenda if org.padrao_legenda is not None and org.padrao_legenda in itens["subtitle"] else None
    return a, s


def disposicao(film, k, padrao, _cache=None):
    """Marcas da faixa no arquivo final (ex.: 'default', 'forced', 'default+forced'; '0' = nenhuma)."""
    marcas = []
    if k[0] == "filme":
        f = (_cache or _faixa_por_idx(film)).get(k[1])
        marcas = [m for m in DISPOSICOES_PRESERVADAS if f is not None and f.disposicao.get(m)]
    elif k[0] == "leg" and k[1].forcada:
        marcas = ["forced"]
    if padrao:
        marcas.insert(0, "default")
    return "+".join(marcas) or "0"


def com_idiomas(film, idiomas):
    """
    O filme como ele vai ficar: cada faixa com o idioma corrigido pela pessoa ({indice do fluxo: codigo}) no lugar do
    que esta gravado no arquivo. Devolve outro Arquivo; o original (e o arquivo no disco) nao mudam.
    """
    if not idiomas:
        return film
    return replace(film, faixas=[replace(f, idioma=normalizar_idioma(idiomas[f.idx])) if f.idx in idiomas else f
                                 for f in film.faixas])


def organizar_padrao(film, dubs=(), legendas=(), idioma_original=None, idiomas=None):
    """
    idiomas: (1.6) o idioma corrigido de faixas do filme ({indice do fluxo: codigo}); as regras abaixo valem pelo
    idioma corrigido (uma legenda sem idioma que a pessoa marcou como portugues entra como PT-BR), e a Organizacao
    devolvida ja leva a correcao.

    VIDEOCLIPE (alguma faixa adicionada e musica): 1) as musicas, na ordem da lista (a primeira toca sozinha),
    2) o som original do clipe (a primeira faixa dele que nao e comentario; a do idioma original, se escolhido),
    3) as outras faixas adicionadas. As legendas seguem a regra abaixo.

    O padrao de BDRemux do EternalDub (pedido do criador do projeto):
      audio:   1) as dublagens em PT-BR (na ordem da lista)  2) as faixas PT-BR que o filme ja tem
               3) a faixa principal do idioma original (a primeira dele que nao e comentario nem audiodescricao)
               4) as outras dublagens adicionadas
      legenda: 1) PT-BR completa  2) PT-BR forcada  3) a traducao dos trechos sem dublagem (1.6.9)  4) as outras
               legendas externas. Uma legenda externa PT-BR (fora a dos trechos)
               substitui as do filme do MESMO tipo (uma completa externa tira as completas do filme, mas a
               forcada do filme continua: ela traduz placas e falas em outro idioma enquanto se ouve a dublagem).
               Entre as do filme, a comum vem antes da para surdos.
    O video entra inteiro. As outras faixas do filme ficam desmarcadas, no fim da lista (da para marcar de novo).
    O primeiro audio e o padrao; nenhuma legenda e padrao (as forcadas continuam forcadas), menos a traducao dos
    trechos sem dublagem (1.6.9), que e forcada e padrao: so tem fala onde a dublagem nao tem o trecho.
    """
    film = com_idiomas(film, idiomas)
    idioma_original = (idioma_original or idioma_original_auto(film) or "").lower()
    ordem, manter = [], set()

    def por(f, k=None):
        k = k or ("filme", f.idx)
        if k not in ordem:
            ordem.append(k)
            if k[0] == "filme":
                manter.add(f.idx)

    for f in film.imagens or film.videos:                      # (as capas embutidas ficam de fora)
        por(f)
    musicas = [d for d in dubs if d.eh_musica()]
    if musicas:                                                # videoclipe
        for d in musicas:                                      # 1) a musica em alta qualidade
            por(None, ("dub", d))
        principais = [f for f in film.audios if not eh_extra(f)]
        original = next((f for f in principais if (f.idioma or "").lower() == idioma_original), None) \
            if idioma_original else None
        original = original or (principais[0] if principais else None)
        if original is not None:                               # 2) o som original do clipe
            por(original)
    else:
        for d in dubs:                                         # 1) dublagens PT-BR
            if eh_ptbr(d.idioma, d.nome):
                por(None, ("dub", d))
        for f in film.audios:                                  # 2) PT-BR do proprio filme
            if eh_ptbr(f.idioma, f.titulo) and not eh_extra(f):
                por(f)
        principais = [f for f in film.audios if not eh_extra(f) and not eh_ptbr(f.idioma, f.titulo)]
        original = next((f for f in principais if (f.idioma or "").lower() == idioma_original), None)
        if original is None and not eh_portugues(idioma_original):  # idioma sem marca no arquivo: a 1a nao-PT
            original = next((f for f in principais if (f.idioma or "") in ("", "und")), None)
        if original is not None:                               # 3) idioma original
            por(original)
    for d in dubs:                                             # 4) outras dublagens adicionadas
        por(None, ("dub", d))
    # 1.6.9: as legendas dos trechos sem dublagem nao substituem nenhuma do filme (so tem as falas desses trechos)
    dos_trechos = [x for x in legendas if getattr(x, "trechos", None)]
    ext_pt = [x for x in legendas if eh_ptbr(x.idioma, x.nome) and not getattr(x, "trechos", None)]
    pt_filme = [f for f in film.legendas if eh_ptbr(f.idioma, f.titulo)]
    for forcada in (False, True):                              # legendas: 1) PT-BR completa  2) PT-BR forcada
        externas = [x for x in ext_pt if bool(x.forcada) == forcada]
        for x in externas:
            por(None, ("leg", x))
        if not externas:                                       # sem externa desse tipo: as do filme
            for f in sorted((f for f in pt_filme if f.forcada() == forcada),
                            key=lambda f: bool(f.disposicao.get("hearing_impaired"))):
                por(f)
    for x in dos_trechos:                                      # 3) a traducao dos trechos sem dublagem (1.6.9)
        if x.trechos.get("papel") == "traducao":
            por(None, ("leg", x))
    for x in legendas:                                         # 4) outras externas
        por(None, ("leg", x))
    resto = [k for k in completar_ordem(film, dubs, legendas) if k not in ordem]   # desmarcadas, no fim
    # 1.6.9: a traducao dos trechos sem dublagem aparece sozinha (padrao): so nesses trechos ela tem fala
    trad = next((("leg", x) for x in legendas if (getattr(x, "trechos", None) or {}).get("papel") == "traducao"),
                None)
    return Organizacao(ordem=ordem + resto, manter=manter, padrao_audio=None, padrao_legenda=trad,
                       idiomas=dict(idiomas or {}))


def musicas_primeiro(film, dubs=(), legendas=(), ordem=None):
    """A ordem com as musicas (videoclipe) no comeco dos audios, na ordem da lista; o resto fica como estava."""
    ordem = completar_ordem(film, dubs, legendas, ordem)
    mus = [("dub", d) for d in dubs if d.eh_musica()]
    resto = [k for k in ordem if k not in mus]
    fx = _faixa_por_idx(film)
    i = next((j for j, k in enumerate(resto) if tipo_da_chave(film, k, fx) == "audio"), len(resto))
    return resto[:i] + mus + resto[i:]


def idioma_da_chave(film, k, org=None, _cache=None):
    """O idioma (normalizado) com que a faixa de chave `k` vai para o arquivo final."""
    if k[0] != "filme":
        return normalizar_idioma(k[1].idioma)
    f = (_cache or _faixa_por_idx(film)).get(k[1])
    corrigido = (org.idiomas or {}).get(k[1]) if org is not None else None
    return normalizar_idioma(corrigido or (f.idioma if f else ""))


def idiomas_planejados(film, dubs=(), legendas=(), org=None):
    """
    [{"tipo", "pos", "idioma", "nome", "chave"}] de cada faixa do arquivo final, na ordem em que ficam (pos = posicao
    entre as faixas do mesmo tipo). E o que conferir_idiomas() espera achar no arquivo gerado.
    """
    org = org or Organizacao()
    fx = _faixa_por_idx(film)
    itens = itens_saida(film, dubs, legendas, org)
    plano = []
    for tipo in TIPOS_ESCOLHIVEIS:
        for i, k in enumerate(itens[tipo]):
            if k[0] == "filme":
                f = fx[k[1]]
                nome = f.titulo or tr("faixa %d") % f.pos
            else:
                nome = k[1].nome or os.path.basename(k[1].arquivo)
            plano.append({"tipo": tipo, "pos": i, "idioma": idioma_da_chave(film, k, org, fx), "nome": nome,
                          "chave": k})
    return plano


def conferir_idiomas(saida, planejados):
    """
    Le o arquivo gerado e compara o idioma gravado em cada faixa com o planejado (idiomas_planejados).
    Devolve a mesma lista, com 'gravado' e 'ok' em cada item (ok = o idioma do arquivo e o planejado).
    """
    arq = sondar_arquivo(saida)
    por_tipo = {"video": arq.videos, "audio": arq.audios, "subtitle": arq.legendas}
    res = []
    for item in planejados:
        faixas = por_tipo.get(item["tipo"], [])
        gravado = normalizar_idioma(faixas[item["pos"]].idioma) if item["pos"] < len(faixas) else None
        res.append(dict(item, gravado=gravado, ok=gravado == item["idioma"]))
    return res


def posicoes_para_conferencia(film, dubs, legendas, org, ref_pos):
    """
    Para a conferencia depois de gerar: (posicoes das dublagens entre os audios do arquivo final, nomes delas,
    posicao da faixa de referencia do filme ou None se ela nao entrou).
    """
    audio = itens_saida(film, dubs, legendas, org)["audio"]
    posicoes = [i for i, k in enumerate(audio) if k[0] == "dub"]
    nomes = [audio[i][1].nome for i in posicoes]
    ref = ("filme", film.audios[ref_pos].idx) if 0 <= ref_pos < len(film.audios) else None
    return posicoes, nomes, (audio.index(ref) if ref in audio else None)


_DEFAULT_MODE = {}


def suporta_default_mode(ferr):
    """O FFmpeg conhece a opcao -default_mode do MKV (4.4 ou mais novo)? Sem ela, o MKV marcaria sozinho a
    primeira legenda como padrao (e ela apareceria sem ninguem pedir)."""
    if ferr.ffmpeg not in _DEFAULT_MODE:
        try:
            p = subprocess.run([ferr.ffmpeg, "-hide_banner", "-h", "muxer=matroska"], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=CRIAR_SEM_JANELA,
                               timeout=20)
            _DEFAULT_MODE[ferr.ffmpeg] = b"default_mode" in p.stdout
        except Exception:
            _DEFAULT_MODE[ferr.ffmpeg] = False
    return _DEFAULT_MODE[ferr.ffmpeg]


# ----------------------------------------------------------------- legendas externas
def para_utf8(caminho, destino):
    """
    Legendas de texto em portugues muitas vezes vem em Windows-1252 (ANSI) ou UTF-16; o FFmpeg espera UTF-8 e
    perderia os acentos (ou linhas inteiras). Devolve (arquivo a usar, codificacao original): o proprio arquivo
    se ja for UTF-8, ou uma copia em UTF-8 gravada em `destino`.
    """
    with open(caminho, "rb") as f:
        dados = f.read()
    if dados.startswith(codecs.BOM_UTF8):
        return caminho, "utf-8"
    if dados.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        texto, origem = dados.decode("utf-16"), "utf-16"
    else:
        try:
            dados.decode("utf-8")
            return caminho, "utf-8"
        except UnicodeDecodeError:
            texto, origem = dados.decode("cp1252", errors="replace"), "windows-1252"
    with open(destino, "w", encoding="utf-8", newline="") as f:
        f.write(texto)
    return destino, origem


def _preparar_legendas(legendas, tmp, msg):
    """Legendas de texto que nao estao em UTF-8 viram uma copia em UTF-8 (o conteudo nao muda)."""
    saida = []
    for k, x in enumerate(legendas, 1):
        src = x.arquivo
        ext = os.path.splitext(src)[1].lower()
        if ext in EXT_LEGENDA_TEXTO:
            src, origem = para_utf8(src, os.path.join(tmp, "legenda%d%s" % (k, ext)))
            if origem != "utf-8":
                msg(tr("Legenda %d: texto em %s convertido para UTF-8 (os acentos ficam certos).") % (k, origem))
        saida.append({"l": x, "src": src, "idx": x.faixa, "atraso": int(x.atraso_ms or 0)})
    return saida


# ----------------------------------------------------------------- 1.6.9: legenda dos trechos sem dublagem
def fontes_de_legenda(film, legendas=()):
    """
    De onde a legenda dos trechos pode vir: as faixas de legenda do filme e as legendas externas (fora as feitas
    pelo proprio EternalDub). [{"tipo", "arquivo", "idx" (indice do fluxo no arquivo), "codec", "idioma", "atraso_ms",
    "rotulo", "forcada", "suportada"}].
    """
    out = []
    for f in film.legendas if film is not None else ():
        out.append({"tipo": "filme", "arquivo": film.caminho, "idx": f.idx, "codec": f.codec, "idioma": f.idioma or "",
                    "atraso_ms": 0, "rotulo": tr("Do filme: %s") % f.rotulo(), "forcada": f.forcada(),
                    "suportada": (f.codec or "").lower() in legendas_mod.CODECS_TEXTO + (legendas_mod.CODEC_PGS,)})
    for x in legendas:
        if getattr(x, "trechos", None):
            continue
        try:
            arq = _sondar_cache(x.arquivo)
            f = arq.legendas[x.faixa]
        except (IndexError, OSError, RuntimeError, ValueError):
            continue
        out.append({"tipo": "arquivo", "arquivo": x.arquivo, "idx": f.idx, "codec": f.codec, "idioma": x.idioma or "",
                    "atraso_ms": int(x.atraso_ms or 0), "rotulo": tr("Externa: %s (%s)") % (
                        x.nome or os.path.basename(x.arquivo), f.codec), "forcada": bool(x.forcada),
                    "suportada": (f.codec or "").lower() in legendas_mod.CODECS_TEXTO + (legendas_mod.CODEC_PGS,)})
    return out


def fonte_automatica(film, fontes, d=None, ref_pos=None):
    """
    A fonte que o editor ja traz escolhida: uma legenda (suportada) no idioma do audio original, que nao seja forcada;
    entre elas, a do filme antes da externa. None se nao houver nenhuma suportada.
    """
    pos = faixa_do_original(film, ref_pos, d) if film is not None else None
    idioma = (film.audios[pos].idioma if pos is not None and film.audios else "") or idioma_original_auto(film) or ""
    boas = [f for f in fontes if f["suportada"]]
    for criterio in (lambda f: f["idioma"] == idioma and not f["forcada"], lambda f: f["idioma"] == idioma,
                     lambda f: not f["forcada"], lambda f: True):
        for f in boas:
            if criterio(f):
                return f
    return None


def ler_falas_da_fonte(fonte, ferr, cancelar=None, msg=None, prog=None):
    """
    (tipo, falas, conjuntos) da legenda de origem, com o atraso dela aplicado aos tempos das falas.
    1.6.10: pelo indice do MKV quando da (so os blocos da legenda); senao o FFmpeg le o arquivo inteiro (uma vez:
    fica no cache), com msg/prog (porcentagem) para quem espera. Ja lida neste programa aberto: vem da memoria.
    """
    caminho = fonte["arquivo"]
    try:
        dur = _sondar_cache(caminho).duracao or 0.0
    except (OSError, RuntimeError, ValueError):
        dur = 0.0

    def comecou(metodo):
        if msg is None:
            return
        if metodo == "indice":
            msg(tr("Lendo a legenda pelo índice do MKV (só os pedaços dela)..."))
        else:
            msg(tr("O FFmpeg está lendo o arquivo inteiro para tirar a legenda (este arquivo não tem um índice "
                   "completo das legendas). Só desta vez: depois ela fica guardada."))

    def progresso(fr):
        if prog is not None:
            prog(int(round(fr * 100)))
    try:
        tipo, falas, conj, _como = legendas_mod.ler_faixa(
            ferr.ffmpeg, caminho, fonte["idx"], fonte["codec"], cancelar, _id_ffmpeg(),
            inicio=lambda: inicio_do_arquivo(caminho, ferr), duracao=dur, progresso=progresso, ao_comecar=comecou)
    except KeyboardInterrupt:
        raise Cancelado()
    a = int(fonte.get("atraso_ms") or 0) / 1000.0
    if a:
        for f in falas:                                   # (copias: o que esta na memoria nao muda)
            f.ini, f.fim = f.ini + a, f.fim + a
    return tipo, falas, conj


def itens_da_legenda_trechos(film, d, ferr, cancelar=None, estado=None, msg=None, prog=None, imagens=False):
    """
    O que o editor mostra e o que vai para os arquivos: (tipo, itens, conjuntos, buracos). estado = d.legenda_trechos
    (ou um estado em edicao). imagens=True ja monta as imagens das falas da lista (no editor, ainda na linha de
    execucao da leitura: ao clicar numa fala ela aparece na hora); as outras falas nunca sao montadas.
    """
    estado = estado if estado is not None else (d.legenda_trechos or {})
    fonte = estado.get("fonte")
    if not fonte:
        raise RuntimeError(tr("Escolha de qual legenda vêm as falas."))
    tipo, falas, conj = ler_falas_da_fonte(fonte, ferr, cancelar, msg, prog)
    b = buracos(d, film, limite_da_faixa(d, film))
    itens = legendas_mod.itens_do_editor(falas, b, estado.get("itens"))
    if imagens and tipo == "pgs":
        for it in itens:
            if cancelar is not None and cancelar.is_set():
                raise Cancelado()
            it["fala"].imagem
    return tipo, itens, conj, b


def nome_da_legenda_trechos(idioma):
    if eh_portugues(idioma):
        return tr("Português (Brasil) - trechos sem dublagem")
    return tr("%s - trechos sem dublagem") % (nome_do_idioma(idioma) if idioma_definido(idioma) else idioma)


def caminho_da_legenda_trechos(film, d, papel, ext, dubs=()):
    """Onde fica o arquivo: ao lado do filme ('<filme> - trechos sem dublagem.<idioma ou original>.<ext>')."""
    estado = d.legenda_trechos or {}
    marca = "original" if papel == "original" else (estado.get("idioma") or "por")
    com = [x for x in dubs if x.legenda_trechos]
    n = "" if len(com) <= 1 or d not in com or com.index(d) == 0 else " %d" % (com.index(d) + 1)
    base = Path(film.caminho)
    nome = "%s - trechos sem dublagem%s.%s%s" % (base.stem, n, marca, ext)
    pasta = base.parent
    if not os.access(str(pasta), os.W_OK):
        pasta = CACHE_DIR.parent / "legendas_dos_trechos"
        pasta.mkdir(parents=True, exist_ok=True)
    return str(pasta / nome)


def escrever_legenda_trechos(film, d, ferr, dubs=(), cancelar=None, itens=None, tipo=None, conj=None):
    """
    Escreve os arquivos das faixas pedidas em d.legenda_trechos ("traducao" e/ou "original") e devolve
    [{"papel", "arquivo", "codec", "idioma", "nome", "falas", "faltam"}]. Com `itens` (do editor) nao le a origem
    de novo.
    """
    estado = d.legenda_trechos or {}
    if itens is None:
        tipo, itens, conj, _ = itens_da_legenda_trechos(film, d, ferr, cancelar)
    fonte = estado.get("fonte") or {}
    out = []
    if estado.get("traducao", True):
        texto, n, faltam = legendas_mod.srt_da_traducao(itens)
        cam = caminho_da_legenda_trechos(film, d, "traducao", ".srt", dubs)
        with open(cam, "w", encoding="utf-8", newline="") as f:
            f.write(texto)
        idioma = estado.get("idioma") or "por"
        out.append({"papel": "traducao", "arquivo": cam, "codec": "subrip", "idioma": idioma, "atraso_ms": 0,
                    "nome": estado.get("nome") or nome_da_legenda_trechos(idioma), "falas": n, "faltam": faltam})
    if estado.get("original", False):
        dados, ext, n = legendas_mod.original_dos_trechos(itens, tipo, conj,
                                                          int(fonte.get("atraso_ms") or 0) / 1000.0)
        cam = caminho_da_legenda_trechos(film, d, "original", ext, dubs)
        with open(cam, "wb") as f:
            f.write(dados)
        idioma = fonte.get("idioma") or ""
        out.append({"papel": "original", "arquivo": cam, "codec": legendas_mod.CODEC_PGS if ext == ".sup" else
                    "subrip", "idioma": idioma if idioma_definido(idioma) else "und",
                    "atraso_ms": int(fonte.get("atraso_ms") or 0) if ext == ".sup" else 0,
                    "nome": (nome_do_idioma(idioma) if idioma_definido(idioma) else tr("Original")) + " - " +
                    tr("trechos sem dublagem"), "falas": n, "faltam": 0})
    return out


def legendas_dos_trechos_em_dia(film, dubs, legendas, ferr, msg=None, cancelar=None):
    """
    Antes de gerar: escreve de novo os arquivos das legendas dos trechos (as LegendaExterna com `trechos`) pelos
    trechos sem dublagem da sincronia de AGORA (se a sincronia mudou depois da traducao, as falas que entram mudam
    junto; as traducoes continuam presas a cada fala). Uma legenda cuja dublagem nao esta na lista fica como esta.
    """
    msg = msg or (lambda m: None)
    por_dub = {}
    for x in legendas:
        t = getattr(x, "trechos", None)
        if t:
            por_dub.setdefault(tuple(t.get("dub") or ()), []).append(x)
    for chave, xs in por_dub.items():
        d = None
        if len(chave) == 2:
            d = next((y for y in dubs if os.path.normcase(os.path.abspath(y.arquivo)) ==
                      os.path.normcase(os.path.abspath(chave[0])) and y.faixa == chave[1]), None)
        if d is None or not d.legenda_trechos:
            for x in xs:
                if not os.path.isfile(x.arquivo):
                    raise RuntimeError(tr("A legenda dos trechos sem dublagem não tem mais a dublagem dela; remova "
                                          "a faixa \"%s\" ou abra o editor de novo.") % (x.nome or x.arquivo))
            continue
        feitos = escrever_legenda_trechos(film, d, ferr, dubs, cancelar)
        for r in feitos:
            alvo = next((x for x in xs if x.trechos.get("papel") == r["papel"]), None)
            if alvo is None:
                continue
            alvo.arquivo, alvo.faixa, alvo.codec = r["arquivo"], 0, r["codec"]
            if r["papel"] == "original":
                alvo.atraso_ms = r["atraso_ms"]
            texto = tr("Legenda dos trechos sem dublagem (%s): %d fala(s)") % (
                tr("tradução") if r["papel"] == "traducao" else tr("original"), r["falas"])
            if r["faltam"]:
                texto += tr("; %d em imagem ainda sem tradução ficaram de fora") % r["faltam"]
            msg(texto + ".")


def inicio_do_arquivo(caminho, ferr):
    """Tempo inicial do arquivo (s), como o FFmpeg o ve ao junta-lo (0 se nao der para ler)."""
    try:
        p = subprocess.run([ferr.ffprobe, "-v", "error", "-show_entries", "format=start_time", "-of", "json", caminho],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           creationflags=CRIAR_SEM_JANELA, timeout=60)
        return max(0.0, _flt(json.loads(p.stdout.decode("utf-8", "replace")).get("format", {}).get("start_time")))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


# ----------------------------------------------------------------- comando final
def preparar_anexos(arq, tmp, ferr, msg=None):
    """
    Copia os anexos do MKV `arq` (fontes das legendas ASS, a capa...) para a pasta `tmp`, para irem ao arquivo
    final com -attach (args_anexos). Devolve [(arquivo_copiado, Faixa)].

    Por que nao `-map 0:t`: a partir do FFmpeg 7, um anexo mapeado de uma entrada vira uma faixa de saida que
    nunca recebe pacotes, e o agendador do FFmpeg passa a ler SO essa entrada (o filme) ate o fim, com as outras
    paradas. O muxer espera no maximo 10 s por elas (max_interleave_delta) e depois grava o filme sozinho: a
    dublagem, a musica e as legendas que vem de outras entradas acabam gravadas DEPOIS do filme inteiro, no fim
    do arquivo. O Kodi nem enxerga essas faixas, o VLC pula para o fim ao trocar de faixa e alguns players tocam
    silencio. Com -attach o anexo nao vem de entrada nenhuma e o problema nao existe (FFmpeg 6.x tambem aceita).
    """
    anexos = anexos_do_arquivo(arq)
    if not anexos:
        return []
    cmd = [ferr.ffmpeg, "-v", "error", "-nostdin", "-y"]
    alvos = [os.path.join(tmp, "anexo%d.bin" % k) for k in range(len(anexos))]
    for alvo, f in zip(alvos, anexos):
        cmd += ["-dump_attachment:%d" % f.idx, alvo]
    cmd += ["-i", arq.caminho]          # o FFmpeg grava os anexos ao abrir o arquivo e termina com "sem saida": normal
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                       creationflags=CRIAR_SEM_JANELA, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        pass
    prontos = []
    for k, (alvo, f) in enumerate(zip(alvos, anexos), 1):
        if os.path.isfile(alvo) and os.path.getsize(alvo) > 0:
            prontos.append((alvo, f))
        elif msg:
            msg(tr("Anexo %s: não consegui copiar; ele fica de fora do arquivo final.") % (f.nome_arquivo or k))
    return prontos


def args_anexos(anexos):
    """Opcoes do FFmpeg (de saida) que poem os anexos de preparar_anexos no MKV, com nome e tipo originais."""
    args = []
    for k, (arquivo, f) in enumerate(anexos):
        args += ["-attach", arquivo,
                 "-metadata:s:t:%d" % k, "filename=%s" % (f.nome_arquivo or "anexo%d" % (k + 1)),
                 "-metadata:s:t:%d" % k, "mimetype=%s" % (f.mime or "application/octet-stream")]
        if f.titulo:
            args += ["-metadata:s:t:%d" % k, "title=%s" % f.titulo]
    return args


def comando_ffmpeg(film, fontes, saida, teste, ferr, tmp, msg, cancelar=None, org=None, legendas=(), manter=None):
    """
    Prepara os cortes (atraso negativo) e devolve o comando final do FFmpeg (copia sem recodificar), com as
    faixas na ordem da Organizacao: videos, depois audios, depois legendas.
      fontes:   dublagens prontas (de _preparar_dublagens);  legendas: legendas prontas (de _preparar_legendas).
    Dublagens do MESMO arquivo com o MESMO atraso entram por UMA entrada so (o arquivo e lido uma vez).

    LEGENDAS DO FILME: entram por uma entrada PROPRIA (o mesmo arquivo do filme, so com as legendas). Motivo: o
    FFmpeg escolhe qual arquivo ler pela faixa mais "atrasada"; uma legenda que fica um tempo sem fala
    parece atrasada, entao ele so le o arquivo do filme e para de ler a dublagem ate aparecer a proxima
    legenda. O audio desse intervalo acaba gravado muito depois no arquivo (ate minutos) e os players
    tocam SILENCIO ali (cada um aguenta um pouco diferente). Com a entrada propria, ele avanca so a
    leitura das legendas ate a proxima fala, e filme e dublagem seguem lado a lado. A segunda leitura
    acontece quase junto da primeira, entao o sistema normalmente a serve da memoria (cache do disco).
    As legendas externas ja sao entradas proprias.

    PADRAO: todas as faixas de audio e de legenda recebem as marcas explicitas (uma de audio e no maximo uma de
    legenda como padrao; forcada, comentario etc. do filme continuam), e o MKV nao inventa uma legenda padrao.

    ANEXOS do filme (fontes, capa): entram com -attach, nunca com -map 0:t (veja preparar_anexos: no FFmpeg 7 ou
    mais novo, isso gravava as faixas das outras entradas no fim do arquivo).
    """
    if org is None:
        org = Organizacao(manter=manter)
    fx = _faixa_por_idx(film)
    dubs = [f["d"] for f in fontes]
    legs = [x["l"] for x in legendas]
    itens = itens_saida(film, dubs, legs, org)
    cmd = [ferr.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "warning", "-progress", "pipe:1", "-y",
           "-i", film.caminho]
    n_entradas = 1
    entradas, mapa_dub = {}, {}
    for k, f in enumerate(fontes, 1):
        d, src, idx, atraso = f["d"], f["src"], f["idx"], f.get("atraso", f["d"].atraso_ms)
        offset = "%dms" % atraso if atraso > 0 else None
        if atraso < 0:
            msg(tr("Dublagem %d: cortando o começo da dublagem (cópia exata, sem recodificar)...") % k)
            corte = os.path.join(tmp, "dub%d_corte.mka" % k)
            _rodar([ferr.ffmpeg, "-y", "-v", "error", "-nostdin", "-i", src, "-map", "0:a:%d" % idx, "-c", "copy",
                    "-ss", "%dms" % (-atraso), corte], cancelar=cancelar)
            # A copia so corta entre quadros de audio: o primeiro quadro que fica comeca um pouco DEPOIS do ponto
            # pedido (ate 1 quadro: ~21 ms em AAC, 32 ms em AC3, ~90 ms em FLAC), e o arquivo cortado guarda esse resto
            # como o seu tempo inicial. Ao juntar, o FFmpeg leva cada entrada para o zero e jogaria o resto fora (a
            # dublagem ficaria adiantada). O -itsoffset devolve o resto: fica exato (ate 0,5 ms, o arredondamento do MKV).
            resto = inicio_do_arquivo(corte, ferr)
            src, idx, atraso = corte, 0, 0
            offset = "%.6f" % resto if resto > 0 else None
        chave = (os.path.abspath(src), offset)
        if chave not in entradas:
            entradas[chave] = n_entradas
            n_entradas += 1
            if offset:
                cmd += ["-itsoffset", offset]
            cmd += ["-i", src]
        mapa_dub[id(d)] = "%d:a:%d" % (entradas[chave], idx)
    entrada_leg = None
    if any(k[0] == "filme" for k in itens["subtitle"]):        # legendas do filme por uma entrada propria
        entrada_leg = n_entradas
        n_entradas += 1
        cmd += ["-vn", "-an", "-dn", "-i", film.caminho]
    mapa_leg = {}
    for x in legendas:
        # 1.6.9: o FFmpeg leva cada entrada para comecar no zero (tira o tempo inicial dela). Uma legenda de texto
        # (SRT, ASS) nao tem tempo inicial e nao muda; mas um .sup (PGS) ou um MKS/MKV so de legenda comeca na 1a
        # fala: sem compensar, a 1a fala ia para o 0:00 e todas as outras junto. O -itsoffset devolve esse tempo.
        desloc = inicio_do_arquivo(x["src"], ferr) + x["atraso"] / 1000.0
        if desloc > 0:
            cmd += ["-itsoffset", "%.6f" % desloc]
        elif desloc < 0:                                        # mais cedo: pula o comeco da legenda (sem tempos
            cmd += ["-ss", "%.3f" % -desloc]                    # negativos, que deslocariam o arquivo)
        cmd += ["-i", x["src"]]
        mapa_leg[id(x["l"])] = "%d:s:%d" % (n_entradas, x["idx"])
        n_entradas += 1

    def mapa(k):
        if k[0] == "dub":
            return mapa_dub[id(k[1])]
        if k[0] == "leg":
            return mapa_leg[id(k[1])]
        return "%d:%d" % (entrada_leg if fx[k[1]].tipo == "subtitle" else 0, k[1])

    for tipo in TIPOS_ESCOLHIVEIS:
        for k in itens[tipo]:
            cmd += ["-map", mapa(k)]
    cmd += ["-c", "copy"] + args_anexos(preparar_anexos(film, tmp, ferr, msg))   # anexos do filme (fontes etc.)
    for i, k in enumerate(itens["subtitle"]):
        codec = k[1].codec if k[0] == "leg" else fx[k[1]].codec
        if codec in LEGENDAS_PARA_SRT:                        # o MKV nao aceita: vira SRT (e texto, nada se perde)
            cmd += ["-c:s:%d" % i, "srt"]
    pa, pl = padroes_efetivos(itens, org)
    # IDIOMA: o das faixas adicionadas e sempre escrito (normalizado); o das faixas do filme, quando foi corrigido
    # (Organizacao.idiomas). Uma faixa do filme sem correcao leva o idioma que ja tem (copiado junto com ela).
    for tipo, letra in (("video", "v"), ("audio", "a"), ("subtitle", "s")):
        for i, k in enumerate(itens[tipo]):
            if k[0] == "filme" and k[1] in (org.idiomas or {}):
                cmd += ["-metadata:s:%s:%d" % (letra, i), "language=%s" % normalizar_idioma(org.idiomas[k[1]])]
    for i, k in enumerate(itens["audio"]):
        if k[0] == "dub":
            cmd += ["-metadata:s:a:%d" % i, "language=%s" % normalizar_idioma(k[1].idioma),
                    "-metadata:s:a:%d" % i, "title=%s" % k[1].nome]
        cmd += ["-disposition:a:%d" % i, disposicao(film, k, k == pa, fx)]
    for i, k in enumerate(itens["subtitle"]):
        if k[0] == "leg":
            cmd += ["-metadata:s:s:%d" % i, "language=%s" % normalizar_idioma(k[1].idioma)]
            if k[1].nome:
                cmd += ["-metadata:s:s:%d" % i, "title=%s" % k[1].nome]
        cmd += ["-disposition:s:%d" % i, disposicao(film, k, pl is not None and k == pl, fx)]
    if itens["subtitle"] and suporta_default_mode(ferr):
        cmd += ["-default_mode", "infer_no_subs"]
    proporcao = proporcao_ffmpeg(getattr(org, "proporcao", ""))
    if proporcao:                       # 1.6.2: so a marcacao do MKV (a imagem e copiada como esta, sem perda)
        for i, k in enumerate(itens["video"]):
            if k[0] == "filme" and not fx[k[1]].capa():
                cmd += ["-aspect:v:%d" % i, proporcao]
    if teste:
        cmd += ["-t", "300"]
    cmd.append(saida)
    return cmd


def montar(film, dubs, saida, teste, ferr, msg, prog, cancelar=None, org=None, legendas=(), manter=None,
           ref_pos=None):
    """
    Gera o MKV final com o FFmpeg (copia dos fluxos, sem recodificar), organizado por `org` (Organizacao;
    None = faixas do filme na ordem original e dublagens depois dos audios do filme). `manter` so vale sem `org`.
    ref_pos: 1.6.8: a faixa de referencia (a da sincronia): o automatico do audio original nos buracos (None = a do
    idioma original). Devolve o caminho do arquivo gerado.
    """
    cancelar = cancelar or threading.Event()
    if org is None:          # sem organizacao: como nas versoes antigas (a dublagem marcada como padrao toca sozinha)
        org = Organizacao(manter=manter, padrao_audio=next((("dub", d) for d in dubs if d.padrao), None))
    legendas = list(legendas)
    legendas_dos_trechos_em_dia(film, dubs, legendas, ferr, msg, cancelar)        # 1.6.9
    validar(film, dubs, legendas)
    validar_manter(film, org.manter)
    tmp = tempfile.mkdtemp(prefix="eternaldub_")
    try:
        fontes = _preparar_dublagens(dubs, film, tmp, ferr, msg, prog, cancelar, teste, ref_pos)
        legs = _preparar_legendas(legendas, tmp, msg)
        total = 300.0 if teste else max(film.duracao, 1.0)
        msg(tr("Montando o arquivo (só copia os fluxos, sem recodificar)..."))
        cmd = comando_ffmpeg(film, fontes, saida, teste, ferr, tmp, msg, cancelar, org, legs)

        def ler(l):
            if l.startswith("out_time="):
                prog(min(99, int(100 * _segundos(l[9:]) / total)))
        _rodar(cmd, ler, cancelar=cancelar)
        if not os.path.isfile(saida):
            raise RuntimeError(tr("O arquivo final não foi criado."))
        prog(100)
        return saida
    except Cancelado:
        if os.path.isfile(saida):
            try:
                os.remove(saida)
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------- verificacao (lossless)
def ler_streamhash(texto):
    """
    Hashes (um por fluxo, na ordem) do que o formato `streamhash` do FFmpeg escreve. Ate o 8.1 sao linhas
    "0,v,MD5=<hash>"; nas versoes mais novas vem um cabecalho com "#" e linhas "0,   <tamanho>, <hash>".
    """
    hashes = []
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "," not in linha:
            continue
        ultimo = linha.rsplit(",", 1)[1].strip()
        ultimo = ultimo.split("=", 1)[1].strip() if "=" in ultimo else ultimo
        if re.fullmatch(r"[0-9a-fA-F]{16,}", ultimo):
            hashes.append(ultimo.lower())
    return hashes


def _hashes(caminho, mapas, ferr, duracao=0.0, prog=None, cancelar=None):
    """MD5 de cada fluxo copiado (sem decodificar). Mostra progresso e pode ser cancelado."""
    fd, saida = tempfile.mkstemp(prefix="eternaldub_hash_", suffix=".txt")
    os.close(fd)
    cmd = [ferr.ffmpeg, "-v", "error", "-nostdin", "-nostats", "-y", "-progress", "pipe:1", "-i", caminho]
    for m in mapas:
        cmd += ["-map", m]
    cmd += ["-c", "copy", "-f", "streamhash", "-hash", "md5", saida]

    def ler(l):
        if prog and duracao and l.startswith("out_time="):
            prog(min(1.0, _segundos(l[9:]) / duracao))
    try:
        _rodar(cmd, ler, cancelar=cancelar)
        with open(saida, "r", encoding="ascii", errors="replace") as f:
            return ler_streamhash(f.read())
    finally:
        try:
            os.remove(saida)
        except OSError:
            pass


def nome_do_fluxo(f):
    """'áudio 2 (ac3 | 6ch | por | Dublagem)': uma faixa para mostrar a pessoa."""
    tipo = {"video": tr("vídeo"), "audio": tr("áudio"), "subtitle": tr("legenda")}.get(f.tipo, f.tipo)
    return "%s %d (%s)" % (tipo, f.pos + 1, f.rotulo())


def verificar_integridade(film, arquivo_final, ferr, msg, prog, cancelar=None, manter=None):
    """
    Confere se cada fluxo ORIGINAL do filme que foi mantido (video, audio, legenda) esta no arquivo final
    exatamente igual (mesmo hash), em qualquer posicao: a ordem das faixas pode ter mudado. Le os dois
    arquivos inteiros.
    """
    mantidas = faixas_mantidas(film, manter)
    nomes = [nome_do_fluxo(f) for f in mantidas]
    msg(tr("Calculando o hash do filme original (lê o arquivo inteiro)..."))
    h1 = _hashes(film.caminho, ["0:%d" % f.idx for f in mantidas], ferr, film.duracao,
                 lambda f: prog(int(f * 50)), cancelar)
    final = sondar_arquivo(arquivo_final)
    fluxos = [f for f in final.faixas if f.tipo in TIPOS_ESCOLHIVEIS]
    msg(tr("Calculando o hash do arquivo final..."))
    h2 = _hashes(arquivo_final, ["0:%d" % f.idx for f in fluxos], ferr, film.duracao,
                 lambda f: prog(50 + int(f * 50)), cancelar)
    prog(100)
    no_final = {(f.tipo, h) for f, h in zip(fluxos, h2)}
    return [(nome, i < len(h1) and (f.tipo, h1[i]) in no_final) for i, (nome, f) in enumerate(zip(nomes, mantidas))]


def _ler_janela_varias(caminho, posicoes, inicio, duracao, ferr, cancelar=None, limite_s=60.0):
    """
    Le o mesmo trecho de varias faixas de audio numa passada so (mono 8 kHz int16).

    Cuidado que motivou esta funcao: se uma das faixas pedidas NAO tem audio no trecho (dublagem que
    acaba antes ou tem um buraco), o FFmpeg ignora o limite (-t) e segue lendo ate o FIM do arquivo
    -- num UHD num HD lento, sao dezenas de minutos. Por isso ela vigia o tamanho dos arquivos de
    saida e encerra o FFmpeg assim que as faixas com audio ja tem o trecho inteiro (as que nao
    crescem por 3 s sao dadas como vazias), e nunca passa de `limite_s`.
    Devolve {faixa: amostras} (vazio = sem audio no trecho).
    """
    pasta = tempfile.mkdtemp(prefix="eternaldub_conf_")
    alvo = int(duracao * da.SR_AUDIO * 2 * 0.98)          # bytes esperados por faixa
    try:
        cmd = [ferr.ffmpeg, "-v", "error", "-nostdin", "-nostats", "-y"]
        if inicio > 0:
            cmd += ["-ss", "%.3f" % inicio]
        cmd += ["-t", "%.3f" % duracao, "-i", caminho]
        arqs = {}
        for p in posicoes:
            arqs[p] = os.path.join(pasta, "a%d.raw" % p)
            cmd += ["-map", "0:a:%d" % p, "-af", "aresample=async=1:first_pts=0", "-ac", "1",
                    "-ar", str(da.SR_AUDIO), "-c:a", "pcm_s16le", "-t", "%.3f" % duracao,
                    "-flush_packets", "1", "-f", "s16le", arqs[p]]     # grava cada pedaco na hora (a vigia ve o tamanho real)
        estado = {"tam": {}, "mudou": time.monotonic()}

        def basta():
            tam = {p: (os.path.getsize(a) if os.path.exists(a) else 0) for p, a in arqs.items()}
            if tam != estado["tam"]:
                estado["tam"], estado["mudou"] = tam, time.monotonic()
            cheias = [p for p, t in tam.items() if t >= alvo]
            if len(cheias) == len(tam):
                return True                                    # todas com o trecho completo
            return bool(cheias) and time.monotonic() - estado["mudou"] > 3.0   # o resto nao cresce mais
        try:
            da._executar(cmd, None, cancelar, limite_s=limite_s, basta=basta)
        except da.TempoEsgotado:
            pass                                               # usa o que ja foi lido
        saida = {}
        for p, a in arqs.items():
            x = np.fromfile(a, dtype="<i2") if os.path.exists(a) else np.zeros(0, np.int16)
            saida[p] = x[:int(duracao * da.SR_AUDIO)]
        return saida
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


def _entrelacamento(saida, inicio, duracao, ferr, esperadas=(), limite_s=60.0):
    """
    Na ORDEM FISICA do arquivo, quanto o audio de cada faixa fica atras do video, num trecho.
    Os players leem o arquivo em ordem: se o audio de um momento estiver gravado muito depois do video
    desse momento, eles tocam silencio ali. Devolve {indice_do_fluxo: atraso_maximo_s}; uma faixa de
    `esperadas` que nao aparece no trecho enquanto o video anda conta como atrasada pelo trecho todo.
    {} se nao deu para ler.
    """
    try:
        p = subprocess.run([ferr.ffprobe, "-v", "error", "-read_intervals", "%.3f%%+%.3f" % (max(0.0, inicio), duracao),
                            "-show_entries", "packet=stream_index,codec_type,pts_time,dts_time,pos", "-of", "csv=p=0",
                            saida], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           timeout=limite_s, creationflags=CRIAR_SEM_JANELA)
    except (subprocess.TimeoutExpired, OSError):
        return {}
    pacotes = []
    for linha in p.stdout.decode("ascii", "replace").splitlines():
        c = linha.split(",")
        if len(c) < 5:
            continue
        try:
            t = float(c[3]) if c[3] not in ("", "N/A") else float(c[2])
            pacotes.append((int(c[4]), c[0], int(c[1]), t))
        except ValueError:
            continue
    pacotes.sort()
    video, video_ini, audio, pior = None, None, {}, {}
    for _, tipo, idx, t in pacotes:
        if tipo == "video":
            video = t if video is None else max(video, t)
            video_ini = t if video_ini is None else min(video_ini, t)
        elif tipo == "audio":
            audio[idx] = t if idx not in audio else max(audio[idx], t)
        else:
            continue
        if video is not None:
            for i, ta in audio.items():
                pior[i] = max(pior.get(i, 0.0), video - ta)
    if video is not None:
        for i in esperadas:                   # a faixa nem apareceu: o audio dela esta gravado longe dali
            if i not in audio:
                pior[i] = max(0.0, video - max(video_ini, inicio))
    return pior


def conferir_dublagens(saida, posicoes, ref_saida, nomes, ferr, teste=False, cancelar=None, msg=None, prog=None):
    """
    Confere, DENTRO do arquivo gerado, se cada dublagem nova tem som e esta alinhada com o audio
    original (faixa `ref_saida` do arquivo gerado; None = so confere o som).
      posicoes: posicoes das dublagens entre os audios do arquivo gerado (veja posicoes_para_conferencia);
                um numero n (forma antiga) = todas as faixas de audio a partir da n.
    Le 2 ou 3 trechos curtos (cada leitura tem tempo maximo; nunca trava). Devolve, por dublagem:
      com_som: True / False / None (None = nao deu para conferir)
      sobra_ms: diferenca de sincronia medida (None = nao medida)
      sem_audio_em: tempos (s) dos trechos em que a faixa nao tinha audio nenhum
      entrelacamento_s: quanto o audio ficou gravado atras do video no arquivo (None = nao medido).
        Acima de ~2 s, alguns players tocam silencio ali.
    """
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    arq = sondar_arquivo(saida)
    dur = arq.duracao or (300.0 if teste else 0.0)
    if arq.videos and arq.videos[0].duracao > 0:    # a dublagem pode passar do fim do filme
        dur = min(dur, arq.videos[0].duracao) if dur else arq.videos[0].duracao
    pontos = [45.0, 170.0] if teste else [dur * 0.15, dur * 0.5, dur * 0.85]
    pontos = [p for p in pontos if p + 30 < dur] or [max(0.0, dur / 3)]
    novas = list(range(posicoes, len(arq.audios))) if isinstance(posicoes, int) else \
        [p for p in posicoes if p < len(arq.audios)]
    idx_fluxo = {f.pos: f.idx for f in arq.audios}
    res = {p: {"nome": nomes[i] if i < len(nomes) else tr("faixa %d") % p, "rms": 0.0, "atrasos": [], "lidos": 0,
               "sem_audio_em": [], "entrelacamento_s": None} for i, p in enumerate(novas)}
    for k, t in enumerate(pontos):
        msg(tr("Conferindo as dublagens no arquivo gerado (%d de %d, em %s)...") % (k + 1, len(pontos), da.mmss(t)))
        alvo = novas + ([ref_saida] if ref_saida is not None else [])
        t0 = time.monotonic()
        try:
            janela = _ler_janela_varias(saida, alvo, max(0.0, t - 3), 26.0, ferr, cancelar)
        except Cancelado:
            raise
        except Exception as e:
            msg(tr("   não consegui ler este trecho (%s); pulando") % str(e).strip().splitlines()[-1][:120])
            prog(int(100 * (k + 1) / len(pontos)))
            continue
        if time.monotonic() - t0 > 20:
            msg(tr("   (este trecho demorou %.0f s para ler: disco lento)") % (time.monotonic() - t0))
        ref = janela.get(ref_saida) if ref_saida is not None else None
        entre = _entrelacamento(saida, max(0.0, t - 3), 26.0, ferr,
                                [idx_fluxo[p] for p in novas]) if arq.videos else {}
        for p in novas:
            x = janela.get(p, np.zeros(0, np.int16))
            if len(x) < da.SR_AUDIO:
                res[p]["sem_audio_em"].append(t)
                continue
            if idx_fluxo.get(p) in entre:
                res[p]["entrelacamento_s"] = max(res[p]["entrelacamento_s"] or 0.0, entre[idx_fluxo[p]])
            res[p]["lidos"] += len(x)
            res[p]["rms"] = max(res[p]["rms"], float(np.sqrt(np.mean((x.astype(np.float64) / 32768.0) ** 2))))
            if ref is not None and len(ref) >= 23 * da.SR_AUDIO and len(x) >= 20 * da.SR_AUDIO:
                fw = da._feat_pcm(ref[3 * da.SR_AUDIO:23 * da.SR_AUDIO])
                off, z = da._casar(fw, t, da._feat_pcm(x), max(0.0, t - 3), 1.0)
                if off is not None and z >= da.Z_MIN_JANELA:
                    res[p]["atrasos"].append(off)
        prog(int(100 * (k + 1) / len(pontos)))
    saida_lista = []
    for p in novas:
        r = res[p]
        r["faixa"] = p
        r["com_som"] = None if r["lidos"] == 0 else (r["rms"] >= 0.001)
        r["sobra_ms"] = int(round(1000 * float(np.median(r["atrasos"])))) if r["atrasos"] else None
        saida_lista.append(r)
    return saida_lista


# ----------------------------------------------------------------- ordem das faixas dentro do arquivo
LIMITE_ENTRELACAMENTO_S = 2.0     # faixa gravada mais longe do que isto: players ficam mudos ou se perdem ao trocar


def entrelacamento(caminho, ferr, cancelar=None, prog=None, duracao=0.0):
    """
    Le a lista de pacotes do arquivo INTEIRO (sem decodificar: rapido, mas le o arquivo todo) e diz, para cada
    fluxo, quanto ele ficou gravado ATRAS do resto: {indice_do_fluxo: atraso_maximo_s}.
    Num arquivo bem montado, os pacotes de todas as faixas vem em ordem de tempo, lado a lado (atraso < 1 s). No
    defeito dos anexos (veja preparar_anexos), a faixa nova inteira fica depois do filme: atraso = duracao.
    prog(fracao 0..1).
    """
    cancelar = cancelar or threading.Event()
    cmd = [ferr.ffprobe, "-v", "error", "-show_entries", "packet=stream_index,pts_time,dts_time", "-of", "csv=p=0",
           caminho]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=CRIAR_SEM_JANELA)
    frente, atras, ult_prog = None, {}, 0.0
    try:
        for n, linha in enumerate(p.stdout):
            c = linha.decode("ascii", "replace").strip().split(",")
            if len(c) < 3:
                continue
            try:
                idx = int(c[0])
                t = float(c[2]) if c[2] not in ("", "N/A") else float(c[1])
            except ValueError:
                continue
            frente = t if frente is None else max(frente, t)
            atras[idx] = max(atras.get(idx, 0.0), frente - t)
            if n % 2000 == 0:
                if cancelar.is_set():
                    raise Cancelado()
                if prog and duracao > 0 and frente / duracao - ult_prog >= 0.01:
                    ult_prog = frente / duracao
                    prog(min(0.999, ult_prog))
        p.wait()
    finally:
        if p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
            p.wait()
        p.stdout.close()
    if cancelar.is_set():
        raise Cancelado()
    return atras


def reintercalar(caminho, saida, ferr, msg=None, prog=None, cancelar=None, antes=None):
    """
    Conserta um MKV com faixas gravadas longe do lugar (o defeito dos anexos no FFmpeg 7 ou mais novo, nas versoes
    1.4 e anteriores): copia tudo de novo para `saida`, SEM recodificar, com as faixas lado a lado.

    Como: o arquivo e lido algumas vezes ao mesmo tempo, cada leitura entregando um grupo de fluxos que esta em
    ordem dentro do arquivo (os que estao no lugar; os que ficaram para tras; e as legendas separadas, que tem
    buracos longos e fariam a leitura delas correr na frente das outras). O FFmpeg junta as leituras pelo tempo.
    Todas as leituras sao do MESMO arquivo, entao o tempo de cada fluxo nao muda nada (sincronia intacta).
    Anexos vao com -attach; marcas (padrao, forcada...), nomes, idiomas e capitulos continuam. No fim confere a
    ordem e o hash de cada fluxo (tem de ser identico ao original).
      antes: o resultado de entrelacamento(caminho), se ja foi medido.
    Devolve {"antes": {...}, "depois": {...}, "fora": [indices], "consertou": bool}.
    """
    msg = msg or (lambda m: None)
    prog = prog or (lambda v: None)
    cancelar = cancelar or threading.Event()
    arq = sondar_arquivo(caminho)
    dur = arq.duracao or 0.0
    fluxos = [f for f in arq.faixas if f.tipo != "attachment"]
    if antes is None:
        msg(tr("Conferindo a ordem das faixas dentro do arquivo (lê a lista de pacotes do arquivo inteiro)..."))
        antes = entrelacamento(caminho, ferr, cancelar, lambda fr: prog(int(fr * 25)), dur)
    fora = [f.idx for f in fluxos if antes.get(f.idx, 0.0) > LIMITE_ENTRELACAMENTO_S]
    if not fora:
        prog(100)
        return {"antes": antes, "depois": antes, "fora": [], "consertou": False}
    tmp = tempfile.mkdtemp(prefix="eternaldub_ordem_")
    try:
        anexos = preparar_anexos(arq, tmp, ferr, msg)
        for tentativa in (1, 2):
            if tentativa == 1:         # grupos: (legenda?, fora do lugar?) -> no maximo 4 leituras do arquivo
                chave = {f.idx: (f.tipo == "subtitle", f.idx in fora) for f in fluxos}
            else:                      # plano B: cada fluxo fora do lugar com a sua propria leitura
                chave = {f.idx: (f.tipo == "subtitle", f.idx if f.idx in fora else -1) for f in fluxos}
            grupos = []
            for f in fluxos:
                if chave[f.idx] not in grupos:
                    grupos.append(chave[f.idx])
            cmd = [ferr.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "warning", "-progress", "pipe:1", "-y"]
            for _ in grupos:
                cmd += ["-i", caminho]
            for f in fluxos:
                cmd += ["-map", "%d:%d" % (grupos.index(chave[f.idx]), f.idx)]
            cmd += ["-map_metadata", "0", "-map_chapters", "0", "-c", "copy"] + args_anexos(anexos)
            if suporta_default_mode(ferr):
                cmd += ["-default_mode", "passthrough"]          # as marcas de padrao ficam como estavam
            cmd.append(saida)
            msg(tr("Gravando as faixas lado a lado (cópia, sem recodificar; %d leituras do arquivo)...") % len(grupos))

            def ler(l):
                if dur and l.startswith("out_time="):
                    prog(25 + min(40, int(40 * _segundos(l[9:]) / dur)))
            _rodar(cmd, ler, cancelar=cancelar)
            msg(tr("Conferindo a ordem das faixas no arquivo consertado..."))
            depois = entrelacamento(saida, ferr, cancelar, lambda fr: prog(65 + int(fr * 15)), dur)
            if max(depois.values() or [0.0]) <= LIMITE_ENTRELACAMENTO_S:
                break
        else:
            raise RuntimeError(tr("Não consegui deixar as faixas lado a lado (a pior ficou %.0f s longe).")
                               % max(depois.values()))
        msg(tr("Conferindo se cada faixa ficou idêntica (hash, lê os dois arquivos)..."))
        h1 = _hashes(caminho, ["0:%d" % f.idx for f in fluxos], ferr, dur, lambda fr: prog(80 + int(fr * 10)),
                     cancelar)
        h2 = _hashes(saida, ["0:%d" % k for k in range(len(fluxos))], ferr, dur, lambda fr: prog(90 + int(fr * 10)),
                     cancelar)
        if not h1 or h1 != h2:
            raise RuntimeError(tr("O arquivo consertado não ficou idêntico ao original (hash diferente); "
                                  "ele não deve ser usado."))
        prog(100)
        return {"antes": antes, "depois": depois, "fora": fora, "consertou": True}
    except BaseException:
        if os.path.isfile(saida):
            try:
                os.remove(saida)
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def consertar_no_lugar(caminho, ferr, msg=None, prog=None, cancelar=None):
    """reintercalar() gravando por cima do proprio arquivo (via um arquivo temporario na mesma pasta)."""
    base, ext = os.path.splitext(caminho)
    tmp = base + ".consertando" + (ext or ".mkv")
    res = reintercalar(caminho, tmp, ferr, msg, prog, cancelar)
    if res["consertou"]:
        os.replace(tmp, caminho)
    return res
