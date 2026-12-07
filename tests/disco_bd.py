# SPDX-License-Identifier: MIT
# -*- coding: utf-8 -*-
"""
Blu-rays de teste: escreve playlists (.mpls) e gera clipes .m2ts com o FFmpeg (H.264 + LPCM + AC-3...).

Os clipes tem marcas para medir a sincronia: um quadro branco no comeco de cada segundo do clipe e um bipe de
10 ms no mesmo instante. O "segundo" e o numero do clipe vezes 100 + o segundo (ver `marca_do_quadro`), para
saber de qual clipe veio cada quadro no MKV.

O escritor de MPLS segue o mesmo formato que o EternalRemux le; ele foi conferido com a libbluray (no ambiente
do Claude: `bdref`, que imprime o que a libbluray entende de cada playlist).
"""
import os
import shutil
import struct
import subprocess
from pathlib import Path

FFMPEG = os.environ.get("ETERNALREMUX_FFMPEG", "ffmpeg")

# codigos do Blu-ray
H264, MPEG2, LPCM, AC3, DTS, TRUEHD, PGS = 0x1B, 0x02, 0x80, 0x81, 0x82, 0x83, 0x90


def tem_ffmpeg():
    return shutil.which(FFMPEG) is not None or os.path.isfile(FFMPEG)


# ----------------------------------------------------------------- MPLS
def _faixa(pid, codificacao, formato=0, taxa=0, idioma="und", tipo=1):
    entrada = struct.pack(">BBH", 9, tipo, pid) + b"\0" * 6
    if codificacao in (0x01, 0x02, 0x1B, 0xEA, 0x24):
        atrib = struct.pack(">BBB", 5, codificacao, (formato << 4) | taxa) + b"\0" * 3
    elif codificacao in (0x90, 0x91):
        atrib = struct.pack(">BB", 5, codificacao) + idioma.encode("ascii")[:3].ljust(3, b" ") + b"\0"
    else:
        atrib = struct.pack(">BBB", 5, codificacao, (formato << 4) | taxa) + idioma.encode("ascii")[:3].ljust(3, b" ")
    return entrada + atrib


def _stn(faixas):
    """faixas: lista de dicts {grupo, pid, cod, formato, taxa, idioma} (grupos: video, audio, legenda)."""
    grupos = {"video": [], "audio": [], "legenda": [], "menu": []}
    for f in faixas:
        grupos[f["grupo"]].append(_faixa(f["pid"], f["cod"], f.get("formato", 0), f.get("taxa", 0),
                                         f.get("idioma", "und"), f.get("tipo", 1)))
    corpo = b"\0\0" + bytes([len(grupos["video"]), len(grupos["audio"]), len(grupos["legenda"]),
                             len(grupos["menu"]), 0, 0, 0, 0]) + b"\0" * 4
    corpo += b"".join(grupos["video"] + grupos["audio"] + grupos["legenda"] + grupos["menu"])
    return struct.pack(">H", len(corpo)) + corpo


def _item(it):
    angulos = it.get("angulos", [])
    corpo = it["clipe"].encode("ascii") + b"M2TS"
    corpo += struct.pack(">H", ((1 if angulos else 0) << 4) | it.get("conexao", 1))
    corpo += struct.pack(">BII", 0, it["entrada"], it["saida"]) + b"\0" * 8 + b"\0\0\0\0"
    if angulos:
        corpo += struct.pack(">BB", 1 + len(angulos), 0)
        for a in angulos:
            corpo += a.encode("ascii") + b"M2TS" + b"\0"
    corpo += _stn(it["faixas"])
    return struct.pack(">H", len(corpo)) + corpo


def mpls(itens, marcas=(), versao="0200"):
    """
    itens: [{clipe, entrada, saida (45 kHz), conexao, angulos, faixas}]
    marcas: [(tipo, indice_do_item, tempo_45khz)]
    """
    app = struct.pack(">IBBH", 14, 0, 1, 0) + b"\0" * 8 + b"\0\0"
    corpo_pl = struct.pack(">HHH", 0, len(itens), 0) + b"".join(_item(it) for it in itens)
    lista = struct.pack(">I", len(corpo_pl)) + corpo_pl
    corpo_m = struct.pack(">H", len(marcas)) + b"".join(
        struct.pack(">BBHIHI", 0, t, i, tempo, 0xFFFF, 0) for t, i, tempo in marcas)
    m = struct.pack(">I", len(corpo_m)) + corpo_m
    pos_lista = 40 + len(app)
    pos_marcas = pos_lista + len(lista)
    cab = b"MPLS" + versao.encode("ascii") + struct.pack(">III", pos_lista, pos_marcas, 0) + b"\0" * 20
    return cab + app + lista + m


# ----------------------------------------------------------------- clipes
def marca_do_quadro(numero_clipe, segundo):
    return numero_clipe * 100 + segundo


