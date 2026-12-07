# SPDX-License-Identifier: MIT
# EternalRemux - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalRemux_core.py - nucleo do EternalRemux (tudo que NAO e interface grafica): Blu-ray -> MKV SEM PERDAS.

  * planeja cada arquivo: os clipes da playlist na ordem, as faixas na ordem do disco (com idioma), capitulos;
  * monta com o FFmpeg em copia direta (-c copy): video, Dolby, DTS, TrueHD e legendas PGS passam byte a byte;
  * o LPCM do Blu-ray (que o MKV nao aceita no formato do disco) vira PCM comum: as MESMAS amostras, so muda a
    ordem dos bytes. Opcional: FLAC (compactacao sem perdas, como um zip; arquivo menor, som identico);
  * tempos exatos da playlist: cada clipe entra no ponto em que o player o tocaria (IN/OUT do MPLS, 45 kHz).
    Em emendas perfeitas (o relogio continua de um clipe para o outro) os horarios ficam iguais aos do disco;
  * confere: compara o disco e o MKV fluxo a fluxo (video e PCM decodificados quadro a quadro; o resto byte a
    byte, por MD5). O arquivo so ganha o nome final se passar; senao fica com _NAO_CONFERIDO no nome.

Linha de comando (para testes e para quem preferir):
    python EternalRemux_core.py "D:\\Filme.iso" --listar
    python EternalRemux_core.py "D:\\Filme.iso" --saida "D:\\Remux" [--playlists 00001,00002] [--clipes]
                                [--flac] [--sem-conferir] [--sem-md5]
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from array import array
from collections import deque
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import EternalRemux_bd as bd
import EternalRemux_udf as udf

VERSAO = "1.1.3"
NOME_APP = "EternalRemux"
if getattr(bd, "VERSAO_BD", None) != VERSAO:
    raise ImportError("EternalRemux_bd.py (versão %s) e EternalRemux_core.py (versão %s) não combinam.\n"
                      "Arquivo encontrado: %s" % (getattr(bd, "VERSAO_BD", "antiga"), VERSAO, bd.__file__))

CRIAR_SEM_JANELA = 0x08000000 if sys.platform == "win32" else 0
SONDA_BYTES = 50_000_000            # quanto o FFmpeg le de cada .m2ts para achar todas as faixas
SONDA_US = 30_000_000               # (e ate quantos microssegundos de video)
FOLGA_CORTE_S = 1.0                 # o clipe so e cortado (inpoint/outpoint) se a playlist pular mais que isto


class Cancelado(Exception):
    pass


# ----------------------------------------------------------------- ferramentas (mesma busca do EternalDub)
def pasta_do_programa():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _candidatos_ffmpeg(nome):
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
    _versao: tuple = None
    _fps_mode: bool = None
    _tb_demux: str = None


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
    return f


def ffmpeg_ok(f):
    return bool(shutil.which(f.ffmpeg) or os.path.isfile(f.ffmpeg)) and \
           bool(shutil.which(f.ffprobe) or os.path.isfile(f.ffprobe))


