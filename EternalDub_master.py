# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_master.py - a MASTER de um videoclipe: leitura conferida e montagem amostra a amostra (1.6).

A musica em alta qualidade (FLAC, WAV...) e curta. Em vez de passar por um pipe em blocos, por filtros do FFmpeg e
por um montador que so anda para a frente (como as dublagens de 2 horas), ela e lida INTEIRA para a memoria, uma
vez, e cada amostra do arquivo final e tirada dela pelo indice. Gasta mais memoria (uns 100 MB para 5 min em
44,1 kHz) e em troca:

  LEITURA CONFERIDA   Fontes sem perdas (FLAC, WAV, ALAC, APE, WavPack...) sao decodificadas para inteiros na
      profundidade original, SEM nenhum filtro no caminho (nada que possa inserir, descartar ou reamostrar
      amostras). O total de amostras lidas e comparado com o que o arquivo declara e, num .flac, o MD5 do audio
      decodificado e comparado com o MD5 que o proprio FLAC guarda. Qualquer erro do decodificador para tudo com
      uma mensagem, em vez de virar um buraco na musica.

  COPIA EXATA DE AMOSTRAS   Quando nao ha correcao de velocidade nem curva de fita, cada amostra do arquivo final
      E uma amostra da master (copia de inteiros; nada de ponto flutuante, nada de arredondamento). So mudam as
      transicoes: 8 ms em cada corte de edicao (cruzamento, para nao estalar) e 8 ms onde o VIDEO corta a musica
      (ele comeca no meio dela, ou acaba antes dela). O comeco e o fim da PROPRIA master nunca sao mexidos: a
      primeira amostra da musica sai como esta no disco (a 1.5 punha um fade-in de 8 ms ali).

  CORTES PARA FRENTE E PARA TRAS   Um clipe pode repetir um trecho da musica; com a master na memoria, voltar no
      tempo e so outro indice (o montador das dublagens trocava por silencio).

  CORTES + FITA   Os pedacos e a curva da fita valem juntos (na 1.5 a fita nao era seguida com trechos).
      Reamostragem: o mesmo sinc com janela de Kaiser da 1.5 (EternalDub_musica.ReamostradorFita).

  GRAVACAO CONFERIDA   O FLAC gravado e lido de volta e comparado (MD5) com o que foi montado.

  CAMADAS (1.6.3)   Nos trechos escolhidos, a fala do clipe entra POR CIMA da master (EternalDub_camadas): o som
      do clipe e lido so ali (com 12 s de contexto), a musica e o chiado dele sao tirados e o que sobra e somado a
      master, que pode ser abaixada como o clipe a abaixou. Fora desses trechos nada muda (copia exata).