def gerar_clipe(destino, numero, duracao=6, fps=25, inicio=600.0, audio=("lpcm24",), video="h264",
                tamanho="320x240", pids_audio=None, ordem=None):
    """
    Um .m2ts com video (quadro branco no comeco de cada segundo) e as faixas de audio pedidas
    (lpcm16, lpcm24, lpcm24_51, ac3), todas com bipe no comeco de cada segundo. `inicio`: horario (s) do
    primeiro quadro no relogio do clipe (como no disco, normalmente 600 s ou perto).
    `ordem`: ordem dos fluxos no arquivo (indices: 0 = video, 1.. = audios), para testar PMT em outra ordem.
    """
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    brilho = "if(lt(mod(N,%d),1),235,16)" % fps
    entradas = ["-f", "lavfi", "-i", "nullsrc=s=%s:r=%d:d=%s,geq=lum='%s':cb=128:cr=128,format=yuv420p"
                % (tamanho, fps, duracao, brilho)]
    bipe = "if(lt(mod(t,1),0.01),0.6*sin(2*PI*%d*t),0)"
    cods, extra = [], []
    for k, a in enumerate(audio):
        canais = 6 if a.endswith("_51") else 2
        expr = "|".join([bipe % (800 + 200 * k)] * canais)
        entradas += ["-f", "lavfi", "-i", "aevalsrc='%s':s=48000:d=%s" % (expr, duracao)]
        if a.startswith("lpcm"):
            bits = 16 if a.startswith("lpcm16") else 24
            cods.append(["-c:a:%d" % k, "pcm_bluray", "-sample_fmt:a:%d" % k, "s16" if bits == 16 else "s32"])
        elif a == "ac3":
            cods.append(["-c:a:%d" % k, "ac3", "-b:a:%d" % k, "192k"])
        else:
            raise ValueError(a)
    n = 1 + len(audio)
    ordem = list(ordem) if ordem else list(range(n))
    pids = [0x1011] + list(pids_audio or [0x1100 + k for k in range(len(audio))])
    cmd = [FFMPEG, "-hide_banner", "-v", "error", "-y"] + entradas
    for i in ordem:
        cmd += ["-map", "%d:0" % i]
    # H.264: GOP fechado de 1 s. MPEG-2: GOP ABERTO de meio segundo (como nos DVDs), sem quadro-chave extra
    vcod = (["-c:v", "libx264", "-preset", "ultrafast", "-g", str(fps), "-bf", "2", "-x264-params",
             "keyint=%d:min-keyint=%d:scenecut=0:open-gop=0" % (fps, fps)] if video == "h264" else
            ["-c:v", "mpeg2video", "-g", str(fps // 2), "-bf", "2", "-q:v", "6", "-sc_threshold", "1000000000"])
    # os -c:a:k acima usam a numeracao dos audios na SAIDA: reordena junto
    saida_audio = [i - 1 for i in ordem if i > 0]
    for pos, k in enumerate(saida_audio):
        par = cods[k]
        par = [p.replace(":a:%d" % k, ":a:%d" % pos) for p in par]
        extra += par
    sid = []
    for pos, i in enumerate(ordem):
        sid += ["-streamid", "%d:%d" % (pos, pids[i])]
    cmd += vcod + extra + sid + ["-output_ts_offset", "%.6f" % inicio, "-muxdelay", "0",
                                 "-f", "mpegts", "-mpegts_m2ts_mode", "1", str(destino)]
    subprocess.run(cmd, check=True)
    return destino


def faixas_stn(audio=("lpcm24",), idiomas=None, pids_audio=None, fps=25, com_legenda=None):
    idiomas = list(idiomas or ["por"] * len(audio))
    taxa = {24: 2, 25: 3, 50: 6}.get(fps, 3)
    fx = [{"grupo": "video", "pid": 0x1011, "cod": H264, "formato": 6, "taxa": taxa}]
    for k, a in enumerate(audio):
        cod = LPCM if a.startswith("lpcm") else AC3
        fx.append({"grupo": "audio", "pid": (pids_audio or [0x1100 + j for j in range(len(audio))])[k],
                   "cod": cod, "formato": 6 if a.endswith("_51") or a == "ac3" else 3, "taxa": 1,
                   "idioma": idiomas[k]})
    if com_legenda:
        fx.append({"grupo": "legenda", "pid": 0x1200, "cod": PGS, "idioma": com_legenda})
    return fx


def preparar_pastas(raiz):
    raiz = Path(raiz)
    for p in ("BDMV/PLAYLIST", "BDMV/STREAM", "BDMV/CLIPINF", "BDMV/BACKUP/PLAYLIST"):
        (raiz / p).mkdir(parents=True, exist_ok=True)
    return raiz


def salvar_mpls(raiz, nome, dados, backup=True):
    raiz = Path(raiz)
    (raiz / "BDMV" / "PLAYLIST" / (nome + ".mpls")).write_bytes(dados)
    if backup:
        (raiz / "BDMV" / "BACKUP" / "PLAYLIST" / (nome + ".mpls")).write_bytes(dados)


def T(segundos):
    """segundos -> ticks de 45 kHz"""
    return int(round(segundos * 45000))


def disco_padrao(raiz):
    """
    Um disco com o que costuma aparecer:
      clipes 00001 e 00002 (videos A e B, relogios independentes: 600 s e 1000 s), mesmas faixas
      (LPCM 24 bits por + AC-3 eng); clipe 00003 com LPCM 16 bits 5.1; clipe 00009 curto (vinheta).
      00000.mpls  "assistir tudo": 00001 + 00002, emenda sem continuidade, capitulos em cada clipe e no meio
      00001.mpls  so o 00001        00002.mpls so o 00002 (os dois ja estao na 00000)
      00003.mpls  igual a 00000     00004.mpls trecho do 00003 (comeca 2 s depois, termina 1,5 s antes)
      00005.mpls  vinheta (4 s)     00006.mpls usa 00007.m2ts, que nao existe
      00008.mpls  angulos: 00001 (angulo 1) / 00010 (angulo 2)
    """
    raiz = preparar_pastas(raiz)
    st = raiz / "BDMV" / "STREAM"
    au = ("lpcm24", "ac3")
    gerar_clipe(st / "00001.m2ts", 1, duracao=6, inicio=600.0, audio=au)
    gerar_clipe(st / "00002.m2ts", 2, duracao=5, inicio=1000.0, audio=au)
    gerar_clipe(st / "00003.m2ts", 3, duracao=8, inicio=600.0, audio=("lpcm16_51",))
    gerar_clipe(st / "00009.m2ts", 9, duracao=4, inicio=600.0, audio=("lpcm16",))
    gerar_clipe(st / "00010.m2ts", 10, duracao=6, inicio=600.0, audio=au)
    fx = faixas_stn(au, ["por", "eng"])
    fx3 = faixas_stn(("lpcm16_51",), ["jpn"])
    fx9 = faixas_stn(("lpcm16",), ["und"])
    a = {"clipe": "00001", "entrada": T(600), "saida": T(606), "faixas": fx}
    b = {"clipe": "00002", "entrada": T(1000), "saida": T(1005), "faixas": fx}
    tudo = mpls([a, b], [(1, 0, T(600)), (1, 0, T(603)), (1, 1, T(1000)), (1, 1, T(1004.9999))])
    salvar_mpls(raiz, "00000", tudo)
    salvar_mpls(raiz, "00001", mpls([a], [(1, 0, T(600))]))
    salvar_mpls(raiz, "00002", mpls([b], [(1, 0, T(1000))]))
    salvar_mpls(raiz, "00003", tudo)
    salvar_mpls(raiz, "00004", mpls([{"clipe": "00003", "entrada": T(602), "saida": T(606.5), "faixas": fx3}],
                                    [(1, 0, T(602)), (1, 0, T(604))]))
    salvar_mpls(raiz, "00005", mpls([{"clipe": "00009", "entrada": T(600), "saida": T(604), "faixas": fx9}]))
    salvar_mpls(raiz, "00006", mpls([{"clipe": "00007", "entrada": T(600), "saida": T(640), "faixas": fx9}]))
    salvar_mpls(raiz, "00008", mpls([dict(a, angulos=["00010"])]))
    return raiz


# ----------------------------------------------------------------- medir a sincronia de um arquivo pronto
def flashes(arquivo, ffmpeg=FFMPEG):
    """Horarios (s) dos quadros brancos que comecam uma sequencia branca (o comeco de cada segundo do clipe)."""
    import re
    p = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-i", str(arquivo), "-map", "0:v:0", "-fps_mode",
                        "passthrough", "-vf", "scale=16:16,showinfo", "-f", "null", "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    tempos, antes = [], False
    for l in p.stderr.decode("utf-8", "replace").splitlines():
        m = re.search(r"pts_time:\s*([-\d.]+).*?mean:\[(\d+)", l)
        if m:
            branco = int(m.group(2)) > 128
            if branco and not antes:
                tempos.append(float(m.group(1)))
            antes = branco
    return tempos


def bipes(arquivo, faixa=0, ffmpeg=FFMPEG, ffprobe=None):
    """Horarios (s) do comeco de cada bipe na faixa de audio `faixa` (a:faixa), pelo horario da faixa."""
    import array
    import json
    ffprobe = ffprobe or ffmpeg.replace("ffmpeg", "ffprobe")
    info = json.loads(subprocess.run([ffprobe, "-v", "error", "-select_streams", "a:%d" % faixa, "-show_entries",
                                      "packet=pts_time", "-read_intervals", "%+#1", "-of", "json", str(arquivo)],
                                     stdout=subprocess.PIPE, check=True).stdout)
    inicio = float(info["packets"][0]["pts_time"])
    p = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", str(arquivo), "-map",
                        "0:a:%d" % faixa, "-ac", "1", "-ar", "48000", "-f", "s16le", "-c:a", "pcm_s16le", "-"],
                       stdout=subprocess.PIPE, check=True)
    a = array.array("h")
    a.frombytes(p.stdout[:len(p.stdout) // 2 * 2])
    tempos, silencio = [], 48000
    for i, x in enumerate(a):
        if abs(x) > 1500:
            if silencio > 24000:
                tempos.append(inicio + i / 48000.0)
            silencio = 0
        else:
            silencio += 1
    return tempos