def versao_texto(f):
    try:
        p = subprocess.run([f.ffmpeg, "-hide_banner", "-version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, creationflags=CRIAR_SEM_JANELA, timeout=15)
        return p.stdout.decode("utf-8", "replace").strip().splitlines()[0]
    except Exception:
        return "ffmpeg (?)"


def versao_numero(f):
    """(maior, menor) da versao do FFmpeg; compilacoes 'N-12345-g...' (git) contam como novas."""
    if f._versao is None:
        m = re.search(r"version\s+n?(\d+)\.(\d+)", versao_texto(f))
        if m:
            f._versao = (int(m.group(1)), int(m.group(2)))
        elif re.search(r"version\s+(N-|git-|\d{4}-)", versao_texto(f)):
            f._versao = (99, 0)
        else:
            f._versao = (0, 0)
    return f._versao


def conferir_ffmpeg(f):
    """Texto do problema, ou None se o FFmpeg serve (precisa da versao 5 ou mais nova)."""
    if not ffmpeg_ok(f):
        return ("FFmpeg não encontrado. Coloque ffmpeg.exe e ffprobe.exe ao lado do programa, ou rode no Prompt "
                "de Comando:  winget install Gyan.FFmpeg")
    v = versao_numero(f)
    if v < (5, 0):
        return "Este FFmpeg é antigo (%s). O EternalRemux precisa da versão 5 ou mais nova." % versao_texto(f)
    return None


def _modo_fps(f):
    """-fps_mode (FFmpeg 5.1+) ou -vsync (antes): na conferencia nenhum quadro pode ser duplicado ou jogado fora."""
    if f._fps_mode is None:
        f._fps_mode = versao_numero(f) >= (5, 1)
    return ["-fps_mode", "passthrough"] if f._fps_mode else ["-vsync", "passthrough"]


def _base_do_arquivo(f):
    """Valor do -enc_time_base que mantem a base de tempo do arquivo (1/90000 no .m2ts) na conferencia:
    "demux" (FFmpeg 6.1 em diante; no FFmpeg 9 o antigo -1 nao existe mais) ou -1 (antes)."""
    if f._tb_demux is None:
        f._tb_demux = "demux" if versao_numero(f) >= (6, 1) else "-1"
    return f._tb_demux


# ----------------------------------------------------------------- processos
_RUIDO = ("Could not find codec parameters", "Consider increasing the value", "is not set in estimate_timings",
          "unspecified size", "no TS found at start of file", "co located POCs unavailable",
          "mmco: unref short failure", "number of reference frames", "Missing reference picture",
          "reference picture missing during reorder", "decode_slice_header error", "no frame!",
          "non-existing PPS", "Invalid NAL unit size", "error while decoding MB")


SILENCIO_MAX_S = 15 * 60             # o FFmpeg (com -progress) da sinal a cada meio segundo; calado tanto tempo = travado


def _rodar(cmd, ao_ler_linha=None, cancelar=None, tolerar=(0,), silencio_max=SILENCIO_MAX_S, erros_a_parte=False):
    """
    Roda um programa repassando cada linha (stdout+stderr). cancelar = threading.Event. Se o programa ficar
    `silencio_max` segundos sem escrever nada, e parado e vira erro (em vez de a janela ficar esperando para sempre).
    erros_a_parte: o stderr vai para um arquivo e so o stdout passa por ao_ler_linha (para saidas em que cada linha
    e um dado, como a lista de pacotes do ffprobe: uma mensagem de erro no meio estragaria uma linha).
    """
    arq_erros = tempfile.TemporaryFile(mode="w+b") if erros_a_parte else None
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=arq_erros if erros_a_parte else subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, universal_newlines=True, encoding="utf-8", errors="replace",
                         creationflags=CRIAR_SEM_JANELA)
    agora = time.monotonic()
    # ultimo: a ultima linha; avanco: a ultima vez que o horario do -progress andou (o FFmpeg continua escrevendo
    # o progresso mesmo parado, entao "sem linhas" nao basta)
    estado = {"cancelado": False, "travado": False, "ultimo": agora, "avanco": agora, "out": None}

    def parar():
        try:
            p.terminate()
        except OSError:
            pass

    def vigiar():
        while p.poll() is None:
            if cancelar is not None:
                if cancelar.wait(0.25):
                    estado["cancelado"] = True
                    parar()
                    return
            else:
                time.sleep(0.25)
            agora = time.monotonic()
            if agora - estado["ultimo"] > silencio_max or agora - estado["avanco"] > silencio_max:
                estado["travado"] = True
                parar()
                return
    threading.Thread(target=vigiar, daemon=True).start()
    cauda = deque(maxlen=30)
    dado = re.compile(r"^(?:[a-z_0-9]+=|-?[0-9]+,)")      # linhas do -progress e do csv: nao sao mensagens
    try:
        for linha in p.stdout:
            agora = time.monotonic()
            estado["ultimo"] = agora
            linha = linha.rstrip()
            if not linha:
                continue
            if linha.startswith("out_time_us="):
                if linha != estado["out"]:
                    estado["out"] = linha
                    estado["avanco"] = agora
            elif estado["out"] is None:
                estado["avanco"] = agora               # sem -progress: qualquer linha conta como avanco
            if not erros_a_parte and not dado.match(linha):
                cauda.append(linha)
            if ao_ler_linha:
                ao_ler_linha(linha)
    finally:
        try:
            p.stdout.close()
        except Exception:
            pass
        rc = p.wait()
        if arq_erros is not None:
            try:
                arq_erros.seek(0)
                for l in arq_erros.read().decode("utf-8", "replace").splitlines()[-30:]:
                    if l.strip():
                        cauda.append(l.rstrip())
            finally:
                arq_erros.close()
    cauda = list(cauda)
    programa = os.path.splitext(os.path.basename(cmd[0]))[0]
    programa = {"ffmpeg": "FFmpeg"}.get(programa.lower(), programa)
    if estado["cancelado"]:
        raise Cancelado()
    if estado["travado"]:
        raise RuntimeError("O %s ficou %d minutos sem avançar e foi parado.\nComando: %s\n%s"
                           % (programa, silencio_max // 60, " ".join(cmd[:12]) + " ...", "\n".join(cauda[-8:])))
    if rc not in tolerar:
        raise RuntimeError("O %s terminou com erro (código %s):\n%s" % (programa, rc, "\n".join(cauda[-15:])))
    return cauda


def sondar(caminho, f):
    """ffprobe JSON (fluxos e formato), lendo o bastante do .m2ts para achar todas as faixas."""
    cmd = [f.ffprobe, "-v", "error", "-probesize", str(SONDA_BYTES), "-analyzeduration", str(SONDA_US),
           "-show_streams", "-show_format", "-of", "json", str(caminho)]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           creationflags=CRIAR_SEM_JANELA, timeout=600)
    except subprocess.TimeoutExpired:
        raise RuntimeError("O ffprobe ficou 10 minutos sem terminar de ler as faixas de %s" % caminho)
    if p.returncode != 0:
        raise RuntimeError("O ffprobe não conseguiu ler %s:\n%s" % (caminho, p.stderr.decode("utf-8", "replace")[-600:]))
    return json.loads(p.stdout.decode("utf-8", "replace"))


# ----------------------------------------------------------------- o FFmpeg le o clipe desde o 1o byte?
_LEITURA_OK = set()


def _primeiro_pes(dados, pid):
    """(PTS em 90 kHz, byte) do 1o pacote PES com horario do PID, nos bytes do comeco de um .m2ts
    (pacotes de 192 bytes: 4 de cabecalho + 188 do TS). None se nao achar."""
    for k in range(len(dados) // 192):
        p = dados[k * 192 + 4:(k + 1) * 192]
        if p[0] != 0x47:
            return None                              # nao e um .m2ts alinhado: nao da para conferir assim
        if (((p[1] & 0x1F) << 8) | p[2]) != pid or not p[1] & 0x40:
            continue
        controle, i = (p[3] >> 4) & 3, 4
        if controle & 2:
            i += 1 + p[4]
        pes = p[i:]
        if not controle & 1 or len(pes) < 14 or pes[:3] != b"\0\0\1" or not pes[7] & 0x80:
            continue
        b = pes[9:14]
        pts = (((b[0] >> 1) & 7) << 30) | (b[1] << 22) | ((b[2] >> 1) << 15) | (b[3] << 7) | (b[4] >> 1)
        return pts, k * 192
    return None


def _ler_comeco(url, n):
    """Os primeiros n bytes do clipe, lidos pelo Python (sem o FFmpeg)."""
    t = udf.trecho_da_url(url)
    base, ini, fim = t if t else (url, 0, None)
    with open(base, "rb") as fh:
        fh.seek(ini)
        return fh.read(n if fim is None else min(n, fim - ini))


def conferir_leitura(url, f, pid):
    """
    Confere se o FFmpeg le o clipe desde o primeiro byte: o 1o quadro de video que ele entrega (horario e posicao)
    tem que ser o que o programa acha lendo o arquivo sozinho. Pega leituras erradas como a do subfile do
    FFmpeg 8.0 a 9.0 em trechos de mais de 2 GiB, que perdia o comeco do clipe sem avisar (e a conferencia final
    nao via, porque lia o disco do mesmo jeito errado).
    """
    if pid is None or url in _LEITURA_OK:
        return
    try:
        esperado = _primeiro_pes(_ler_comeco(url, 4 << 20), pid)
    except OSError:
        esperado = None
    if esperado is None:
        return
    cmd = [f.ffprobe, "-v", "error", "-select_streams", "i:%d" % pid, "-read_intervals", "%+#1",
           "-show_entries", "packet=pts,pos", "-of", "csv=p=0", str(url)]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           creationflags=CRIAR_SEM_JANELA, timeout=300)
    except subprocess.TimeoutExpired:
        raise RuntimeError("O ffprobe ficou 5 minutos sem conseguir ler o começo de %s" % url)
    visto = None
    for linha in p.stdout.decode("utf-8", "replace").splitlines():
        c = linha.strip().strip(",").split(",")
        if len(c) >= 2 and c[0].lstrip("-").isdigit() and c[1].isdigit():
            visto = (int(c[0]) % (1 << 33), int(c[1]) - int(c[1]) % 192)
            break
    if visto != esperado:
        raise RuntimeError(
            "O FFmpeg não está lendo o clipe desde o começo: o 1º quadro de vídeo que ele entrega %s, mas no arquivo "
            "o 1º está no byte %d (horário %.3f s). Nada foi gravado. Isso é defeito desta versão do FFmpeg (%s): "
            "tente outra versão.\n(%s)"
            % (("está no byte %d (horário %.3f s)" % (visto[1], visto[0] / 90000.0)) if visto else "não veio",
               esperado[1], esperado[0] / 90000.0, versao_texto(f), url))
    _LEITURA_OK.add(url)


def _sondar_clipe(url, f):
    """sondar() de um clipe do disco + conferir_leitura() pelo PID do video."""
    sonda = sondar(url, f)
    v = next((x for x in sonda.get("streams", []) if x.get("codec_type") == "video"), None)
    conferir_leitura(url, f, _id(v) if v else None)
    return sonda


def _num(x, padrao=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return padrao


def _id(s):
    try:
        return int(str(s.get("id", "-1")), 0)
    except ValueError:
        return -1


# ----------------------------------------------------------------- plano
@dataclass
class Opcoes:
    lpcm: str = "pcm"               # "pcm" (as mesmas amostras) ou "flac" (compactado sem perdas)
    conferir: bool = True           # compara disco x MKV fluxo a fluxo depois de montar
    nucleo_ac3: bool = True         # mantem o nucleo AC-3 que vem junto do Dolby TrueHD
    faixas_fora: bool = False       # tambem as faixas do .m2ts que a playlist nao lista
    angulo: int = 1
    por_capitulo: bool = False      # um MKV por capitulo (cada videoclipe/musica num arquivo)


@dataclass
class ItemPlano:
    caminho: str                    # .m2ts
    clipe: str
    entrada: int                    # IN (45 kHz)
    saida: int                      # OUT
    inicio_arquivo_us: int          # start_time do .m2ts (microssegundos, como o FFmpeg conta)
    fim_arquivo_us: int
    inpoint_us: int = None
    outpoint_us: int = None
    duracao_us: int = 0             # diretiva "duration" do concat (calculada em planejar)


@dataclass
class Fluxo:
    idx: int                        # indice do fluxo no concat (= no 1o .m2ts, ou a posicao declarada)
    pid: int
    tipo: str                       # video, audio, subtitle
    codec: str                      # codec do disco (ffprobe)
    codec_saida: str                # copy, pcm_s16le, pcm_s24le, flac
    idioma: str = "und"
    titulo: str = ""
    padrao: bool = False
    nota: str = ""                  # "núcleo AC-3", "fora da playlist"...

    def rotulo(self):
        nome = {"video": "vídeo", "audio": "áudio", "subtitle": "legenda"}[self.tipo]
        conv = "" if self.codec_saida == "copy" else " → %s" % self.codec_saida
        return "%s %s%s [%s] PID 0x%04X%s%s" % (nome, self.codec, conv, self.idioma, self.pid,
                                               (" — " + self.titulo) if self.titulo else "",
                                               (" (%s)" % self.nota) if self.nota else "")


@dataclass
class Plano:
    nome: str                       # nome do arquivo final, sem extensao
    pasta: Path
    origem: str                     # "00001.mpls" ou "00003.m2ts"
    itens: list
    fluxos: list
    capitulos_us: list              # inicio de cada capitulo no MKV (microssegundos)
    duracao_us: int                 # duracao esperada do MKV
    titulo: str = ""
    fonte: str = ""                 # nome da ISO/disco
    por_id: bool = False            # concat casando faixas pelo PID (os clipes tem faixas em ordens diferentes)
    avisos: list = field(default_factory=list)
    tamanho: int = 0                # bytes dos .m2ts (estimativa do MKV)
    ordem_por_id: list = field(default_factory=list)   # fluxos declarados no concat (so com por_id)

    @property
    def saida(self):
        return self.pasta / (self.nome + ".mkv")


def nome_de_arquivo(texto):
    texto = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(texto))
    texto = re.sub(r"\s+", " ", texto).strip().rstrip(". ")
    return texto[:150] or "Blu-ray"


def _canais(s):
    lay = s.get("channel_layout") or ""
    n = int(_num(s.get("channels"), 0))
    m = re.match(r"(\d+\.\d+)", lay)
    if m:
        return m.group(1)
    return {1: "1.0", 2: "2.0", 3: "3.0", 4: "4.0", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}.get(n, "%d canais" % n)


_NOME_AUDIO = {"ac3": "Dolby Digital", "eac3": "Dolby Digital Plus", "truehd": "Dolby TrueHD", "mlp": "MLP",
               "pcm_bluray": "LPCM", "mp2": "MPEG áudio", "mp3": "MPEG áudio"}


def _titulo_audio(s, faixa=None, nucleo=False):
    codec = s.get("codec_name", "")
    if codec == "dts":
        perfil = s.get("profile") or ""
        nome = {"DTS-HD MA": "DTS-HD MA", "DTS-HD HRA": "DTS-HD HR", "DTS Express": "DTS Express"}.get(perfil, "DTS")
        if "X" in perfil and nome == "DTS-HD MA":
            nome = perfil
    else:
        nome = _NOME_AUDIO.get(codec, codec.upper())
    texto = "%s %s" % (nome, _canais(s))
    if codec == "pcm_bluray":
        bits = int(_num(s.get("bits_per_raw_sample"), 0))
        if bits:
            texto += " %d bits" % bits
    if nucleo:
        texto += " (núcleo do TrueHD)"
    if faixa is not None and faixa.grupo == "audio_sec":
        texto += " (áudio secundário)"
    return texto


def _decidir_codec(s, op, avisos):
    """O que fazer com cada faixa (nunca recodifica com perdas)."""
    tipo, codec = s.get("codec_type"), s.get("codec_name", "")
    if tipo != "audio" or codec != "pcm_bluray":
        return "copy"
    bits = int(_num(s.get("bits_per_raw_sample"), 0)) or (16 if s.get("sample_fmt") == "s16" else 24)
    pcm = "pcm_s16le" if bits <= 16 else "pcm_s24le"
    if op.lpcm == "flac":
        if bits in (16, 24):
            return "flac"
        avisos.append("LPCM de %d bits ficou em PCM (o FLAC guardaria em outro tamanho de amostra)" % bits)
    return pcm


def _montar_fluxos(escolhidos, faixas, op, avisos, por_id=False):
    """Faixas do MKV: codec de saida, idioma, titulo e padrao (o 1o video e o 1o audio), na ordem do disco."""
    fluxos = []
    primeiro = {"video": True, "audio": True}
    for pos, (s, fx, nucleo) in enumerate(escolhidos):
        tipo = s["codec_type"]
        idx = pos if por_id else s["index"]
        cs = _decidir_codec(s, op, avisos)
        idioma = (fx.idioma if fx and fx.idioma else "und")
        titulo = _titulo_audio(s, fx, nucleo) if tipo == "audio" else ""
        nota = "fora da playlist" if faixas and fx is None else ""
        padrao = tipo in primeiro and primeiro[tipo]
        if tipo in primeiro:
            primeiro[tipo] = False
        fluxos.append(Fluxo(idx, _id(s), tipo, s.get("codec_name", "?"), cs, idioma, titulo, padrao, nota))
    fluxos.sort(key=lambda x: ("video", "audio", "subtitle").index(x.tipo))   # estavel: mantem a ordem do disco
    return fluxos


def _clipes_da_playlist(disco, pl, angulo):
    nomes = pl.clipes(angulo)
    caminhos = []
    for n in nomes:
        c = disco.caminho_clipe(n)
        if c is None:
            raise bd.ErroDisco("A playlist %s usa %s.m2ts, que não está no disco." % (pl.nome, n))
        caminhos.append(c)            # caminho absoluto, ou URL subfile (leitura direta da ISO)
    return nomes, caminhos


def _escolher_fluxos(sonda, faixas_stn, op, avisos):
    """Fluxos do .m2ts que entram no MKV, na ordem do disco: video, audio, legendas."""
    fluxos = [s for s in sonda["streams"] if s.get("codec_type") in ("video", "audio", "subtitle")
              and s.get("codec_name") and s.get("codec_name") != "unknown"]
    escolhidos = []
    usados = set()
    if faixas_stn:
        ordem = [("video", ("video",)), ("audio", ("audio", "audio_sec")), ("subtitle", ("legenda",))]
        for tipo, grupos in ordem:
            for g in grupos:
                for fx in faixas_stn:
                    if fx.grupo != g or not fx.no_clipe:
                        continue
                    achados = [s for s in fluxos if _id(s) == fx.pid and s["index"] not in usados]
                    if not achados:
                        avisos.append("a playlist lista %s (PID 0x%04X), mas o .m2ts não tem essa faixa"
                                      % (fx.descricao(), fx.pid))
                        continue
                    for k, s in enumerate(achados):
                        nucleo = k > 0 and s.get("codec_name") == "ac3" and achados[0].get("codec_name") == "truehd"
                        if nucleo and not op.nucleo_ac3:
                            usados.add(s["index"])
                            continue
                        escolhidos.append((s, fx, nucleo))
                        usados.add(s["index"])
            if op.faixas_fora:
                for s in fluxos:
                    if s.get("codec_type") == tipo and s["index"] not in usados:
                        escolhidos.append((s, None, False))
                        usados.add(s["index"])
        for s in fluxos:
            if s["index"] not in usados:
                if _id(s) == 0x1015 and s.get("codec_name") == "hevc":
                    avisos.append("camada extra do Dolby Vision (PID 0x1015) ficou de fora: o MKV leva a camada "
                                  "principal (HDR10)")
                elif _id(s) == 0x1012:
                    avisos.append("segunda vista do 3D (PID 0x1012) ficou de fora: o MKV sai em 2D")
                else:
                    avisos.append("faixa %s PID 0x%04X não está na playlist: ficou de fora"
                                  % (s.get("codec_name"), _id(s)))
    else:
        for tipo in ("video", "audio", "subtitle"):
            anterior = None
            for s in fluxos:
                if s.get("codec_type") == tipo:
                    nucleo = (anterior is not None and _id(anterior) == _id(s) and s.get("codec_name") == "ac3"
                              and anterior.get("codec_name") == "truehd")
                    anterior = s
                    if nucleo and not op.nucleo_ac3:
                        continue
                    escolhidos.append((s, None, nucleo))
    return escolhidos


def _url_trecho(url, ini_bytes, fim_bytes=None):
    """
    O mesmo .m2ts lido de ini_bytes ate fim_bytes (None = ate o fim), contados do comeco do clipe. Dentro da ISO,
    soma ao trecho dela. Sempre pelo udf.url_trecho (pedacos de ate 1 GiB: o subfile do FFmpeg 8/9 erra acima de 2 GiB).
    """
    t = udf.trecho_da_url(url)
    if t:
        base, a, b = t
        return udf.url_trecho(base, a + ini_bytes, (a + fim_bytes) if fim_bytes else b)
    if not ini_bytes and not fim_bytes:
        return url
    return udf.url_trecho(url, ini_bytes, fim_bytes or os.path.getsize(url))


def _url_a_partir(url, deslocamento_bytes):
    """O mesmo arquivo, lido a partir de `deslocamento_bytes`."""
    return _url_trecho(url, deslocamento_bytes, None)


# ----------------------------------------------------------------- indice do clipe
class Indice:
    """
    Todos os pacotes de um .m2ts, lidos UMA vez do comeco ao fim (sem buscar por horario: num .m2ts grande a busca
    do FFmpeg pode demorar muito ou cair no lugar errado). Por fluxo, na ordem do arquivo (= ordem de
    decodificacao): pts e dts em segundos, posicao em bytes e quadro-chave. Arrays compactos: ~25 bytes por pacote.
    """

    def __init__(self):
        self.fluxos = {}
        self._chaves = {}
        self.quebras = []        # [(fluxo, horario_antes, horario_depois, byte)]: o relogio volta no meio do clipe

    def _fluxo(self, idx):
        if idx not in self.fluxos:
            self.fluxos[idx] = {"pts": array("d"), "dts": array("d"), "pos": array("q"), "chave": bytearray()}
        return self.fluxos[idx]

    def adicionar(self, idx, pts, dts, pos, chave):
        fl = self._fluxo(idx)
        if pts != pts:                               # NaN: sem horario neste pacote, usa o anterior
            pts = dts if dts == dts else (fl["pts"][-1] if fl["pts"] else 0.0)
        if dts != dts:
            dts = pts
        if fl["dts"] and dts < fl["dts"][-1] - 1.0 and len(self.quebras) < 20:
            self.quebras.append((idx, fl["dts"][-1], dts, pos))
        fl["pts"].append(pts)
        fl["dts"].append(dts)
        fl["pos"].append(pos)
        fl["chave"].append(1 if chave else 0)

    def pacotes(self):
        return sum(len(fl["pos"]) for fl in self.fluxos.values())

    def chaves(self, idx):
        """(pts dos quadros-chave, indice de cada um no fluxo), em ordem de horario."""
        if idx not in self._chaves:
            fl = self.fluxos.get(idx)
            lista = [i for i, k in enumerate(fl["chave"]) if k] if fl else []
            lista.sort(key=lambda i: fl["pts"][i])
            self._chaves[idx] = ([fl["pts"][i] for i in lista], lista)
        return self._chaves[idx]

    def primeiro_depois(self, idx, t):
        """Posicao (bytes) do 1o pacote do fluxo com pts >= t (o audio e as legendas vem em ordem de horario)."""
        fl = self.fluxos.get(idx)
        if not fl or not fl["pts"]:
            return None
        i = bisect_left(fl["pts"], t)
        return fl["pos"][i] if i < len(fl["pos"]) else None


_INDICES = {}            # url -> Indice (os ultimos usados; um clipe de 1 h ocupa uns 25 MB)
_INDICES_MAX = 3


def indice_do_clipe(url, f, msg=None, prog=None, cancelar=None, tamanho=0, rotulo=""):
    """
    Le o .m2ts inteiro com o ffprobe (so os cabecalhos dos pacotes, sem decodificar) e devolve o Indice.
    prog(fracao) pela posicao no arquivo. Leva mais ou menos o tempo de copiar o arquivo.
    """
    if url in _INDICES:
        return _lembrar_indice(url, _INDICES[url])
    msg = msg or (lambda t: None)
    rotulo = rotulo or "o clipe"
    msg("Lendo %s do começo ao fim para achar os quadros-chave (uma vez só%s)..."
        % (rotulo, (", %s" % bd.tamanho_texto(tamanho)) if tamanho else ""))
    cmd = [f.ffprobe, "-v", "error", "-show_entries", "packet=stream_index,pts_time,dts_time,pos,flags",
           "-of", "csv=p=0", url]
    ind = Indice()
    estado = {"ultimo": 0.0, "n": 0, "ruins": 0}
    t0 = time.monotonic()

    def ler(linha):
        c = linha.split(",")
        if len(c) < 5:
            estado["ruins"] += 1
            return
        try:
            pos = int(c[3])
            ind.adicionar(int(c[0]), float(c[1]) if c[1] not in ("", "N/A") else float("nan"),
                          float(c[2]) if c[2] not in ("", "N/A") else float("nan"), pos, "K" in c[4])
        except ValueError:
            estado["ruins"] += 1
            return
        estado["n"] += 1
        if prog and tamanho and estado["n"] % 2000 == 0:
            agora = time.monotonic()
            if agora - estado["ultimo"] > 0.25:
                estado["ultimo"] = agora
                prog(min(1.0, pos / tamanho))
    _rodar(cmd, ler, cancelar, silencio_max=10 * 60, erros_a_parte=True)
    if prog:
        prog(1.0)
    if not ind.fluxos:
        raise RuntimeError("O ffprobe não achou nenhum pacote em %s" % rotulo)
    msg("   %s: %d pacotes lidos em %.0f s" % (rotulo, estado["n"], time.monotonic() - t0))
    if estado["ruins"]:
        msg("   aviso: %d linha(s) da leitura de %s não deu para entender" % (estado["ruins"], rotulo))
    return _lembrar_indice(url, ind)


def _lembrar_indice(url, ind):
    """Guarda o indice como o mais recente (os mais antigos saem: cada um ocupa memoria)."""
    _INDICES.pop(url, None)
    while len(_INDICES) >= _INDICES_MAX:
        _INDICES.pop(next(iter(_INDICES)))
    _INDICES[url] = ind
    return ind


def _sem_quebras(ind, rotulo):
    """Cortar pelo horario so funciona se o relogio do clipe nao recomeca no meio dele."""
    if ind.quebras:
        idx, antes, depois, pos = ind.quebras[0]
        raise RuntimeError("O relógio de %s recomeça no meio do arquivo (faixa %d: de %.3f s volta para %.3f s, no "
                           "byte %d). Não dá para cortar este clipe por horário com segurança. Use o modo \"Um MKV "
                           "por clipe\" para ele." % (rotulo, idx, antes, depois, pos))


def _chave_perto(ind, v_idx, t, depois=False, tol=0.02):
    """Indice (no fluxo de video) do quadro-chave: o ultimo com pts <= t + tol, ou (depois) o 1o com pts >= t - tol."""
    pts, lista = ind.chaves(v_idx)
    if depois:
        j = bisect_left(pts, t - tol)
        return lista[j] if j < len(lista) else None
    j = bisect_right(pts, t + tol) - 1
    return lista[j] if j >= 0 else None


def _cortar_comeco(it, ent_us, v_idx, ind, f, avisos):
    """
    A playlist comeca no meio do clipe: le o clipe a partir do byte do quadro-chave que fica no ponto IN
    (ou logo antes), como um player. Buscar por tempo no .m2ts cai depois do quadro-chave e estraga o comeco.
    """
    ent = float(ent_us) / 1e6
    k = _chave_perto(ind, v_idx, ent, tol=0.0005) if v_idx is not None else None
    if k is not None:
        pos = ind.fluxos[v_idx]["pos"][k]
        pos -= pos % 192                                 # comeco do pacote de 192 bytes do .m2ts
        url = _url_a_partir(it.caminho, pos)
        fmt = sondar(url, f).get("format", {})
        pulado = ent - it.inicio_arquivo_us / 1e6
        it.caminho = url
        it.inicio_arquivo_us = int(round(_num(fmt.get("start_time")) * 1_000_000))
        avisos.append("%s.m2ts: a playlist começa %.1f s depois do início do clipe (lido a partir do quadro-chave "
                      "desse ponto)" % (it.clipe, pulado))
        return
    it.inpoint_us = int(round(ent_us))
    avisos.append("%s.m2ts: a playlist começa no meio do clipe e não achei o quadro-chave; cortado por tempo"
                  % it.clipe)


def _cortar_fim(it, sai_us, v_idx, mapeados, ind, avisos):
    """
    A playlist termina antes do fim do clipe. O FFmpeg para de ler o clipe no primeiro pacote com horario de
    decodificacao >= outpoint; no .m2ts o video vem adiantado, entao um outpoint = OUT cortaria o audio antes
    do OUT. Aqui o outpoint fica logo depois de tudo que toca antes do OUT (em todas as faixas).
    """
    sai = float(sai_us) / 1e6 - 0.0005
    ultimo_pos = None
    for idx in mapeados:
        fl = ind.fluxos.get(idx)
        if not fl or not fl["pts"]:
            continue
        if idx == v_idx:                                 # video: pts fora de ordem; olha os ultimos antes do OUT
            j = bisect_left(fl["dts"], sai)
            cand = [fl["pos"][i] for i in range(max(0, j - 40), min(len(fl["pts"]), j + 1)) if fl["pts"][i] < sai]
        else:
            j = bisect_left(fl["pts"], sai)
            cand = [fl["pos"][j - 1]] if j > 0 else []
        if cand:
            ultimo_pos = max(cand + ([ultimo_pos] if ultimo_pos is not None else []))
    if ultimo_pos is None:
        it.outpoint_us = int(round(sai_us))
        avisos.append("%s.m2ts: a playlist termina no meio do clipe; cortado no ponto OUT" % it.clipe)
        return
    limite = None
    for idx in mapeados:
        fl = ind.fluxos.get(idx)
        if not fl or not fl["pos"]:
            continue
        j = bisect_right(fl["pos"], ultimo_pos) - 1
        if j >= 0:
            limite = fl["dts"][j] if limite is None else max(limite, fl["dts"][j])
    it.outpoint_us = max(int(round(sai_us)), int(round((limite or 0) * 1_000_000)) + 1)
    avisos.append("%s.m2ts: a playlist termina antes do fim do clipe (cortado %.3f s depois do ponto OUT, para "
                  "não perder áudio)" % (it.clipe, (it.outpoint_us - float(sai_us)) / 1e6))


def planejar(disco, origem, pasta, nome=None, op=None, f=None, msg=None, prog=None, cancelar=None):
    """
    origem: Playlist (um MKV com a playlist inteira) ou str com o nome de um clipe (o .m2ts inteiro).
    Le o comeco de cada .m2ts (ffprobe) e calcula tudo; nao escreve nada.
    """
    op = op or Opcoes()
    f = f or achar_ferramentas()
    msg = msg or (lambda t: None)
    avisos = []
    if isinstance(origem, bd.Playlist):
        pl = origem
        nomes, caminhos = _clipes_da_playlist(disco, pl, op.angulo)
        trechos = [(it.entrada, it.saida) for it in pl.itens]
        faixas = pl.faixas()
        rotulo = "%s.mpls" % pl.nome
        nome = nome or "%s - %s" % (disco.nome, pl.nome)
        if pl.angulos > 1:
            avisos.append("playlist com %d ângulos: usando o ângulo %d" % (pl.angulos, op.angulo))
    else:
        pl = None
        c = disco.caminho_clipe(str(origem))
        if c is None:
            raise bd.ErroDisco("%s.m2ts não está no disco." % origem)
        nomes, caminhos, trechos = [str(origem)], [c], [None]
        faixas = []
        for p in disco.playlists:                   # a tabela de faixas de uma playlist que usa o clipe
            it = next((it for it in p.itens if it.clipe == str(origem)), None)
            if it:
                faixas = list(it.faixas)
                break
        rotulo = "%s.m2ts" % origem
        nome = nome or "%s - clipe %s" % (disco.nome, origem)
    sondas = {}
    for n, c in zip(nomes, caminhos):
        if n not in sondas:
            msg("Lendo as faixas de %s.m2ts..." % n)
            sondas[n] = _sondar_clipe(c, f)
    ref = sondas[nomes[0]]
    escolhidos = _escolher_fluxos(ref, faixas, op, avisos)
    if not escolhidos:
        raise RuntimeError("Nenhuma faixa de vídeo, áudio ou legenda que dê para ler em %s.m2ts. Se a ISO foi "
                           "copiada de um disco comprado sem tirar a proteção (AACS), os vídeos estão "
                           "criptografados e nenhum programa consegue ler assim." % nomes[0])

    # os outros clipes tem as mesmas faixas na mesma posicao? (o concat casa pela posicao)
    por_id = False
    for n in nomes[1:]:
        outros = {s["index"]: s for s in sondas[n]["streams"]}
        for s, _fx, _nc in escolhidos:
            o = outros.get(s["index"])
            if not o or _id(o) != _id(s) or o.get("codec_name") != s.get("codec_name"):
                por_id = True
    if por_id:
        pids = [_id(s) for s, _fx, _nc in escolhidos]
        if len(set(pids)) != len(pids):
            raise RuntimeError("Os clipes desta playlist têm as faixas em ordens diferentes e há faixas que "
                               "dividem o mesmo PID (TrueHD com núcleo AC-3). Use o modo \"um MKV por clipe\" "
                               "ou desligue o núcleo AC-3.")
        for n in nomes[1:]:
            ids = {_id(s) for s in sondas[n]["streams"]}
            for p in pids:
                if p not in ids:
                    raise RuntimeError("%s.m2ts não tem a faixa PID 0x%04X que os outros clipes têm. Use o modo "
                                       "\"um MKV por clipe\"." % (n, p))
        avisos.append("os clipes têm as faixas em ordens diferentes: casando pelo PID")

    # itens com os tempos (inteiros: microssegundos do FFmpeg e ticks de 45 kHz do disco)
    v_pid = next((_id(s) for s, _fx, _nc in escolhidos if s.get("codec_type") == "video"), None)
    pids_mapeados = {_id(s) for s, _fx, _nc in escolhidos}
    itens, cortes = [], []
    for n, c, tr in zip(nomes, caminhos, trechos):
        # indices dos fluxos NESTE clipe (podem estar em outra ordem que no primeiro)
        v_idx = next((x["index"] for x in sondas[n]["streams"] if _id(x) == v_pid and
                      x.get("codec_type") == "video"), None)
        mapeados = {x["index"] for x in sondas[n]["streams"] if _id(x) in pids_mapeados}
        fmt = sondas[n].get("format", {})
        ini_us = int(round(_num(fmt.get("start_time")) * 1_000_000))
        fim_us = ini_us + int(round(_num(fmt.get("duration")) * 1_000_000))
        if tr is None:
            tr = (Fraction(ini_us * bd.TICKS, 1_000_000), Fraction(fim_us * bd.TICKS, 1_000_000))
        it = ItemPlano(c, n, tr[0], tr[1], ini_us, fim_us)
        ent_us = Fraction(tr[0] * 1_000_000, bd.TICKS)
        sai_us = Fraction(tr[1] * 1_000_000, bd.TICKS)
        corta_ini = ent_us - ini_us > FOLGA_CORTE_S * 1_000_000
        corta_fim = fim_us - sai_us > FOLGA_CORTE_S * 1_000_000
        if corta_ini or corta_fim:
            cortes.append((it, n, c, v_idx, mapeados, ent_us if corta_ini else None, sai_us if corta_fim else None))
        itens.append(it)
    # a playlist usa so um pedaco de algum clipe: le esses clipes uma vez (indice) para cortar no quadro-chave
    a_ler = list(dict.fromkeys(c for _it, _n, c, *_r in cortes if c not in _INDICES))
    for it, n, c, v_idx, mapeados, ent_us, sai_us in cortes:
        k = a_ler.index(c) if c in a_ler else 0
        ind = indice_do_clipe(c, f, msg, (lambda x, k=k, n=n: prog((k + x) / len(a_ler), "lendo %s.m2ts" % n))
                              if prog and a_ler else None, cancelar, disco.tamanho_clipe(n), "%s.m2ts" % n)
        _sem_quebras(ind, "%s.m2ts" % n)
        if ent_us is not None:
            _cortar_comeco(it, ent_us, v_idx, ind, f, avisos)
        if sai_us is not None:
            _cortar_fim(it, sai_us, v_idx, mapeados, ind, avisos)
    # Onde cada clipe comeca no MKV. Num player, o ponto IN do item i toca em T_i (soma das duracoes dos itens
    # anteriores). O concat poe o comeco dos dados do item i (comeco_i) em offset_i, entao
    #     offset_i = T_i + (comeco_i - IN_i) + desloc,   desloc = IN_0 - comeco_0 (onde o IN do 1o cai no MKV).
    # Com o relogio continuo entre clipes (emenda perfeita) isso devolve exatamente os horarios do disco.
    # Um item cortado antes do fim do clipe pode ir um pouco alem do OUT (para nao perder audio): o IN do item
    # seguinte vai para depois desse fim (o resto da playlist anda junto) em vez de o video ficar por cima.
    # Tudo em fracoes; so a diretiva final e arredondada (1 us), sem acumular.
    def comeco(it):
        return it.inpoint_us if it.inpoint_us is not None else it.inicio_arquivo_us

    def us(ticks):
        return Fraction(ticks * 1_000_000, bd.TICKS)
    desloc = us(itens[0].entrada) - comeco(itens[0])
    offsets, t, folga, fim_anterior = [], Fraction(0), Fraction(0), None
    inicios_playlist = []
    for it in itens:
        ideal = t + (comeco(it) - us(it.entrada)) + desloc + folga
        if fim_anterior is not None:               # o IN deste item nao pode cair antes do fim do anterior
            in_mkv = ideal + (us(it.entrada) - comeco(it))
            if in_mkv < fim_anterior:
                folga += fim_anterior - in_mkv
                ideal += fim_anterior - in_mkv
        offsets.append(ideal)
        inicios_playlist.append(t)
        fim_anterior = ideal + (it.outpoint_us - comeco(it)) if it.outpoint_us is not None else None
        t += us(it.saida - it.entrada)
    if folga:
        avisos.append("os cortes no meio de clipes deixaram %.3f s a mais no total (nada do disco foi perdido)"
                      % (float(folga) / 1e6))
    arred = [int(round(o)) for o in offsets]
    for i, it in enumerate(itens):
        if i + 1 < len(itens):
            it.duracao_us = arred[i + 1] - arred[i]
        else:
            fim = (it.outpoint_us if it.outpoint_us is not None else it.fim_arquivo_us)
            it.duracao_us = max(1, int(round(fim - comeco(it))))
        if it.duracao_us <= 0:
            raise RuntimeError("Tempo inválido no item %d (%s.m2ts) da playlist" % (i, it.clipe))
    ultimo = itens[-1]
    fim_ultimo = Fraction(ultimo.outpoint_us) if ultimo.outpoint_us is not None else us(ultimo.saida)
    duracao_us = int(round(offsets[-1] + fim_ultimo - comeco(ultimo)))

    def no_mkv(c_ticks):
        """Tempo da playlist (ticks) -> tempo no MKV (us)."""
        c = us(c_ticks)
        k = max(i for i, t0 in enumerate(inicios_playlist) if t0 <= c or i == 0)
        return offsets[k] + (c - inicios_playlist[k]) + (us(itens[k].entrada) - comeco(itens[k]))

    fluxos = _montar_fluxos(escolhidos, faixas, op, avisos, por_id)

    # capitulos (no MKV): o tempo da playlist levado para o MKV (o primeiro sempre no 0)
    caps = []
    if pl is not None:
        for c in pl.capitulos():
            caps.append(0 if c == 0 else int(round(no_mkv(c))))
    tamanho = sum(disco.tamanho_clipe(n) for n in dict.fromkeys(nomes))
    plano = Plano(nome_de_arquivo(nome), Path(pasta), rotulo, itens, fluxos, caps, duracao_us,
                  titulo=(disco.titulo or disco.nome), fonte=disco.nome, por_id=por_id, avisos=avisos,
                  tamanho=tamanho)
    if por_id:
        plano.ordem_por_id = [s for s, _fx, _nc in escolhidos]
    return plano


# ----------------------------------------------------------------- comando
def _segundos_us(us):
    us = int(us)
    sinal = "-" if us < 0 else ""
    us = abs(us)
    return "%s%d.%06d" % (sinal, us // 1_000_000, us % 1_000_000)


def _aspas_concat(caminho):
    return "'" + str(caminho).replace("\\", "/").replace("'", "'\\''") + "'"


def escrever_concat(plano, destino):
    linhas = ["ffconcat version 1.0"]
    if plano.por_id:
        for s in plano.ordem_por_id:
            linhas += ["stream", "exact_stream_id 0x%X" % _id(s)]
    for it in plano.itens:
        linhas.append("file " + _aspas_concat(it.caminho))
        linhas.append("option probesize %d" % SONDA_BYTES)
        linhas.append("option analyzeduration %d" % SONDA_US)
        if it.inpoint_us is not None:
            linhas.append("inpoint " + _segundos_us(it.inpoint_us))
        if it.outpoint_us is not None:
            linhas.append("outpoint " + _segundos_us(it.outpoint_us))
        linhas.append("duration " + _segundos_us(it.duracao_us))
    Path(destino).write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return destino


def _escapar_meta(t):
    return re.sub(r"([=;#\\\n])", r"\\\1", str(t))


def escrever_capitulos(plano, destino):
    linhas = [";FFMETADATA1"]
    caps = plano.capitulos_us
    for i, ini in enumerate(caps):
        fim = caps[i + 1] if i + 1 < len(caps) else max(ini + 1, plano.duracao_us)
        linhas += ["[CHAPTER]", "TIMEBASE=1/1000000", "START=%d" % ini, "END=%d" % fim,
                   "title=" + _escapar_meta("Capítulo %02d" % (i + 1))]
    Path(destino).write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return destino


def entrada_ffmpeg(plano, tmp):
    lista = escrever_concat(plano, Path(tmp) / "lista.ffconcat")
    # subfile: leitura direta de dentro da ISO (o concat so aceita outros protocolos se liberados aqui)
    return ["-protocol_whitelist", "file,subfile,concat,crypto,data", "-f", "concat", "-safe", "0",
            "-probesize", str(SONDA_BYTES), "-analyzeduration", str(SONDA_US), "-i", str(lista)]


def comando(plano, f, tmp, saida):
    cmd = [f.ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "warning", "-nostats", "-progress", "pipe:1"]
    cmd += entrada_ffmpeg(plano, tmp)
    if plano.capitulos_us:
        cmd += ["-f", "ffmetadata", "-i", str(escrever_capitulos(plano, Path(tmp) / "capitulos.txt"))]
    for fl in plano.fluxos:
        cmd += ["-map", "0:%d" % fl.idx]
    cmd += ["-map_metadata", "-1", "-map_chapters", "1" if plano.capitulos_us else "-1"]
    for k, fl in enumerate(plano.fluxos):
        cmd += ["-c:%d" % k, fl.codec_saida]
        if fl.codec_saida == "flac":
            cmd += ["-compression_level:%d" % k, "8"]
        cmd += ["-metadata:s:%d" % k, "language=" + (fl.idioma or "und")]
        if fl.titulo:
            cmd += ["-metadata:s:%d" % k, "title=" + fl.titulo]
        cmd += ["-disposition:%d" % k, "default" if fl.padrao else "0"]
    cmd += ["-default_mode", "passthrough", "-copyinkf", "-max_muxing_queue_size", "8192",
            "-metadata", "title=" + plano.titulo,
            "-metadata", "ETERNALREMUX_FONTE=" + plano.fonte,
            "-metadata", "ETERNALREMUX_ORIGEM=" + plano.origem,
            "-metadata", "ETERNALREMUX_VERSAO=" + VERSAO,
            str(saida)]
    return cmd


# ----------------------------------------------------------------- montar
def _progresso(duracao_us, prog, inicio=0.0, peso=1.0, base_us=0):
    """Progresso pelo -progress do FFmpeg. base_us: horario em que a saida comeca (com -copyts, os horarios do
    disco, que podem comecar em 600 s ou mais: sem descontar, a barra pularia para o fim e ficaria parada)."""
    def ler(l):
        if prog and duracao_us > 0 and l.startswith("out_time_us="):
            try:
                v = int(l.split("=", 1)[1]) - base_us
            except ValueError:
                return
            prog(inicio + peso * max(0.0, min(1.0, v / duracao_us)))
    return ler


def espaco_livre(pasta):
    """Bytes livres no disco da pasta (ou da pasta-mae mais proxima que ja existe), ou None."""
    p = Path(pasta)
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def remuxar(plano, f, msg=None, prog=None, cancelar=None):
    """
    Monta o MKV com nome provisorio (.parcial.mkv) e faz a conferencia rapida (cabecalho).
    Devolve (arquivo_parcial, problemas, avisos_do_ffmpeg). Quem chama confere e renomeia (finalizar).
    """
    msg = msg or (lambda t: None)
    plano.pasta.mkdir(parents=True, exist_ok=True)
    livre = espaco_livre(plano.pasta)
    if livre is not None and plano.tamanho and livre < plano.tamanho * 1.02 + 200_000_000:
        raise RuntimeError("Pouco espaço em %s: precisa de uns %.1f GB, tem %.1f GB livres."
                           % (plano.pasta, plano.tamanho / 1e9, livre / 1e9))
    parcial = plano.pasta / (plano.nome + ".parcial.mkv")
    tmp = tempfile.mkdtemp(prefix="eternalremux_")
    avisos_ff = []
    try:
        cmd = comando(plano, f, tmp, parcial)
        msg("Montando %s (%s, %s)..." % (plano.saida.name, plano.origem, bd.formatar_tempo(
            plano.duracao_us * bd.TICKS // 1_000_000)))

        def ler(l, base=_progresso(plano.duracao_us, prog, 0.0, 1.0)):
            base(l)
            if not re.match(r"^[a-z_0-9]+=", l) and not any(r in l for r in _RUIDO):
                avisos_ff.append(l)
                if len(avisos_ff) <= 20:
                    msg("   FFmpeg: " + l)
        _rodar(cmd, ler, cancelar)
        if prog:
            prog(1.0)
        problemas = conferencia_rapida(plano, parcial, f)
        return parcial, problemas, avisos_ff
    except BaseException:
        try:
            os.remove(parcial)
        except OSError:
            pass
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def conferencia_rapida(plano, arquivo, f):
    """Mesmas faixas, mesmos codecs e duracao certa (le so o cabecalho do MKV)."""
    problemas = []
    try:
        s = sondar(arquivo, f)
    except Exception as e:
        return ["não consegui ler o MKV: %s" % e]
    fl = [x for x in s.get("streams", []) if x.get("codec_type") in ("video", "audio", "subtitle")]
    if len(fl) != len(plano.fluxos):
        problemas.append("o MKV tem %d faixas, eram %d" % (len(fl), len(plano.fluxos)))
    for a, b in zip(plano.fluxos, fl):
        esperado = a.codec if a.codec_saida == "copy" else a.codec_saida
        if b.get("codec_name") != esperado:
            problemas.append("faixa %s saiu como %s" % (a.rotulo(), b.get("codec_name")))
    dur = _num(s.get("format", {}).get("duration"), 0.0)
    esperada = plano.duracao_us / 1e6
    if esperada > 0 and abs(dur - esperada) > max(1.0, 0.002 * esperada):
        problemas.append("duração %.3f s, a playlist tem %.3f s" % (dur, esperada))
    if any(x.tipo == "video" for x in plano.fluxos):
        p = subprocess.run([f.ffprobe, "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                            "-show_entries", "packet=flags", "-of", "csv=p=0", str(arquivo)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           creationflags=CRIAR_SEM_JANELA)
        primeiro = p.stdout.decode("ascii", "replace").strip()
        if primeiro and "K" not in primeiro:
            plano.avisos.append("o vídeo do disco não começa num quadro-chave: os primeiros quadros podem "
                                "aparecer quebrados no player (estão assim no disco)")
    return problemas


def ler_streamhash(texto):
    """
    1.1.3: os MD5 (um por fluxo, na ordem) do que o formato `streamhash` do FFmpeg escreve. Ate o FFmpeg 9.0.x sao
    linhas "0,v,MD5=<hash>". A versao em desenvolvimento de nov/2026 (a dos pacotes "git", como o da gyan.dev)
    escreve um cabecalho com "#" e linhas "0,   <tamanho>, <hash>", sem o "MD5=". A 1.1.2 so lia o formato antigo:
    com esse FFmpeg nenhum MD5 era lido, e a conferencia dava "DIFERENTES (None / None)" em todas as faixas de um
    MKV perfeito.
    """
    hashes = []
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "," not in linha:
            continue
        ultimo = linha.rsplit(",", 1)[1].strip()
        if "=" in ultimo:                                     # "MD5=<hash>"
            ultimo = ultimo.split("=", 1)[1].strip()
        if re.fullmatch(r"[0-9a-fA-F]{32}", ultimo):
            hashes.append(ultimo.lower())
    return hashes


def _sem_md5(a, b):
    """O detalhe da conferencia quando o FFmpeg nao devolveu o MD5 de um lado: nao e "diferente", nao deu para ver."""
    return "não deu para conferir: o FFmpeg não devolveu o MD5 %s (veja a versão do FFmpeg no registro)" % (
        "de nenhum dos dois lados" if a is None and b is None else "do disco" if a is None else "do MKV")


def _hashes(entrada, mapas, codecs, f, extra, duracao_us, prog, cancelar, inicio, peso, base_us=0):
    fd, saida = tempfile.mkstemp(prefix="eternalremux_hash_", suffix=".txt")
    os.close(fd)
    cmd = [f.ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:1"]
    cmd += entrada
    for m in mapas:
        cmd += ["-map", m]
    for k, c in enumerate(codecs):
        cmd += ["-c:%d" % k, c]
    cmd += extra + ["-f", "streamhash", "-hash", "md5", saida]
    try:
        _rodar(cmd, _progresso(duracao_us, prog, inicio, peso, base_us), cancelar)
        with open(saida, "r", encoding="ascii", errors="replace") as fh:
            return ler_streamhash(fh.read())
    finally:
        try:
            os.remove(saida)
        except OSError:
            pass


def _codec_conferencia(fl):
    if fl.tipo == "video":
        return "rawvideo"                 # decodifica: compara a imagem de cada quadro
    if fl.codec_saida != "copy":
        return "pcm_s32le"                # PCM/FLAC: compara as amostras
    return "copy"                         # o resto: compara os bytes de cada pacote


def conferir(plano, arquivo, f, msg=None, prog=None, cancelar=None):
    """Disco x MKV, fluxo a fluxo. Devolve [(rotulo, ok, detalhe)]."""
    msg = msg or (lambda t: None)
    tmp = tempfile.mkdtemp(prefix="eternalremux_conf_")
    try:
        codecs = [_codec_conferencia(fl) for fl in plano.fluxos]
        msg("Conferindo: lendo o disco de novo (vídeo decodificado quadro a quadro)...")
        h1 = _hashes(entrada_ffmpeg(plano, tmp), ["0:%d" % fl.idx for fl in plano.fluxos], codecs, f,
                     _modo_fps(f), plano.duracao_us, prog, cancelar, 0.0, 0.5)
        msg("Conferindo: lendo o MKV...")
        h2 = _hashes(["-i", str(arquivo)], ["0:%d" % k for k in range(len(plano.fluxos))], codecs, f,
                     _modo_fps(f), plano.duracao_us, prog, cancelar, 0.5, 0.5)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    res = []
    for k, fl in enumerate(plano.fluxos):
        a = h1[k] if k < len(h1) else None
        b = h2[k] if k < len(h2) else None
        como = {"rawvideo": "quadros", "pcm_s32le": "amostras", "copy": "bytes"}[codecs[k]]
        res.append((fl.rotulo(), a is not None and a == b, "%s: %s" % (
            como, "idênticos" if a == b and a else _sem_md5(a, b) if a is None or b is None else
            "DIFERENTES (%s / %s)" % (a, b))))
    return res


def finalizar(plano, parcial, ok):
    """Renomeia o .parcial.mkv: nome final se conferido, senao _NAO_CONFERIDO."""
    destino = plano.saida if ok else plano.pasta / (plano.nome + "_NAO_CONFERIDO.mkv")
    if destino.exists():
        destino.unlink()
    os.replace(parcial, destino)
    return destino


# ----------------------------------------------------------------- um MKV por capitulo
#
# Cada capitulo vira um MKV, cortado SEM recodificar. Regras (nenhum quadro e nenhuma amostra se perdem):
#   * o capitulo comeca no quadro-chave da marca de capitulo (o ultimo com horario <= marca), como um player
#     pula de capitulo; o arquivo do capitulo anterior termina exatamente ali;
#   * GOP aberto (MPEG-2 de DVD, comum): os 1-2 quadros que aparecem logo antes do quadro-chave dependem dele.
#     Eles ficam no capitulo anterior, junto com uma copia do quadro-chave (a unica coisa repetida: 1 quadro);
#   * audio PCM/FLAC e cortado na amostra exata do quadro-chave; audio comprimido e legendas, no pacote (cada
#     pacote vai para um arquivo so, pelo horario dele);
#   * a conferencia nao confia no corte: decodifica o clipe INTEIRO do disco e confere que cada capitulo tem
#     exatamente os quadros (e pacotes) daquele trecho, na ordem, iguais.
@dataclass
class Fronteira:
    """Quadro-chave onde um capitulo comeca (horarios em segundos, no relogio do clipe)."""
    t: float                    # horario de exibicao do quadro-chave: o capitulo comeca aqui
    dts: float                  # horario de decodificacao dele
    pos: int                    # byte do pacote dele no .m2ts (inicio do pacote de 192 bytes)
    fim_lideres: float = None   # GOP aberto: dts do ultimo quadro que aparece antes do quadro-chave
    ini_bytes: int = 0          # de onde ler para pegar tambem o audio/legenda com horario >= t


@dataclass
class Corte:
    """Um MKV feito de um trecho continuo de um clipe: [ini.t, fim.t)."""
    numero: int
    total: int
    nome: str
    pasta: Path
    clipe: str
    url: str                    # o trecho do .m2ts que o FFmpeg le (subfile)
    url_clipe: str              # o clipe inteiro (para a conferencia)
    ini: Fronteira = None       # None = desde o comeco do clipe
    fim: Fronteira = None       # None = ate o fim do clipe
    fluxos: list = field(default_factory=list)
    origem_s: float = 0.0       # horario do clipe que vira 0 no MKV
    duracao_us: int = 0
    titulo: str = ""
    fonte: str = ""
    origem: str = ""            # "00000.mpls, capítulo 3 de 18"
    na_playlist: str = ""       # "0:12:34 a 0:17:30"
    avisos: list = field(default_factory=list)
    tamanho: int = 0
    capitulos_us: list = field(default_factory=list)     # o MKV de um capitulo nao tem capitulos
    itens: list = field(default_factory=list)
    clipe_ini_s: float = 0.0    # comeco e fim do clipe (para o progresso da conferencia)
    clipe_fim_s: float = 0.0

    @property
    def saida(self):
        return self.pasta / (self.nome + ".mkv")


def segmentos_por_capitulo(pl):
    """[(k, inicio, fim, [(indice_do_item, entrada, saida), ...])] em ticks: os pedacos de cada capitulo."""
    caps = pl.capitulos()
    if not caps:
        caps = [0]
    limites = caps + [pl.duracao]
    segs = []
    for k in range(len(caps)):
        a, b = limites[k], limites[k + 1]
        if b <= a:
            continue
        pedacos = []
        for i, it in enumerate(pl.itens):
            t0 = pl.inicio_do_item(i)
            t1 = t0 + it.duracao
            lo, hi = max(a, t0), min(b, t1)
            if hi > lo:
                pedacos.append((i, it.entrada + (lo - t0), it.entrada + (hi - t0)))
        segs.append((k, a, b, pedacos))
    return segs


def _fronteira(ind, t, v_idx, outros_idx, depois=False):
    """
    O quadro-chave de um capitulo que comeca em t (o ultimo com horario <= t, como o player). depois=True: o
    primeiro com horario >= t (fim de um trecho sem capitulo seguinte: assim nada antes de t fica de fora).
    Tudo pelo indice do clipe (sem ler o arquivo de novo).
    """
    k = _chave_perto(ind, v_idx, t, depois)
    if k is None:
        return None
    v = ind.fluxos[v_idx]
    T, D, pos = v["pts"][k], v["dts"][k], v["pos"][k]
    lideres = []                                         # GOP aberto: vem depois na decodificacao, aparece antes
    for i in range(k + 1, min(k + 64, len(v["pts"]))):
        if v["chave"][i]:
            break
        if v["pts"][i] < T - 1e-6:
            lideres.append(v["dts"][i])
    primeiro = pos
    for idx in outros_idx:                               # audio/legenda com horario >= T que venha antes no arquivo
        p = ind.primeiro_depois(idx, T - 1e-5)
        if p is not None and p < primeiro:
            primeiro = p
    # (comecar no proprio quadro-chave e seguro: o FFmpeg acha a tabela do .m2ts mais adiante e volta)
    return Fronteira(T, D, pos - pos % 192, max(lideres) if lideres else None, primeiro - primeiro % 192)


def _fim_em_bytes(ind, fim, v_idx):
    """Ate onde ler o .m2ts para ter tudo antes de `fim` (com folga: o que passar e descartado pelo corte)."""
    v = ind.fluxos[v_idx]
    j = bisect_left(v["dts"], fim.t + 3.0)
    if j >= len(v["pos"]):
        return None
    pos = v["pos"][j]
    return pos - pos % 192


def _fluxos_do_clipe(sonda, faixas, op, avisos):
    escolhidos = _escolher_fluxos(sonda, faixas, op, avisos)
    if not escolhidos:
        raise RuntimeError("Nenhuma faixa de vídeo, áudio ou legenda que dê para ler. Se a ISO foi copiada de um "
                           "disco comprado sem tirar a proteção (AACS), os vídeos estão criptografados.")
    return escolhidos, _montar_fluxos(escolhidos, faixas, op, avisos)


def planejar_capitulos(disco, pl, pasta, nome_base=None, op=None, f=None, msg=None, prog=None, cancelar=None):
    """
    Um trabalho por capitulo da playlist: Corte (capitulo dentro de um clipe so) ou Plano (capitulo que
    atravessa clipes: montado pelo concat, como uma playlist pequena). Playlist sem capitulos: um Plano normal.
    """
    op = op or Opcoes()
    f = f or achar_ferramentas()
    msg = msg or (lambda t: None)
    nome_base = nome_base or "%s - %s" % (disco.nome, pl.nome)
    segs = segmentos_por_capitulo(pl)
    if len(segs) <= 1:
        return [planejar(disco, pl, pasta, nome_base, op, f, msg, prog, cancelar)]
    nomes, caminhos = _clipes_da_playlist(disco, pl, op.angulo)
    largura = max(2, len(str(len(segs))))
    sondas, fronteiras, trabalhos, avisos_gerais = {}, {}, [], []
    clipes_unicos = list(dict.fromkeys(nomes))
    msg("Playlist %s: %d capítulos. Procurando os quadros-chave..." % (pl.nome, len(segs)))

    def dados_do_item(i):
        n, c = nomes[i], caminhos[i]
        if n not in sondas:
            sonda = _sondar_clipe(c, f)
            av = []
            escolhidos, fluxos = _fluxos_do_clipe(sonda, list(pl.itens[i].faixas), op, av)
            fmt = sonda.get("format", {})
            ini_s = _num(fmt.get("start_time"))
            sondas[n] = dict(sonda=sonda, fluxos=fluxos, avisos=av, ini=ini_s, fim=ini_s + _num(fmt.get("duration")),
                             v=next((fl.idx for fl in fluxos if fl.tipo == "video"), None),
                             outros={fl.idx for fl in fluxos if fl.tipo != "video"},
                             tamanho=disco.tamanho_clipe(n), indice=None)
            for a in av:
                if a not in avisos_gerais:
                    avisos_gerais.append(a)
        return sondas[n]

    def indice(i):
        d = dados_do_item(i)
        if d["indice"] is None:
            n = nomes[i]
            k = clipes_unicos.index(n)

            def p(x):
                if prog:
                    prog((k + x) / len(clipes_unicos), "lendo %s.m2ts" % n)
            d["indice"] = indice_do_clipe(caminhos[i], f, msg, p, cancelar, d["tamanho"], "%s.m2ts" % n)
            _sem_quebras(d["indice"], "%s.m2ts" % n)
        else:
            _lembrar_indice(caminhos[i], d["indice"])
        return d["indice"]

    def fronteira(i, t, depois=False):
        chave = (nomes[i], round(t, 6), depois)
        if chave not in fronteiras:
            d = dados_do_item(i)
            fr = _fronteira(indice(i), t, d["v"], d["outros"], depois) if d["v"] is not None else None
            if fr is None and not depois:
                raise RuntimeError("Não achei o quadro-chave do capítulo em %.3f s de %s.m2ts" % (t, nomes[i]))
            fronteiras[chave] = fr
        return fronteiras[chave]

    for k, a, b, pedacos in segs:
        nome = nome_de_arquivo("%s - %0*d" % (nome_base, largura, k + 1))
        rotulo = "%s.mpls, capítulo %d de %d" % (pl.nome, k + 1, len(segs))
        faixa_txt = "%s a %s" % (bd.formatar_tempo(a), bd.formatar_tempo(b))
        if len(pedacos) != 1:
            for i, e, s_ in pedacos:                     # os pedacos que cortam um clipe: le o clipe antes (indice)
                d = dados_do_item(i)
                if e / bd.TICKS - d["ini"] > FOLGA_CORTE_S or d["fim"] - s_ / bd.TICKS > FOLGA_CORTE_S:
                    indice(i)
            itens = [bd.Item(clipe=pl.itens[i].clipe, codec_id=pl.itens[i].codec_id, entrada=e, saida=s_,
                             conexao=pl.itens[i].conexao, stc=pl.itens[i].stc, angulos=list(pl.itens[i].angulos),
                             faixas=list(pl.itens[i].faixas)) for i, e, s_ in pedacos]
            sub = bd.Playlist(pl.nome, pl.caminho, pl.versao, pl.tipo_reproducao, itens, [])
            plano = planejar(disco, sub, pasta, nome, op, f, msg, None, cancelar)
            plano.origem = rotulo
            plano.avisos.append("este capítulo passa por %d clipes: montado como uma playlist" % len(pedacos))
            trabalhos.append(plano)
            continue
        i, e, s_ = pedacos[0]
        it = pl.itens[i]
        d = dados_do_item(i)
        e_s, s_s = e / bd.TICKS, s_ / bd.TICKS
        if e == it.entrada and e_s - d["ini"] <= FOLGA_CORTE_S:
            ini = None                                   # desde o comeco do clipe
        else:
            ini = fronteira(i, e_s)
        if s_ == it.saida:
            fim = None if d["fim"] - s_s <= FOLGA_CORTE_S else fronteira(i, s_s, depois=True)
        else:
            fim = fronteira(i, s_s)
        if ini is not None and fim is not None and fim.t <= ini.t:
            avisos_gerais.append("o capítulo %d é mais curto que o espaço entre dois quadros-chave: ficou junto "
                                 "do capítulo seguinte" % (k + 1))
            continue
        fim_bytes = _fim_em_bytes(indice(i), fim, d["v"]) if fim is not None else None
        url = _url_trecho(caminhos[i], ini.ini_bytes if ini else 0, fim_bytes)
        origem_s = ini.t if ini else d["ini"]
        fim_s = fim.t if fim else d["fim"]
        c = Corte(k + 1, len(segs), nome, Path(pasta), nomes[i], url, caminhos[i], ini, fim,
                  [Fluxo(**vars(fl)) for fl in d["fluxos"]], origem_s, int(round((fim_s - origem_s) * 1e6)),
                  titulo=(disco.titulo or disco.nome), fonte=disco.nome, origem=rotulo, na_playlist=faixa_txt,
                  avisos=list(d["avisos"]))
        clipe_dur = max(1e-3, d["fim"] - d["ini"])
        c.tamanho = int(d["tamanho"] * min(1.0, (fim_s - origem_s) / clipe_dur)) + 1
        c.clipe_ini_s, c.clipe_fim_s = d["ini"], d["fim"]
        if ini is not None and abs(ini.t - e_s) > 0.002:
            c.avisos.append("capítulo %d: a marca está em %.3f s do clipe e o quadro-chave dela em %.3f s (o "
                            "capítulo começa no quadro-chave, como no player)" % (k + 1, e_s - d["ini"],
                                                                                 ini.t - d["ini"]))
        msg("   capítulo %0*d: %s, de %s a %s do %s.m2ts" % (
            largura, k + 1, faixa_txt, bd.formatar_tempo(int(round((origem_s - d["ini"]) * bd.TICKS)), 3),
            bd.formatar_tempo(int(round((fim_s - d["ini"]) * bd.TICKS)), 3), nomes[i]))
        trabalhos.append(c)
    for t in trabalhos:
        for a in avisos_gerais:
            if a not in t.avisos:
                t.avisos.append(a)
    return trabalhos


def _filtros_corte(c):
    """Por faixa do MKV: ("bsf", filtro de pacotes) ou ("af", filtro de audio) ou None."""
    eps, eps_a = 1e-4, 1e-5
    res = []
    for fl in c.fluxos:
        partes = []
        if fl.tipo == "video":
            if c.ini:
                partes += ["lt(dts*tb\\,%.6f)" % (c.ini.dts - eps), "lt(pts*tb\\,%.6f)" % (c.ini.t - eps)]
            if c.fim:
                lim = (c.fim.fim_lideres + eps) if c.fim.fim_lideres is not None else (c.fim.dts - eps)
                partes.append("gt(dts*tb\\,%.6f)" % lim)
            res.append(("bsf", "noise=drop=" + "+".join(partes)) if partes else None)
        elif fl.codec_saida != "copy":                   # PCM/FLAC: corta na amostra
            args = (["start=%.6f" % c.ini.t] if c.ini else []) + (["end=%.6f" % c.fim.t] if c.fim else [])
            res.append(("af", "atrim=" + ":".join(args)) if args else None)
        else:                                            # audio comprimido e legendas: pacote inteiro
            if c.ini:
                partes.append("lt(pts*tb\\,%.6f)" % (c.ini.t - eps_a))
            if c.fim:
                partes.append("gte(pts*tb\\,%.6f)" % (c.fim.t - eps_a))
            res.append(("bsf", "noise=drop=" + "+".join(partes)) if partes else None)
    return res


def comando_corte(c, f, saida):
    cmd = [f.ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "warning", "-nostats", "-progress", "pipe:1",
           "-copyts", "-probesize", str(SONDA_BYTES), "-analyzeduration", str(SONDA_US), "-i", c.url]
    for fl in c.fluxos:
        cmd += ["-map", "0:%d" % fl.idx]
    cmd += ["-map_metadata", "-1", "-map_chapters", "-1"]
    for k, (fl, filtro) in enumerate(zip(c.fluxos, _filtros_corte(c))):
        cmd += ["-c:%d" % k, fl.codec_saida]
        if fl.codec_saida == "flac":
            cmd += ["-compression_level:%d" % k, "8"]
        if filtro and filtro[0] == "bsf":
            cmd += ["-bsf:%d" % k, filtro[1]]
        elif filtro:
            cmd += ["-filter:%d" % k, filtro[1]]
        cmd += ["-metadata:s:%d" % k, "language=" + (fl.idioma or "und")]
        if fl.titulo:
            cmd += ["-metadata:s:%d" % k, "title=" + fl.titulo]
        cmd += ["-disposition:%d" % k, "default" if fl.padrao else "0"]
    cmd += ["-output_ts_offset", "%.6f" % -c.origem_s, "-avoid_negative_ts", "disabled",
            "-default_mode", "passthrough", "-copyinkf", "-max_muxing_queue_size", "8192",
            "-metadata", "title=" + c.titulo,
            "-metadata", "ETERNALREMUX_FONTE=" + c.fonte,
            "-metadata", "ETERNALREMUX_ORIGEM=" + c.origem,
            "-metadata", "ETERNALREMUX_INICIO=%.6f" % c.origem_s,
            "-metadata", "ETERNALREMUX_VERSAO=" + VERSAO,
            str(saida)]
    return cmd


def remuxar_corte(c, f, msg=None, prog=None, cancelar=None):
    """Monta o MKV de um capitulo (nome provisorio .parcial.mkv). Devolve (parcial, problemas, avisos_ffmpeg)."""
    msg = msg or (lambda t: None)
    c.pasta.mkdir(parents=True, exist_ok=True)
    parcial = c.pasta / (c.nome + ".parcial.mkv")
    avisos_ff = []
    msg("Montando %s (%s, %s)..." % (c.saida.name, c.origem, c.na_playlist))

    def ler(l, base=_progresso(c.duracao_us, prog, 0.0, 1.0)):
        base(l)
        if not re.match(r"^[a-z_0-9]+=", l) and not any(r in l for r in _RUIDO):
            avisos_ff.append(l)
            if len(avisos_ff) <= 10:
                msg("   FFmpeg: " + l)
    try:
        _rodar(comando_corte(c, f, parcial), ler, cancelar)
        return parcial, conferencia_rapida(c, parcial, f), avisos_ff
    except BaseException:
        try:
            os.remove(parcial)
        except OSError:
            pass
        raise


def _framemd5(entrada, mapas, codecs, f, prog=None, cancelar=None, duracao_us=0, inicio=0.0, peso=1.0, base_us=0):
    """{indice_de_saida: [(horario_s, md5)]} de cada quadro (video decodificado) ou pacote (o resto)."""
    fd, saida = tempfile.mkstemp(prefix="eternalremux_quadros_", suffix=".txt")
    os.close(fd)
    cmd = [f.ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:1"]
    cmd += entrada
    for m in mapas:
        cmd += ["-map", m]
    for k, cod in enumerate(codecs):
        cmd += ["-c:%d" % k, cod]
        if cod == "rawvideo":
            cmd += ["-enc_time_base:%d" % k, _base_do_arquivo(f)]
    cmd += _modo_fps(f) + ["-f", "framemd5", saida]
    try:
        _rodar(cmd, _progresso(duracao_us, prog, inicio, peso, base_us), cancelar)
        bases, res = {}, {k: [] for k in range(len(codecs))}
        with open(saida, "r", encoding="ascii", errors="replace") as fh:
            for linha in fh:
                if linha.startswith("#tb "):
                    m = re.match(r"#tb (\d+): (\d+)/(\d+)", linha)
                    if m:
                        bases[int(m.group(1))] = Fraction(int(m.group(2)), int(m.group(3)))
                    continue
                if linha.startswith("#") or not linha.strip():
                    continue
                c = [x.strip() for x in linha.split(",")]
                if len(c) < 6:
                    continue
                k = int(c[0])
                res.setdefault(k, []).append((float(int(c[2]) * bases.get(k, Fraction(1, 1000))), c[5]))
        return res
    finally:
        try:
            os.remove(saida)
        except OSError:
            pass


def _conferir_trecho(origem, obtido, ini_t, fim_t, desloc, extra_permitido, nome):
    """Os quadros/pacotes do MKV (obtido) sao exatamente os do disco (origem) entre ini_t e fim_t?"""
    tol, eps = 0.0011, 1e-5
    esperado = [x for x in origem if (ini_t is None or x[0] >= ini_t - eps) and (fim_t is None or x[0] < fim_t - eps)]
    tem = [(p + desloc, h) for p, h in obtido]
    sobra = []
    if fim_t is not None:
        sobra = [x for x in tem if x[0] >= fim_t - tol]
        tem = [x for x in tem if x[0] < fim_t - tol]
    ok = [h for _, h in tem] == [h for _, h in esperado]
    det = "%d %s idênticos" % (len(esperado), nome)
    if not ok:
        iguais = next((i for i, (a, b) in enumerate(zip(tem, esperado)) if a[1] != b[1]), min(len(tem), len(esperado)))
        det = "DIFERENTES: o disco tem %d %s nesse trecho, o MKV %d; o 1º diferente é o nº %d" % (
            len(esperado), nome, len(tem), iguais + 1)
    elif sobra:
        bate = extra_permitido and len(sobra) == 1 and any(abs(x[0] - sobra[0][0]) < tol and x[1] == sobra[0][1]
                                                          for x in origem)
        if bate:
            det += " + 1 cópia do quadro-chave do capítulo seguinte (GOP aberto)"
        else:
            ok = False
            det = "DIFERENTES: o MKV tem %d %s a mais depois do fim do trecho" % (len(sobra), nome)
    return ok, det


def conferir_cortes(cortes, arquivos, f, msg=None, prog=None, cancelar=None):
    """
    Confere os capitulos de UM clipe: decodifica o clipe inteiro do disco uma vez e confere, em cada MKV, que
    estao exatamente os quadros (e os pacotes de audio comprimido e de legenda) do trecho dele, na ordem. PCM e
    FLAC: as amostras do trecho, decodificadas dos dois lados. Devolve {numero: [(rotulo, ok, detalhe)]}.
    """
    msg = msg or (lambda t: None)
    c0 = cortes[0]
    lista_idx = [k for k, fl in enumerate(c0.fluxos) if fl.tipo == "video" or fl.codec_saida == "copy"]
    codecs = ["rawvideo" if c0.fluxos[k].tipo == "video" else "copy" for k in lista_idx]
    dur_total = sum(c.duracao_us for c in cortes)
    peso_origem = 0.5
    clipe_us = int(max(1.0, c0.clipe_fim_s - c0.clipe_ini_s) * 1e6) if c0.clipe_fim_s else dur_total
    msg("Conferindo: decodificando o clipe %s.m2ts inteiro (quadro a quadro)..." % c0.clipe)
    origem = _framemd5(["-copyts", "-i", c0.url_clipe], ["0:%d" % c0.fluxos[k].idx for k in lista_idx], codecs, f,
                       prog, cancelar, clipe_us, 0.0, peso_origem, int(c0.clipe_ini_s * 1e6)) if lista_idx else {}
    msg("Conferindo os %d capítulos..." % len(cortes))
    res = {}
    feito = 0
    for c, arq in zip(cortes, arquivos):
        if cancelar is not None and cancelar.is_set():
            raise Cancelado()
        base = peso_origem + (1 - peso_origem) * feito / max(1, dur_total)
        peso = (1 - peso_origem) * c.duracao_us / max(1, dur_total)
        feito += c.duracao_us
        obtido = _framemd5(["-copyts", "-i", str(arq)], ["0:%d" % k for k in lista_idx], codecs, f,
                           prog, cancelar, c.duracao_us, base, peso * 0.8) if lista_idx else {}
        linhas = []
        for j, k in enumerate(lista_idx):
            fl = c.fluxos[k]
            ok, det = _conferir_trecho(origem.get(j, []), obtido.get(j, []), c.ini.t if c.ini else None,
                                       c.fim.t if c.fim else None, c.origem_s,
                                       fl.tipo == "video" and c.fim is not None and c.fim.fim_lideres is not None,
                                       "quadros" if fl.tipo == "video" else "pacotes")
            linhas.append((fl.rotulo(), ok, det))
        convertidos = [k for k, fl in enumerate(c.fluxos) if fl.tipo == "audio" and fl.codec_saida != "copy"]
        if convertidos:
            filtros = _filtros_corte(c)
            ent = ["-copyts", "-i", c.url]
            cmd_extra = []
            for n_saida, k in enumerate(convertidos):
                if filtros[k]:
                    cmd_extra += ["-filter:%d" % n_saida, filtros[k][1]]
            h1 = _hashes(ent, ["0:%d" % c.fluxos[k].idx for k in convertidos], ["pcm_s32le"] * len(convertidos), f,
                         cmd_extra, c.duracao_us, prog, cancelar, base + peso * 0.8, peso * 0.1,
                         int(c.origem_s * 1e6))
            h2 = _hashes(["-i", str(arq)], ["0:%d" % k for k in convertidos], ["pcm_s32le"] * len(convertidos), f,
                         [], c.duracao_us, prog, cancelar, base + peso * 0.9, peso * 0.1)
            for n_saida, k in enumerate(convertidos):
                a = h1[n_saida] if n_saida < len(h1) else None
                b = h2[n_saida] if n_saida < len(h2) else None
                linhas.insert(k, (c.fluxos[k].rotulo(), bool(a) and a == b,
                                  "amostras: %s" % ("idênticas" if a and a == b else _sem_md5(a, b)
                                                    if a is None or b is None else "DIFERENTES (%s / %s)" % (a, b))))
        res[c.numero] = linhas
    return res


# ----------------------------------------------------------------- relatorio
def linhas_do_plano(plano):
    if isinstance(plano, Corte):
        c = plano
        l = ["Arquivo: %s" % c.saida.name,
             "Origem: %s — na playlist de %s; %s.m2ts de %s a %s" % (
                 c.origem, c.na_playlist, c.clipe, bd.formatar_tempo(int(round(c.origem_s * bd.TICKS)), 3),
                 bd.formatar_tempo(int(round((c.origem_s + c.duracao_us / 1e6) * bd.TICKS)), 3))]
    else:
        l = ["Arquivo: %s" % plano.saida.name,
             "Origem: %s (%s, %d clipe%s: %s)" % (plano.origem, bd.formatar_tempo(
                 plano.duracao_us * bd.TICKS // 1_000_000, 3), len(plano.itens), "" if len(plano.itens) == 1 else "s",
                 ", ".join(it.clipe for it in plano.itens)),
             "Capítulos: %d" % len(plano.capitulos_us)]
    for k, fl in enumerate(plano.fluxos):
        l.append("  %d. %s%s" % (k + 1, fl.rotulo(), "  [padrão]" if fl.padrao else ""))
    for a in plano.avisos:
        l.append("  aviso: " + a)
    return l


class Relatorio:
    """Texto que vai junto dos MKV (documentacao do que foi feito, para o acervo)."""

    def __init__(self, pasta, nome, f, origem):
        self.caminho = Path(pasta) / nome_de_arquivo("%s - EternalRemux.txt" % nome)
        self.linhas = ["EternalRemux %s — %s" % (VERSAO, datetime.datetime.now().strftime("%d/%m/%Y %H:%M")),
                       "FFmpeg: %s" % versao_texto(f), "Origem: %s" % origem, ""]

    def add(self, *linhas):
        self.linhas += list(linhas)

    def salvar(self):
        try:
            Path(self.caminho).parent.mkdir(parents=True, exist_ok=True)
            Path(self.caminho).write_text("\n".join(self.linhas) + "\n", encoding="utf-8")
        except OSError:
            pass


# ----------------------------------------------------------------- trabalho completo (CLI e janela usam)
def _registrar(relatorio, trabalho, final, problemas, avisos_ff, conf, op, msg):
    for pr in problemas:
        msg("   PROBLEMA: " + pr)
    for rot, bom, det in conf:
        msg("   %s %s — %s" % ("OK " if bom else "ERRO", rot, det))
    ok = final is not None and final.name == trabalho.saida.name
    msg(("Pronto: %s" if ok else "Terminou com problemas: %s") % final)
    if relatorio is not None:
        relatorio.add(*linhas_do_plano(trabalho))
        relatorio.add(*["  PROBLEMA: " + x for x in problemas])
        relatorio.add(*["  FFmpeg: " + x for x in avisos_ff[:20]])
        if op.conferir:
            relatorio.add(*["  conferência: %s — %s — %s" % ("OK" if b else "FALHOU", r, d) for r, b, d in conf])
        else:
            relatorio.add("  conferência desligada")
        relatorio.add("  Resultado: %s" % final.name, "")
        relatorio.salvar()


def _executar_plano(plano, op, f, msg, prog, cancelar, relatorio):
    """Um MKV pelo concat (playlist, clipe inteiro ou capitulo que atravessa clipes)."""
    for a in plano.avisos:
        msg("   aviso: " + a)
    peso_m = 0.4 if op.conferir else 1.0
    parcial, problemas, avisos_ff = remuxar(plano, f, msg, lambda x: prog(x * peso_m, "montando"), cancelar)
    conf = []
    if op.conferir:
        try:
            conf = conferir(plano, parcial, f, msg, lambda x: prog(peso_m + x * (1 - peso_m), "conferindo"), cancelar)
        except Cancelado:
            final = finalizar(plano, parcial, False)
            msg("Cancelado durante a conferência: %s ficou com _NAO_CONFERIDO no nome." % final.name)
            raise
    ok = not problemas and all(c[1] for c in conf)
    final = finalizar(plano, parcial, ok)
    _registrar(relatorio, plano, final, problemas, avisos_ff, conf, op, msg)
    return [(plano, final, ok, conf, "")]


def _executar_cortes(cortes, op, f, msg, prog, cancelar, relatorio):
    """Os capitulos de um mesmo clipe: monta todos e depois confere todos contra o clipe inteiro."""
    vistos = set()
    for c in cortes:
        for a in c.avisos:
            if a not in vistos:
                vistos.add(a)
                msg("   aviso: " + a)
    peso_m = 0.5 if op.conferir else 1.0
    total = max(1, sum(c.duracao_us for c in cortes))
    precisa = sum(c.tamanho for c in cortes)
    livre = espaco_livre(cortes[0].pasta)
    if livre is not None and precisa and livre < precisa * 1.02 + 200_000_000:
        raise RuntimeError("Pouco espaço em %s: os %d capítulos precisam de uns %.1f GB, tem %.1f GB livres."
                           % (cortes[0].pasta, len(cortes), precisa / 1e9, livre / 1e9))
    feitos, feito = [], 0
    try:
        for c in cortes:
            if cancelar is not None and cancelar.is_set():
                raise Cancelado()
            parcial, problemas, avisos_ff = remuxar_corte(
                c, f, msg, lambda x, b=feito, d=c.duracao_us: prog(peso_m * (b + x * d) / total, "montando"), cancelar)
            feitos.append((c, parcial, problemas, avisos_ff))
            feito += c.duracao_us
        conf = {}
        if op.conferir:
            conf = conferir_cortes([x[0] for x in feitos], [x[1] for x in feitos], f, msg,
                                   lambda x: prog(peso_m + x * (1 - peso_m), "conferindo"), cancelar)
    except BaseException:
        for c, parcial, _p, _a in feitos:                 # o que ja foi montado fica, mas marcado
            try:
                finalizar(c, parcial, False)
            except OSError:
                pass
        if feitos:
            msg("Parou no meio: %d capítulo(s) já montados ficaram com _NAO_CONFERIDO no nome." % len(feitos))
        raise
    res = []
    for c, parcial, problemas, avisos_ff in feitos:
        linhas = conf.get(c.numero, [])
        ok = not problemas and (not op.conferir or (linhas and all(x[1] for x in linhas)))
        final = finalizar(c, parcial, ok)
        _registrar(relatorio, c, final, problemas, avisos_ff, linhas, op, msg)
        res.append((c, final, ok, linhas, ""))
    return res


def executar(disco, origens, pasta, op, f, msg, prog=None, cancelar=None, relatorio=None, nomes=None):
    """
    Monta (e confere) cada origem: Playlist (um MKV, ou um por capitulo com op.por_capitulo) ou nome de clipe.
    prog(fracao_total, texto). Se uma origem der erro, registra e segue para a proxima. Cancelar para tudo (o que
    ja estava montado e nao foi conferido fica com _NAO_CONFERIDO no nome).
    Devolve lista de (Plano/Corte ou None, caminho_final ou None, ok, conferencia, erro) — um por arquivo.
    """
    resultados = []
    n = len(origens)
    for i, origem in enumerate(origens):
        if cancelar is not None and cancelar.is_set():
            raise Cancelado()

        def p(x, txt="", i=i):
            if prog:
                prog((i + max(0.0, min(1.0, x))) / n, txt)
        rotulo = ("%s.mpls" % origem.nome) if isinstance(origem, bd.Playlist) else ("%s.m2ts" % origem)
        nome = (nomes or {}).get(getattr(origem, "nome", origem))
        # a 1a parte da barra e a leitura do clipe para achar os quadros-chave (quando precisa); o resto, montar e
        # conferir. A leitura leva mais ou menos o tempo de copiar o clipe.
        leitura = {"usada": False}
        peso_leitura = 0.15

        def pl(x, txt="lendo o disco"):
            leitura["usada"] = True
            p(peso_leitura * x, txt)
        try:
            if op.por_capitulo and isinstance(origem, bd.Playlist):
                trabalhos = planejar_capitulos(disco, origem, pasta, nome, op, f, msg, pl, cancelar)
                if len(trabalhos) > 1:
                    msg("%s: %d capítulos → %d arquivos" % (rotulo, len(trabalhos), len(trabalhos)))
            else:
                trabalhos = [planejar(disco, origem, pasta, nome, op, f, msg, pl, cancelar)]
            ini_resto = peso_leitura if leitura["usada"] else 0.0
            grupos = []
            for t in trabalhos:
                if isinstance(t, Corte) and grupos and isinstance(grupos[-1][0], Corte) and \
                        grupos[-1][0].clipe == t.clipe:
                    grupos[-1].append(t)
                else:
                    grupos.append([t])
            total = max(1, sum(max(1, t.duracao_us) for t in trabalhos))
            feito = 0
            for g in grupos:
                dur = sum(max(1, t.duracao_us) for t in g)

                def pg(x, txt, b=feito, d=dur):
                    p(ini_resto + (1.0 - ini_resto) * (b + x * d) / total, txt)
                if isinstance(g[0], Corte):
                    resultados += _executar_cortes(g, op, f, msg, pg, cancelar, relatorio)
                else:
                    resultados += _executar_plano(g[0], op, f, msg, pg, cancelar, relatorio)
                feito += dur
        except Cancelado:
            raise
        except Exception as e:
            msg("ERRO em %s: %s" % (rotulo, e))
            if relatorio is not None:
                relatorio.add("Origem: %s" % rotulo, "  ERRO: %s" % e, "")
                relatorio.salvar()
            resultados.append((None, None, False, [], "%s: %s" % (rotulo, e)))
        p(1.0, "pronto")
    return resultados


# ----------------------------------------------------------------- linha de comando
def tabela(disco, analise):
    linhas = []
    for a in analise:
        pl = a.playlist
        linhas.append("%s %s  %s  %2d clipe(s)  %2d cap.  %s%s" % (
            "*" if a.recomendada else " ", pl.nome, bd.formatar_tempo(pl.duracao), len(pl.itens),
            len(pl.capitulos()), pl.resumo_faixas(), ("   (%s)" % a.nota) if a.nota else ""))
    return linhas


def principal(argv=None):
    ap = argparse.ArgumentParser(prog="EternalRemux", description="Blu-ray (ISO ou pasta) -> MKV sem perdas")
    ap.add_argument("disco", help="arquivo .iso, pasta do disco ou unidade (ex.: E:\\)")
    ap.add_argument("--listar", action="store_true", help="só mostra as playlists")
    ap.add_argument("--saida", help="pasta dos MKV (padrão: ao lado da ISO)")
    ap.add_argument("--playlists", help="ex.: 00001,00003 (padrão: as recomendadas *)")
    ap.add_argument("--capitulos", action="store_true", help="um MKV por capítulo (cada videoclipe separado)")
    ap.add_argument("--clipes", action="store_true", help="um MKV por .m2ts em vez de por playlist")
    ap.add_argument("--flac", action="store_true", help="LPCM -> FLAC (sem perdas, menor)")
    ap.add_argument("--sem-conferir", action="store_true", help="não compara disco x MKV no fim")
    ap.add_argument("--sem-md5", action="store_true", help="não confere o MD5 da ISO")
    ap.add_argument("--sem-nucleo-ac3", action="store_true", help="tira o núcleo AC-3 que vem com o TrueHD")
    ap.add_argument("--todas-as-faixas", action="store_true",
                    help="também as faixas do .m2ts que a playlist não lista")
    ap.add_argument("--angulo", type=int, default=1, help="ângulo, em playlists com vários (padrão 1)")
    ap.add_argument("--minimo", type=float, default=30.0, help="segundos para uma playlist não ser 'curta'")
    a = ap.parse_args(argv)
    f = achar_ferramentas()
    problema = conferir_ffmpeg(f)
    if problema and not a.listar:
        print(problema)
        return 2
    caminho = Path(a.disco)
    eh_iso = caminho.is_file()
    md5_texto = ""
    if eh_iso and not a.sem_md5 and not a.listar:
        esperado, arq = bd.md5_esperado(caminho)
        if esperado:
            print("Conferindo o MD5 da ISO com %s..." % arq.name)
            atual = bd.calcular_md5(caminho, lambda x: print("\r  %3d%%" % (x * 100), end="", flush=True))
            print()
            if atual != esperado:
                print("MD5 DIFERENTE: a ISO está corrompida ou não é a mesma do .md5.\n  esperado %s\n  "
                      "calculado %s\nUse --sem-md5 para seguir mesmo assim." % (esperado, atual))
                return 3
            print("MD5 confere: %s" % atual)
            md5_texto = "MD5 da ISO: confere com %s (%s)" % (arq.name, atual)
    disco = bd.abrir(caminho, print)
    try:
        analise = bd.analisar(disco, a.minimo)
        print("Disco: %s%s" % (disco.nome, (" — " + disco.titulo) if disco.titulo and disco.titulo != disco.nome
                                else ""))
        for e in disco.erros:
            print("  aviso: " + e)
        for l in tabela(disco, analise):
            print(l)
        if a.listar:
            return 0
        op = Opcoes(lpcm="flac" if a.flac else "pcm", conferir=not a.sem_conferir,
                    nucleo_ac3=not a.sem_nucleo_ac3, faixas_fora=a.todas_as_faixas, angulo=a.angulo,
                    por_capitulo=a.capitulos)
        if a.playlists:
            pedidas = [x.strip() for x in a.playlists.split(",") if x.strip()]
            escolhidas = []
            for nome in pedidas:
                pl = disco.playlist(nome)
                if not pl:
                    print("Playlist %s não existe neste disco." % nome)
                    return 2
                escolhidas.append(pl)
        else:
            escolhidas = [x.playlist for x in analise if x.recomendada]
        if a.clipes:
            origens = list(dict.fromkeys(c for pl in escolhidas for c in pl.clipes(op.angulo)))
        else:
            origens = escolhidas
        pasta = Path(a.saida) if a.saida else (caminho.parent if eh_iso else Path.cwd())
        rel = Relatorio(pasta, disco.nome, f, str(caminho.resolve()))
        if md5_texto:
            rel.add(md5_texto, "")

        estado = {"barra": False}

        def prog(x, txt):
            estado["barra"] = True
            print("\r  %3d%% %s   " % (x * 100, txt), end="", flush=True)

        def msg(t):
            if estado["barra"]:
                print()
                estado["barra"] = False
            print(t)
        res = executar(disco, origens, pasta, op, f, msg, prog, relatorio=rel)
        print()
        print("Relatório: %s" % rel.caminho)
        return 0 if res and all(r[2] for r in res) else 1
    finally:
        disco.fechar()


if __name__ == "__main__":
    sys.exit(principal())