Nada aqui depende da interface grafica. O FFmpeg so decodifica a master e codifica o FLAC (sem perdas).
"""
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from EternalDub_i18n import tr
import detectar_atraso as da
import EternalDub_musica as musica
import EternalDub_camadas as cam

VERSAO_MASTER = "1.7.0"

_KW = da._KW                       # sem janela preta no Windows
SEM_PERDAS = ("flac", "alac", "ape", "wavpack", "tta", "tak", "pcm_s16le", "pcm_s16be", "pcm_s24le", "pcm_s24be",
              "pcm_s32le", "pcm_s32be", "pcm_u8", "pcm_s8", "pcm_bluray", "pcm_dvd")
DUR_MAX_S = 3600.0                 # musica mais longa que isto nao e posta na memoria (vai pelo montador antigo)
CANAIS_MAX = 2                     # (mais canais: o montador antigo, que repassa a disposicao dos canais)
TRANSICAO_S = 0.008                # 8 ms: cruzamento num corte; subida/descida onde o video corta a musica
MARGEM_S = 0.5                     # folga para o comeco da master aparecer inteiro quando a curva da fita o adianta
BLOCO_LEITURA = 1 << 22
_PCM = {16: ("pcm_s16le", "s16le", 2), 24: ("pcm_s24le", "s24le", 3)}


class MasterComDefeito(RuntimeError):
    """A master nao pode ser lida inteira e sem erros (arquivo danificado ou incompleto)."""


@dataclass
class Master:
    pcm: np.ndarray            # (amostras, canais): int16 / int32 (exata) ou float32
    sr: int
    canais: int
    bits: int                  # profundidade da fonte (0 = ponto flutuante / com perdas)
    exata: bool                # inteiros decodificados sem nenhum filtro (fonte sem perdas)
    codec: str = ""
    md5: object = None         # True: confere com o MD5 do proprio FLAC; False: NAO confere; None: nada a conferir
    esperadas: int = 0         # amostras que o arquivo declara (0 = nao declara)
    deslocamento: int = 0      # amostras de silencio postas (+) ou tiradas (-) no comeco (faixa que nao comeca em 0)
    aviso: str = ""            # algo que nao impede a leitura, mas a pessoa deve saber (vai para o Registro)

    @property
    def duracao(self):
        return len(self.pcm) / float(self.sr)


# ================================================================= leitura
def info_do_flac(caminho):
    """
    O STREAMINFO de um arquivo .flac: {"sr", "canais", "bits", "amostras", "md5"} (md5 em hexadecimal, ou None se o
    codificador nao o gravou). None se o arquivo nao e um FLAC puro (FLAC dentro de MKV/OGG nao e lido aqui).
    """
    try:
        with open(caminho, "rb") as f:
            cab = f.read(10)
            if cab[:3] == b"ID3" and len(cab) == 10:           # etiqueta ID3v2 antes do FLAC (alguns programas poem)
                tam = ((cab[6] & 0x7F) << 21) | ((cab[7] & 0x7F) << 14) | ((cab[8] & 0x7F) << 7) | (cab[9] & 0x7F)
                f.seek(10 + tam + (10 if cab[5] & 0x10 else 0))
                marca = f.read(4)
            else:
                marca = cab[:4]
                f.seek(4)
            if marca != b"fLaC":
                return None
            bloco = f.read(4)
            if len(bloco) < 4 or (bloco[0] & 0x7F) != 0:
                return None
            si = f.read(int.from_bytes(bloco[1:4], "big"))
    except OSError:
        return None
    if len(si) < 34:
        return None
    v = int.from_bytes(si[10:18], "big")
    md5 = si[18:34]
    return {"sr": v >> 44, "canais": ((v >> 41) & 7) + 1, "bits": ((v >> 36) & 31) + 1,
            "amostras": v & ((1 << 36) - 1), "md5": md5.hex() if any(md5) else None}


def _flt(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def sondar_faixa(caminho, pos, ferr):
    """Codec, taxa, canais, bits e inicio da faixa de audio `pos` (ffprobe)."""
    p = subprocess.run([ferr.ffprobe, "-v", "error", "-select_streams", "a:%d" % pos, "-show_entries",
                        "stream=codec_name,sample_rate,channels,bits_per_raw_sample,bits_per_sample,sample_fmt,"
                        "start_time,duration_ts,time_base:format=start_time", "-of", "json", caminho],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, **_KW)
    try:
        j = json.loads(p.stdout.decode("utf-8", "replace"))
        st = j.get("streams", [])[0]
    except (ValueError, IndexError):
        raise RuntimeError(tr("Não consegui ler a faixa de áudio %d de:\n%s") % (pos, caminho))
    sr = int(_flt(st.get("sample_rate")) or 48000)
    fmt = st.get("sample_fmt", "") or ""
    bits = int(_flt(st.get("bits_per_raw_sample")) or _flt(st.get("bits_per_sample")) or 0)
    if not bits:
        bits = {"u8": 8, "u8p": 8, "s16": 16, "s16p": 16, "s32": 32, "s32p": 32}.get(fmt, 0)
    esperadas = 0
    try:
        num, den = (st.get("time_base") or "0/1").split("/")
        if int(num) == 1 and int(den) == sr and st.get("duration_ts") not in (None, "N/A"):
            esperadas = int(st["duration_ts"])
    except (ValueError, TypeError):
        esperadas = 0
    return {"codec": st.get("codec_name", "") or "", "sr": sr, "canais": int(st.get("channels", 2) or 2),
            "bits": bits, "fmt": fmt, "esperadas": esperadas,
            "inicio": _flt(st.get("start_time")) - _flt(j.get("format", {}).get("start_time"))}


def _ler_pipe(cmd, cancelar=None, prog=None, total_bytes=0):
    """Roda `cmd` e devolve (bytes da saida, texto de erro, codigo). Encerra na hora se `cancelar` for acionado."""
    erro = tempfile.TemporaryFile()
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=erro, stdin=subprocess.DEVNULL, **_KW)
    except FileNotFoundError:
        erro.close()
        raise RuntimeError(tr("FFmpeg não encontrado. Instale o FFmpeg e tente de novo."))
    partes, lidos = [], 0
    try:
        while True:
            if cancelar is not None and cancelar.is_set():
                raise da.Cancelado()
            dados = p.stdout.read(BLOCO_LEITURA)
            if not dados:
                break
            partes.append(dados)
            lidos += len(dados)
            if prog and total_bytes:
                prog(min(1.0, lidos / float(total_bytes)))
        rc = p.wait()
        erro.seek(0)
        return b"".join(partes), erro.read().decode("utf-8", "replace").strip(), rc
    finally:
        if p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
            try:
                p.wait(10)
            except Exception:
                pass
        try:
            p.stdout.close()
        except Exception:
            pass
        erro.close()


def _de_s24(dados):
    """Bytes de 24 bits (little-endian, com sinal) -> int32."""
    b = np.frombuffer(dados[:len(dados) // 3 * 3], dtype=np.uint8).reshape(-1, 3).astype(np.int32)
    v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
    return np.where(v & 0x800000, v - 0x1000000, v).astype(np.int32)


def _para_s24(x):
    """int32 (valores de 24 bits) -> bytes de 24 bits little-endian."""
    return np.ascontiguousarray(x, dtype="<i4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


def ler_master(caminho, pos, ferr, cancelar=None, prog=None):
    """
    A faixa de audio `pos` de `caminho`, inteira, na memoria (veja o topo do arquivo).
    Fonte sem perdas de ate 24 bits: inteiros exatos, sem filtro, com as conferencias (levanta MasterComDefeito se o
    FFmpeg acusar erro, se faltarem amostras ou se o MD5 do FLAC nao bater). Outras fontes (MP3, AAC, ponto
    flutuante...): float32, pela mesma leitura da analise (aresample first_pts=0), sem o que conferir.
    """
    info = sondar_faixa(caminho, pos, ferr)
    sr, C = info["sr"], info["canais"]
    exata = info["codec"] in SEM_PERDAS and 0 < info["bits"] <= 24
    base = [ferr.ffmpeg, "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:%d" % pos, "-vn", "-sn", "-dn"]
    if not exata:
        dados, texto, rc = _ler_pipe(base + ["-af", "aresample=async=1:first_pts=0", "-c:a", "pcm_f32le",
                                             "-f", "f32le", "pipe:1"], cancelar, prog,
                                     info["esperadas"] * 4 * C)
        if rc != 0 or not dados:
            raise RuntimeError(tr("O FFmpeg não conseguiu ler a música:\n%s") % (texto[-600:] or caminho))
        x = np.frombuffer(dados[:len(dados) // (4 * C) * (4 * C)], dtype="<f4").reshape(-1, C)
        return Master(pcm=x, sr=sr, canais=C, bits=0, exata=False, codec=info["codec"], esperadas=info["esperadas"])
    bits = 16 if info["bits"] <= 16 else 24
    codec, formato, nbytes = _PCM[bits]
    dados, texto, rc = _ler_pipe(base + ["-c:a", codec, "-f", formato, "pipe:1"], cancelar, prog,
                                 info["esperadas"] * nbytes * C)
    if rc != 0:
        raise MasterComDefeito(tr("A master não pôde ser lida sem erros (arquivo danificado?):\n%s\n\n%s")
                               % (caminho, texto[-600:] or tr("o FFmpeg falhou (código %s)") % rc))
    dados = dados[:len(dados) // (nbytes * C) * (nbytes * C)]
    n = len(dados) // (nbytes * C)
    md5, aviso = None, ""
    flac = info_do_flac(caminho) if info["codec"] == "flac" and pos == 0 else None
    esperadas = info["esperadas"]
    if flac and flac["canais"] == C and flac["sr"] == sr:
        if flac["amostras"] and n != flac["amostras"]:         # o total do STREAMINFO e a palavra final num FLAC
            raise MasterComDefeito(tr("A master está incompleta ou danificada: o arquivo declara %d amostras e só "
                                      "%d puderam ser lidas.\n%s") % (flac["amostras"], n, caminho))
        esperadas = flac["amostras"] or esperadas
        if flac["md5"] and flac["bits"] == bits:               # (o MD5 do FLAC e do audio em 16 ou 24 bits exatos)
            md5 = hashlib.md5(dados).hexdigest() == flac["md5"]
    if md5 is False:
        raise MasterComDefeito(tr("O áudio lido da master não confere com o MD5 gravado no próprio FLAC (arquivo "
                                  "danificado?):\n%s") % caminho)
    if texto and md5 is not True:
        # o decodificador reclamou e nao ha MD5 para provar que o audio saiu inteiro: nao segue
        raise MasterComDefeito(tr("A master não pôde ser lida sem erros (arquivo danificado?):\n%s\n\n%s")
                               % (caminho, texto[-600:]))
    if esperadas and n != esperadas and not flac:              # (WAV com cabecalho errado, por exemplo: so avisa)
        aviso = tr("o arquivo declara %d amostras e %d foram lidas") % (esperadas, n)
    x = (np.frombuffer(dados, dtype="<i2") if bits == 16 else _de_s24(dados)).reshape(-1, C)
    desloc = int(round(info["inicio"] * sr)) if abs(info["inicio"]) > 0.001 else 0
    if desloc > 0:                                             # a faixa comeca depois do zero: silencio na frente,
        x = np.concatenate([np.zeros((desloc, C), x.dtype), x])  # como na leitura da analise (first_pts=0)
    elif desloc < 0:
        x = x[-desloc:]
    return Master(pcm=x, sr=sr, canais=C, bits=info["bits"], exata=True, codec=info["codec"], md5=md5,
                  esperadas=esperadas, deslocamento=desloc, aviso=aviso)


# ---- a musica para a PREVIA (mono, na taxa da previa), guardada: ouvir de novo e instantaneo
_PREVIAS = OrderedDict()
_PREVIAS_MAX = 2
_TRAVA = threading.Lock()


def fonte_previa(caminho, pos, ferr, sr, cancelar=None):
    """A faixa inteira em mono float32 (amostras, 1) na taxa `sr`, pela mesma leitura da analise."""
    try:
        st = os.stat(caminho)
        chave = (os.path.abspath(caminho), int(pos), st.st_size, int(st.st_mtime), int(sr), ferr.ffmpeg)
    except OSError:
        chave = None
    with _TRAVA:
        if chave in _PREVIAS:
            _PREVIAS.move_to_end(chave)
            return _PREVIAS[chave]
    dados, texto, rc = _ler_pipe([ferr.ffmpeg, "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:%d" % pos,
                                  "-vn", "-sn", "-dn", "-af", "aresample=async=1:first_pts=0", "-ac", "1",
                                  "-ar", str(int(sr)), "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"], cancelar)
    if rc != 0 or not dados:
        raise RuntimeError(tr("O FFmpeg não entregou o áudio da dublagem.") + ("\n" + texto[-600:] if texto else ""))
    x = np.frombuffer(dados[:len(dados) // 4 * 4], dtype="<f4").reshape(-1, 1)
    if chave is not None:
        with _TRAVA:
            _PREVIAS[chave] = x
            while len(_PREVIAS) > _PREVIAS_MAX:
                _PREVIAS.popitem(last=False)
    return x


# ================================================================= montagem
class _SincNaMemoria(musica.ReamostradorFita):
    """
    O reamostrador da fita (sinc com janela de Kaiser) lendo de um array inteiro na memoria: qualquer posicao, em
    qualquer ordem.
      alta=False (previa): os 64 coeficientes da 1.5, em 32 bits: rapido, erro por volta de -97 dB.
      alta=True (arquivo final): 256 coeficientes, beta 14, 4096 fases, contas em 64 bits. O erro medido fica abaixo
          de -130 dB ate 21 kHz (a 44,1 kHz): menor que o passo dos 24 bits em que o FLAC e gravado, ou seja, o que
          muda no som e SO a velocidade pedida. Custa tempo (uns 4x mais rapido que o tempo real); aqui a precisao
          vem antes da pressa.
    """
    TAPS_ALTA, BETA_ALTA, FASES_ALTA = 256, 14.0, 4096

    def __init__(self, x, corte=1.0, escala=1.0, alta=False):
        if alta:
            super().__init__(lambda n: np.zeros((0, x.shape[1]), np.float32), x.shape[1], taps=self.TAPS_ALTA,
                             beta=self.BETA_ALTA, corte=corte, fases=self.FASES_ALTA, dtype=np.float64)
        else:
            super().__init__(lambda n: np.zeros((0, x.shape[1]), np.float32), x.shape[1], corte=corte)
        self.x = x
        self.ganho = self.dtype(1.0 / escala)                  # inteiros -> -1 a 1
        self.lidos, self.fim = len(x), True

    def _janela(self, lo, hi):
        jan = np.zeros((hi - lo, self.C), self.dtype)
        a, b = max(lo, 0), min(hi, len(self.x))
        if b > a:
            jan[a - lo:b - lo] = self.x[a:b]
            if self.ganho != 1.0:
                jan[a - lo:b - lo] *= self.ganho
        return jan


class TocadorMusica:
    """
    A musica na linha do tempo do CLIPE, tirada da master inteira na memoria (o arquivo final e a previa usam este
    mesmo codigo: o que se ouve na previa e o que vai para o arquivo).

      pcm:      (amostras, canais) da master: inteiros (exata) ou float32; a saida tem a mesma taxa `sr`;
      pedacos:  [[ini_clipe, fim_clipe, ini_master], ...] em s (ini_master no tempo original da master);
      atempo:   velocidade (como fita: tempo_master = ini_master + (t - ini_clipe) * atempo);
      fita:     EternalDub_musica.CurvaFita (ou None): t -> t + fita(t), a mesma para todos os pedacos;
      limite_s: nada passa daqui (o fim do video);
      alta:     o filtro longo de reamostragem (o arquivo final; a previa usa o curto, que e rapido).

    EXATO (sem velocidade nem curva): cada amostra de saida e a amostra `i0 + (n - o0)` da master, copiada.
    Transicoes (TRANSICAO_S): cruzamento onde um pedaco emenda direto no seguinte (corte de edicao); subida onde um
    pedaco comeca no MEIO da master (o clipe comeca depois dela, ou volta de uma pausa); descida onde ele para
    antes do fim dela (o video acaba, ou vem uma pausa). O comeco e o fim da propria master nao ganham nada.
    """

    def __init__(self, pcm, sr, pedacos, atempo=1.0, fita=None, limite_s=None, transicao_s=TRANSICAO_S,
                 alta=False, rampas_nas_pontas=False):
        self.x = pcm
        # 1.7 (show, com o som do video nos buracos): toda ponta de pedaco que encosta num buraco ganha a rampa, ate no
        # comeco e no fim da propria master (do outro lado da rampa o som do video entra: cobertura())
        self.rampas_nas_pontas = bool(rampas_nas_pontas)
        self.alta = bool(alta)
        self.C, self.sr = int(pcm.shape[1]), int(sr)
        self.atempo = float(atempo or 1.0)
        self.fita = fita
        self.exato = abs(self.atempo - 1.0) <= 1e-12 and fita is None
        self.inteiro = pcm.dtype.kind == "i"
        self.N = int(round(limite_s * self.sr)) if limite_s else None
        self.F = max(1, int(round(transicao_s * self.sr)))
        f = (np.arange(self.F, dtype=np.float64) + 0.5) / self.F
        self.sobe, self.desce = np.sin(0.5 * np.pi * f), np.cos(0.5 * np.pi * f)
        self.R = None
        if not self.exato:
            subida = max(0.0, float(np.max(np.diff(fita.d))) / fita.passo) if fita is not None and len(fita.d) > 1 \
                else 0.0
            taxa = self.atempo * (1.0 + subida)                # leitura mais rapida que 1: corta os agudos que dobrariam
            escala = 1.0 if not self.inteiro else (32768.0 if pcm.dtype.itemsize == 2 else 8388608.0)
            self.R = _SincNaMemoria(pcm, min(1.0, 1.0 / taxa) if taxa > 1.001 else 1.0, escala, self.alta)
        self._planejar(pedacos)

    # ---- onde cada amostra de saida esta na master
    def _pos(self, p, n):
        """Posicao na master (amostras, com fracao) das amostras de saida `n` (array), pelo pedaco `p`."""
        t = np.asarray(n, dtype=np.float64) / self.sr
        if self.fita is not None:
            t = t + self.fita(t)
        return (p["di"] + (t - p["fi"]) * self.atempo) * self.sr

    def _planejar(self, pedacos):
        sr, F, fonte = self.sr, self.F, len(self.x)
        P = []
        for fi, ff, di in sorted(pedacos, key=lambda v: v[0]):
            o0, o1 = int(round(fi * sr)), int(round(min(ff, 1e7) * sr))
            if self.N is not None:
                o1 = min(o1, self.N)
            if o1 > o0:
                P.append({"fi": float(fi), "di": float(di), "o0": o0, "o1": o1, "i0": int(round(di * sr)),
                          "aberto": ff >= 1e6})
        for k, p in enumerate(P):
            ant = P[k - 1] if k > 0 else None
            p["emenda_antes"] = ant is not None and ant["o1"] == p["o0"]
            p["emenda_depois"] = k + 1 < len(P) and P[k + 1]["o0"] == p["o1"]
        for k, p in enumerate(P):
            do_comeco = p["i0"] <= 0                           # o pedaco comeca na primeira amostra da master
            if do_comeco and not p["emenda_antes"] and not self.exato:
                # com a curva da fita o comeco de verdade pode cair um pouco antes: a master aparece inteira
                piso = max(0, P[k - 1]["o1"] if k > 0 else 0)
                p["o0"] = max(piso, p["o0"] - int(MARGEM_S * sr))
            # ate onde a master vai por este pedaco (a saida em que ela acaba)
            if self.exato:
                fim_fonte = p["o0"] + (fonte - p["i0"])
            else:
                fim_fonte = self._fim_da_fonte(p)
            limite = P[k + 1]["o0"] if k + 1 < len(P) else (self.N if self.N is not None else fim_fonte)
            ate_o_fim = fim_fonte <= p["o1"] + (int(MARGEM_S * sr) if not self.exato else 0) or p["aberto"]
            if ate_o_fim and not p["emenda_depois"]:
                p["o1"] = max(p["o0"], min(fim_fonte, limite))  # vai ate a ultima amostra da master (ou o limite)
            p["sobe"] = not do_comeco and not p["emenda_antes"]
            p["desce"] = not p["emenda_depois"] and p["o1"] < fim_fonte
            p["emenda_depois"] = k + 1 < len(P) and P[k + 1]["o0"] == p["o1"]
            if self.rampas_nas_pontas:
                p["sobe"] = not p["emenda_antes"] and p["o0"] > 0
                p["desce"] = not p["emenda_depois"] and (self.N is None or p["o1"] < self.N)
        self.P = [p for p in P if p["o1"] > p["o0"]]
        self.total = max((p["o1"] for p in self.P), default=0)
        if self.N is not None:
            self.total = min(self.total, self.N)

    def _fim_da_fonte(self, p):
        """A primeira amostra de saida em que a master ja acabou (pelo pedaco `p`), com a curva da fita."""
        alvo = float(len(self.x))
        a = p["o0"]
        b = a + int((alvo - min(alvo, max(0.0, self._pos(p, [a])[0]))) / self.atempo * 1.05) + self.sr
        if self._pos(p, [b])[0] < alvo:
            return b
        while b - a > 1:
            m = (a + b) // 2
            if self._pos(p, [m])[0] >= alvo:
                b = m
            else:
                a = m
        return b

    # ---- as amostras
    def _fonte(self, p, a, b):
        """Amostras da master para a saida [a, b) pelo pedaco `p` (zeros fora dela). Inteiros no modo exato."""
        if self.exato:
            i_a, i_b = p["i0"] + (a - p["o0"]), p["i0"] + (b - p["o0"])
            y = np.zeros((b - a, self.C), self.x.dtype)
            lo, hi = max(i_a, 0), min(i_b, len(self.x))
            if hi > lo:
                y[lo - i_a:hi - i_a] = self.x[lo:hi]
            return y
        return self.R.gerar(self._pos(p, np.arange(a, b)))

    def _ganho(self, p, a, b):
        """Ganho do pedaco `p` na saida [a, b), ou None se for 1 em tudo. (Depois de o1 so existe o cruzamento.)"""
        F = self.F
        precisa = (p["sobe"] or p["emenda_antes"]) and a < p["o0"] + F or p["desce"] and b > p["o1"] - F or b > p["o1"]
        if not precisa:
            return None
        n = np.arange(a, b)
        g = np.ones(b - a)
        if p["sobe"] or p["emenda_antes"]:
            m = n < p["o0"] + F
            g[m] *= self.sobe[np.clip(n[m] - p["o0"], 0, F - 1)]
        if p["desce"]:
            m = (n >= p["o1"] - F) & (n < p["o1"])
            g[m] *= self.desce[np.clip(n[m] - (p["o1"] - F), 0, F - 1)]
        m = n >= p["o1"]                                       # a cauda que cruza com o pedaco seguinte
        if m.any():
            g[m] *= self.desce[np.clip(n[m] - p["o1"], 0, F - 1)] if p["emenda_depois"] else 0.0
        return g

    def gerar(self, n0, n1):
        """
        As amostras [n0, n1) da saida: (n1 - n0, canais). Inteiros no modo exato com master inteira; senao ponto
        flutuante de -1 a 1 (64 bits com o filtro longo, 32 na previa).
        """
        n1 = max(n0, n1)
        direto = self.exato and self.inteiro
        real = np.float64 if self.alta else np.float32
        out = np.zeros((n1 - n0, self.C), self.x.dtype if direto else real)
        misto = None                                           # onde ha ganho ou mistura: soma em ponto flutuante
        for p in self.P:
            a, b = max(n0, p["o0"]), min(n1, p["o1"] + (self.F if p["emenda_depois"] else 0))
            if b <= a:
                continue
            g = self._ganho(p, a, b)
            y = self._fonte(p, a, b)
            if g is None:
                out[a - n0:b - n0] = y
                continue
            liso = g == 1.0
            if misto is None:
                misto = np.zeros((n1 - n0, self.C), np.float64)
                tocado = np.zeros(n1 - n0, bool)
            if liso.any():                                     # o miolo do pedaco: copia direta
                out[a - n0:b - n0][liso] = y[liso]
            misto[a - n0:b - n0][~liso] += y[~liso].astype(np.float64) * g[~liso, None]
            tocado[a - n0:b - n0][~liso] = True
        if misto is not None:
            if direto:
                info = np.iinfo(self.x.dtype)
                out[tocado] = np.clip(np.rint(misto[tocado]), info.min, info.max).astype(self.x.dtype)
            else:
                out[tocado] = misto[tocado].astype(real)
        return out

    def cobertura(self, n0, n1):
        """
        1.7: quanto da saida [n0, n1) vem da master (0 a 1 por amostra): 1 dentro dos pedacos, as rampas nas pontas,
        0 nos buracos. O som do video entra com 1 - cobertura (a mesma apresentacao: ganho igual, sem buraco).
        """
        n1 = max(n0, n1)
        c = np.zeros(n1 - n0)
        for p in self.P:
            a, b = max(n0, p["o0"]), min(n1, p["o1"] + (self.F if p["emenda_depois"] else 0))
            if b <= a:
                continue
            g = self._ganho(p, a, b)
            c[a - n0:b - n0] += 1.0 if g is None else g
        return np.clip(c, 0.0, 1.0)

    def buracos(self, total):
        """1.7: [(o0, o1)] em amostras da saida (ate `total`) onde a master nao toca inteira."""
        out, t = [], 0
        for p in self.P:
            if p["o0"] > t:
                out.append((t, p["o0"] + (self.F if p["sobe"] else 0)))
            t = max(t, p["o1"] - (self.F if p["desce"] else 0))
        if total > t:
            out.append((t, total))
        return [(a, min(b, total)) for a, b in out if min(b, total) > a]

    def contagem(self):
        """(amostras copiadas da master sem nenhuma alteracao, amostras de transicao) no arquivo inteiro (modo exato)."""
        iguais = trans = 0
        for p in self.P:
            fim = min(p["o1"], self.total)
            if fim <= p["o0"]:
                continue
            n = fim - p["o0"]
            t = (min(self.F, n) if (p["sobe"] or p["emenda_antes"]) else 0) + (min(self.F, n) if p["desce"] else 0)
            t = min(t, n)
            dentro = max(0, min(p["i0"] + n, len(self.x)) - max(p["i0"], 0))
            iguais += max(0, dentro - t)
            trans += t
        return iguais, trans


class _GravadorFlac:
    """Codifica FLAC (sem perdas) a partir de blocos de amostras; guarda o MD5 do que mandou, para conferir depois."""

    def __init__(self, saida, sr, canais, bits, ferr):
        self.saida, self.bits, self.C = saida, bits, canais
        self.formato = _PCM[bits][1]
        opc = ["-sample_fmt", "s16"] if bits == 16 else ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"]
        self.erro = tempfile.TemporaryFile()
        self.md5 = hashlib.md5()
        self.amostras = 0
        self.p = subprocess.Popen([ferr.ffmpeg, "-v", "error", "-nostdin", "-y", "-f", self.formato, "-ar", str(sr),
                                   "-ac", str(canais), "-i", "pipe:0", "-map", "0:a:0", "-c:a", "flac",
                                   "-compression_level", "5"] + opc + [saida],
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self.erro, **_KW)

    def escrever(self, y):
        """y: (n, canais) inteiros (ja na profundidade de saida) ou float (-1 a 1, arredondado aqui)."""
        if y.dtype.kind == "f":
            escala = 32768.0 if self.bits == 16 else 8388608.0
            y = np.clip(np.rint(y.astype(np.float64) * escala), -escala, escala - 1).astype(np.int32)
        dados = np.ascontiguousarray(y, dtype="<i2").tobytes() if self.bits == 16 else _para_s24(y)
        self.md5.update(dados)
        self.amostras += len(y)
        self.p.stdin.write(dados)

    def fechar(self):
        self.p.stdin.close()
        rc = self.p.wait()
        self.erro.seek(0)
        texto = self.erro.read().decode("utf-8", "replace").strip()
        self.erro.close()
        if rc != 0:
            raise RuntimeError(tr("O FFmpeg falhou ao gravar o FLAC da dublagem:\n%s") % texto[-800:])

    def abortar(self):
        for acao in (lambda: self.p.kill() if self.p.poll() is None else None, lambda: self.p.wait(10),
                     lambda: self.p.stdin.close(), self.erro.close):
            try:
                acao()
            except Exception:
                pass


def md5_do_audio(caminho, bits, ferr, cancelar=None):
    """MD5 do audio decodificado da primeira faixa de `caminho`, em inteiros de `bits` (16 ou 24) bits."""
    codec, formato, _ = _PCM[bits]
    dados, texto, rc = _ler_pipe([ferr.ffmpeg, "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:0", "-c:a", codec,
                                  "-f", formato, "pipe:1"], cancelar)
    if rc != 0:
        raise RuntimeError(texto[-600:] or tr("o FFmpeg falhou (código %s)") % rc)
    return hashlib.md5(dados).hexdigest()


def cabe_na_memoria(caminho, pos, ferr, dur_s=0.0):
    """A montagem pela memoria serve para esta faixa? (ate CANAIS_MAX canais e DUR_MAX_S de duracao)"""
    try:
        info = sondar_faixa(caminho, pos, ferr)
    except RuntimeError:
        return False
    dur = dur_s or (info["esperadas"] / float(info["sr"]) if info["esperadas"] else 0.0)
    return info["canais"] <= CANAIS_MAX and dur <= DUR_MAX_S


def ler_janelas_do_clipe(caminho, pos, ferr, sr, canais, janelas, cancelar=None):
    """
    1.6.3: o som do clipe (faixa de audio `pos`) em float64 (amostras, canais), na taxa `sr`, nas janelas
    [(n0, n1)] de amostras da linha do tempo do clipe. A mesma leitura da analise (aresample first_pts=0: o tempo 0 e o
    do arquivo), numa passada so do comeco ate o fim da ultima janela; o que fica fora delas e descartado na hora.
    """
    janelas = [(max(0, int(a)), max(0, int(b))) for a, b in janelas]
    out = [np.zeros((max(0, b - a), canais)) for a, b in janelas]
    if not janelas:
        return out
    fim = max(b for _, b in janelas)
    cmd = [ferr.ffmpeg, "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:%d" % pos, "-vn", "-sn", "-dn",
           "-af", "aresample=async=1:first_pts=0", "-ac", str(int(canais)), "-ar", str(int(sr)),
           "-t", "%.6f" % (fim / float(sr) + 0.5), "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
    erro = tempfile.TemporaryFile()
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=erro, stdin=subprocess.DEVNULL, **_KW)
    except FileNotFoundError:
        erro.close()
        raise RuntimeError(tr("FFmpeg não encontrado. Instale o FFmpeg e tente de novo."))
    quadro = 4 * int(canais)
    lidas, resto = 0, b""
    try:
        while lidas < fim:
            if cancelar is not None and cancelar.is_set():
                raise da.Cancelado()
            dados = p.stdout.read(BLOCO_LEITURA)
            if not dados:
                break
            dados = resto + dados
            k = len(dados) // quadro
            resto = dados[k * quadro:]
            x = np.frombuffer(dados[:k * quadro], dtype="<f4").reshape(-1, canais)
            for (a, b), o in zip(janelas, out):
                i, j = max(a, lidas), min(b, lidas + k)
                if j > i:
                    o[i - a:j - a] = x[i - lidas:j - lidas]
            lidas += k
        if p.poll() is None:
            p.kill()
        p.wait(10)
    finally:
        if p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
        try:
            p.stdout.close()
        except Exception:
            pass
        erro.seek(0)
        texto = erro.read().decode("utf-8", "replace").strip()
        erro.close()
    if lidas == 0:
        raise RuntimeError(tr("Não consegui ler o som do clipe para a camada:\n%s") % (texto[-600:] or caminho))
    return out


def _escala(pcm):
    """Inteiros da master -> -1 a 1 (1 se ja for ponto flutuante)."""
    return 1.0 if pcm.dtype.kind == "f" else (32768.0 if pcm.dtype.itemsize == 2 else 8388608.0)


def preparar_camadas(m, toc, ganho, camadas, ferr, cancelar=None, so=None):
    """
    1.6.3: as regioes das camadas escolhidas, prontas para somar (EternalDub_camadas.misturar):
    [(r0, r1, ganho_master, soma, info)], amostras da linha do tempo do clipe, em -1 a 1.
      m, toc, ganho: a master, o TocadorMusica e a CurvaGanho (fades) da montagem: a musica de cada janela e
          EXATAMENTE a que vai para o arquivo;
      camadas: {"filme", "faixa", "trechos" (os mantidos), "todos" (todos os achados: a fala deles nao entra na medida
          do EQ do clipe), "abaixar", "ganho_db", "pol"};
      so: indices de "trechos" (a previa prepara um so).
    """
    trechos = list(camadas.get("trechos") or [])
    if so is not None:
        trechos = [trechos[i] for i in so]
    sr, C = m.sr, m.canais
    total = toc.total
    total_s = total / float(sr)
    trechos = [t for t in trechos if float(t["ini_r"]) < total_s and float(t["fim_r"]) > float(t["ini_r"])]
    if not trechos:
        return []
    janelas = []
    for t in trechos:
        c0, c1 = cam.janela_de_trabalho(t, total_s)
        janelas.append((int(round(c0 * sr)), int(round(c1 * sr))))
    filmes = ler_janelas_do_clipe(camadas["filme"], int(camadas["faixa"]), ferr, sr, C, janelas, cancelar)
    fala = [(float(t["ini"]), float(t["fim"])) for t in (camadas.get("todos") or trechos)]
    escala = _escala(m.pcm)
    regioes = []
    for t, (n0, n1), fw in zip(trechos, janelas, filmes):
        if cancelar is not None and cancelar.is_set():
            raise da.Cancelado()
        y = toc.gerar(n0, n1).astype(np.float64)
        if escala != 1.0:
            y /= escala
        if ganho is not None:
            g = ganho(n0, n1 - n0)
            if g is not None:
                y *= g[:, None]
        S, _rel = cam.separar_longo(fw, y, sr, n0 / float(sr), t.get("curva"), fala, cancelar)
        r0, r1, gm, soma, info = cam.misturar(y, S, sr, n0 / float(sr), t, bool(camadas.get("abaixar", True)),
                                             float(camadas.get("ganho_db", 0.0)), float(camadas.get("pol", 1.0)),
                                             inicio_livre=int(round(float(t["ini_r"]) * sr)) <= 0,
                                             fim_livre=int(round(float(t["fim_r"]) * sr)) >= total, filme=fw)
        if r1 > r0:
            info.update(ini=float(t["ini"]), fim=float(t["fim"]), ini_r=r0 / float(sr), fim_r=r1 / float(sr))
            regioes.append((r0, r1, gm, soma, info))
    return regioes


def aplicar_regioes(y, n0, regioes, escala):
    """
    Soma as camadas (preparar_camadas) ao bloco y (amostras [n0, n0 + len(y)) da saida). Inteiros: so as amostras
    das regioes passam por ponto flutuante (e voltam arredondadas); o resto do bloco nao e tocado. Devolve
    (y, amostras alteradas).
    """
    n1 = n0 + len(y)
    alteradas = 0
    for r0, r1, gm, soma, _info in regioes:
        a, b = max(n0, r0), min(n1, r1)
        if b <= a:
            continue
        trecho = y[a - n0:b - n0].astype(np.float64)
        if escala != 1.0:
            trecho /= escala
        trecho = trecho * gm[a - r0:b - r0, None] + soma[a - r0:b - r0]
        if y.dtype.kind == "i":
            novo = np.clip(np.rint(trecho * escala), -escala, escala - 1).astype(y.dtype)
            alteradas += int(np.any(novo != y[a - n0:b - n0], axis=1).sum())
            y[a - n0:b - n0] = novo
        else:
            y[a - n0:b - n0] = trecho.astype(y.dtype)
            alteradas += b - a
    return y, alteradas


CRUZA_SHOW_S = 0.25               # 1.7: cruzamento entre o audio do show e o som do video (a mesma apresentacao)


def aplicar_original(y, n0, w, video, ganhos, escala):
    """
    1.7: soma o som do video (bloco `video`, float -1 a 1, ja no formato da master) ao bloco y onde w > 0
    (w = 1 - cobertura). ganhos: ganho linear por amostra do bloco. Inteiros: so as amostras tocadas passam por
    ponto flutuante e voltam arredondadas. Devolve (y, amostras alteradas, amostras so do video).
    """
    m = w > 0
    if not m.any():
        return y, 0, 0
    k = min(len(video), len(y))
    if k < len(y):                                   # (o som do video acabou antes: o resto fica como estava)
        m[k:] = False
        video = np.vstack([video, np.zeros((len(y) - k, video.shape[1]), video.dtype)])
    trecho = y[m].astype(np.float64)
    if escala != 1.0:
        trecho /= escala
    trecho = trecho + video[m].astype(np.float64) * (w[m] * ganhos[m])[:, None]
    if y.dtype.kind == "i":
        y[m] = np.clip(np.rint(trecho * escala), -escala, escala - 1).astype(y.dtype)
    else:
        y[m] = trecho.astype(y.dtype)
    return y, int(m.sum()), int((w >= 0.999).sum())


def montar_musica(src, idx, pedacos, atempo, saida, ferr, prog=None, cancelar=None, limite_s=None, fades=None,
                  fita=None, camadas=None, original=None):
    """
    Monta a MUSICA na linha do tempo do clipe, em FLAC (sem perdas), a partir da master inteira na memoria.
      pedacos: [[ini_clipe, fim_clipe, ini_master], ...] (s);  atempo: velocidade (como fita);
      fades: (fade_entrada, fade_saida) (EternalDub_musica.ganho_fades);  fita: CurvaFita ou None;
      limite_s: nada passa daqui (o fim do video);
      camadas (1.6.3): a fala do clipe por cima da master nos trechos escolhidos (preparar_camadas).
      original (1.7, show): {"abrir": f(sr, canais) -> fonte (ler(n), fechar()), "ganho_db",
               "preparar": f(sr, canais, buracos [(o0, o1)]) -> (ganhos [(o0, o1, g)], relatorio)}: o som do proprio
               video onde o audio do show nao toca (1 - cobertura), ate o fim do video; cruzamentos de CRUZA_SHOW_S.
    O arquivo comeca no tempo 0 do clipe. Devolve o relatorio (dict):
      exata (a master foi lida em inteiros, sem filtro), md5_master (True/None), amostras_master, sr, canais,
      bits_master, bits (do FLAC gravado), copia_exata (cada amostra fora das transicoes e uma amostra da master),
      identicas, transicao, total (amostras do FLAC), conferido (o FLAC lido de volta bate com o que foi montado),
      deslocamento, camadas (o que cada camada fez), alteradas_por_camada.
    """
    prog = prog or (lambda v: None)
    cancelar = cancelar or threading.Event()
    m = ler_master(src, idx, ferr, cancelar, lambda f: prog(int(30 * f)))
    toc = TocadorMusica(m.pcm, m.sr, pedacos, atempo, fita, limite_s, alta=True,
                        transicao_s=CRUZA_SHOW_S if original else TRANSICAO_S, rampas_nas_pontas=bool(original))
    if toc.total <= 0:
        raise RuntimeError(tr("Nenhum pedaço da dublagem cai dentro do filme."))
    total = toc.total
    fonte_v, ganhos_v, rel_v = None, [], None
    if original:                                               # 1.7: ate o fim do video, com o som dele nos buracos
        total = max(total, toc.N or 0)
        buracos_ = toc.buracos(total)
        ganhos_v, rel_v = original["preparar"](m.sr, m.canais, buracos_)
        g_v = float(10.0 ** (float(original.get("ganho_db") or 0.0) / 20.0))
        fonte_v = original["abrir"](m.sr, m.canais)
    ganho = musica.CurvaGanho(fades[0], fades[1], m.sr) if fades and (fades[0] or fades[1]) else None
    regioes = preparar_camadas(m, toc, ganho, camadas, ferr, cancelar) if camadas and camadas.get("trechos") else []
    camada_n = 0
    copia = toc.exato and m.exata
    bits = (16 if m.bits <= 16 else 24) if copia else 24       # reamostrada ou vinda de ponto flutuante: 24 bits
    grav = _GravadorFlac(saida, m.sr, m.canais, bits, ferr)
    ok = False
    alteradas = 0
    mexidas_v = so_video = 0
    try:
        n0, t_prog = 0, time.monotonic()
        while n0 < total:
            if cancelar.is_set():
                raise da.Cancelado()
            n1 = min(total, n0 + m.sr)
            y = toc.gerar(n0, n1)
            if ganho is not None:
                g = ganho(n0, len(y))
                if g is not None:
                    if y.dtype.kind == "i":
                        info = np.iinfo(y.dtype)
                        novo = np.clip(np.rint(y.astype(np.float64) * g[:, None]), info.min, info.max).astype(y.dtype)
                        alteradas += int(np.any(novo != y, axis=1).sum())
                        y = novo
                    else:
                        y = y * g[:, None]
            if regioes:
                y, k = aplicar_regioes(y, n0, regioes, _escala(y) if y.dtype.kind == "i" else 1.0)
                camada_n += k
            if fonte_v is not None:                            # 1.7: o som do video onde o show nao toca
                video = fonte_v.ler(n1 - n0)
                w = 1.0 - toc.cobertura(n0, n1)
                gv = np.full(n1 - n0, g_v)
                for o0, o1, gi in ganhos_v:
                    a, b = max(n0, o0), min(n1, o1)
                    if b > a:
                        gv[a - n0:b - n0] = gi
                y, k, kv = aplicar_original(y, n0, w, video, gv, _escala(y) if y.dtype.kind == "i" else 1.0)
                mexidas_v += k
                so_video += kv
            grav.escrever(y)
            n0 = n1
            if time.monotonic() - t_prog > 1.0:
                t_prog = time.monotonic()
                prog(30 + min(60, int(60 * n0 / total)))
        grav.fechar()
        conferido = md5_do_audio(saida, bits, ferr, cancelar) == grav.md5.hexdigest()
        if not conferido:
            raise RuntimeError(tr("O FLAC gravado não confere com o áudio montado (disco cheio ou com defeito?)."))
        ok = True
    except (BrokenPipeError, OSError):
        if cancelar.is_set():
            raise da.Cancelado()
        raise RuntimeError(tr("O FFmpeg falhou ao gravar o FLAC da dublagem:\n%s") % "")
    finally:
        if fonte_v is not None:
            fonte_v.fechar()
        if not ok:
            grav.abortar()
            if os.path.exists(saida):
                try:
                    os.remove(saida)
                except OSError:
                    pass
    iguais, trans = toc.contagem() if copia else (0, 0)
    if rel_v is not None:
        rel_v = dict(rel_v, preenchidas=int(so_video), misturadas=int(max(0, mexidas_v - so_video)),
                     sr=int(m.sr))
    prog(100)
    return {"exata": m.exata, "md5_master": m.md5, "amostras_master": int(len(m.pcm)), "sr": m.sr, "canais": m.canais,
            "bits_master": m.bits, "bits": bits, "copia_exata": bool(copia),
            "identicas": max(0, int(iguais) - alteradas - camada_n),
            "transicao": int(trans), "alteradas_por_fade": int(alteradas), "total": int(toc.total),
            "conferido": bool(conferido), "deslocamento": m.deslocamento, "pedacos": len(toc.P),
            "codec": m.codec, "aviso": m.aviso, "camadas": [r[4] for r in regioes],
            "alteradas_por_camada": int(camada_n), "original": rel_v, "reamostrada": not toc.exato,
            "transicao_s": toc.F / float(m.sr)}
