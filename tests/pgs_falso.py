# SPDX-License-Identifier: MIT
"""
1.6.9: legendas PGS de mentira para os testes (o FFmpeg le PGS, mas nao grava). Cada fala e uma imagem com
"letras" de blocos (indice 1 = branco, 2 = contorno preto, 0 = transparente), em comeco de epoca, e um conjunto que
apaga no fim. Opcionalmente uma fala em DOIS objetos (duas linhas) e uma fala em estado NORMAL que reaproveita a
paleta/janela do conjunto de antes (o caso que o recorte precisa completar).
"""
import os
import struct
import subprocess

import numpy as np

PCS, WDS, PDS, ODS, END = 0x16, 0x17, 0x14, 0x15, 0x80


def seg(tipo, pts, dados, dts=None):
    pts = int(round(pts * 90000))
    return b"PG" + struct.pack(">IIBH", pts, pts if dts is None else dts, tipo, len(dados)) + dados


def rle(img):
    out = bytearray()
    for linha in img:
        x, w = 0, len(linha)
        while x < w:
            c, n = int(linha[x]), 1
            while x + n < w and linha[x + n] == c and n < 16383:
                n += 1
            if c and n <= 2:
                out += bytes([c]) * n
            elif c == 0:
                out += bytes([0, n]) if n < 64 else bytes([0, 0x40 | (n >> 8), n & 0xFF])
            else:
                out += bytes([0, 0x80 | n, c]) if n < 64 else bytes([0, 0xC0 | (n >> 8), n & 0xFF, c])
            x += n
        out += b"\x00\x00"
    return bytes(out)


def imagem_da_fala(k, w=240, h=36):
    """Uma 'linha de texto' sorteada (a semente e o numero da fala): blocos brancos com contorno preto."""
    rs = np.random.RandomState(1000 + k)
    img = np.zeros((h, w), np.uint8)
    x = 4
    while x < w - 16:
        lw = rs.randint(6, 14)
        if rs.rand() < 0.85:
            img[6:h - 6, x:x + lw] = 2
            img[8:h - 8, x + 2:x + lw - 2] = 1
        x += lw + rs.randint(2, 6)
    return img


PALETA = struct.pack(">BB", 0, 0) + bytes([1, 235, 128, 128, 255]) + bytes([2, 16, 128, 128, 255])


def pcs(numero, estado, objetos, largura=1920, altura=1080, so_paleta=0):
    d = struct.pack(">HHBHBBBB", largura, altura, 0x10, numero, estado, so_paleta, 0, len(objetos))
    for oid, x, y in objetos:
        d += struct.pack(">HBBHH", oid, 0, 0, x, y)
    return d


def wds(x, y, w, h):
    return struct.pack(">BBHHHH", 1, 0, x, y, w, h)


def ods(oid, img):
    corpo = rle(img)
    h, w = img.shape
    return struct.pack(">HBB", oid, 0, 0xC0) + struct.pack(">I", len(corpo) + 4)[1:] + struct.pack(">HH", w, h) + corpo


def sup(falas, largura=1920, altura=1080, normal_na=None, duas_linhas_na=None):
    """
    falas: [(ini, fim)] -> bytes do .sup. A fala `duas_linhas_na` vai em dois objetos; a fala `normal_na` vem em
    estado NORMAL, sem PDS/WDS proprios (usa os da fala de antes; a de antes NAO pode ter apagado a epoca).
    """
    out = bytearray()
    n = 0
    for k, (a, b) in enumerate(falas):
        img = imagem_da_fala(k)
        h, w = img.shape
        x, y = (largura - w) // 2, altura - 120
        if k == duas_linhas_na:
            img2 = imagem_da_fala(k + 500)
            objs = [(0, x, y - 50), (1, x, y)]
            corpo = (seg(PCS, a, pcs(n, 0x80, objs, largura, altura)) + seg(WDS, a, wds(x, y - 50, w, h + 50)) +
                     seg(PDS, a, PALETA) + seg(ODS, a, ods(0, img2)) + seg(ODS, a, ods(1, img)) + seg(END, a, b""))
        elif k == normal_na:
            corpo = (seg(PCS, a, pcs(n, 0x00, [(0, x, y)], largura, altura)) + seg(ODS, a, ods(0, img)) +
                     seg(END, a, b""))
        else:
            corpo = (seg(PCS, a, pcs(n, 0x80, [(0, x, y)], largura, altura)) + seg(WDS, a, wds(x, y, w, h)) +
                     seg(PDS, a, PALETA) + seg(ODS, a, ods(0, img)) + seg(END, a, b""))
        out += corpo
        n += 1
        out += seg(PCS, b, pcs(n, 0x00, [], largura, altura)) + seg(WDS, b, wds(x, y, w, h)) + seg(END, b, b"")
        n += 1
    return bytes(out)


def filme_com_pgs(pasta, nome, sup_bytes, dur=60.0, video=True):
    """Um MKV com video preto (opcional), um som e a faixa PGS (copiada do .sup)."""
    caminho_sup = os.path.join(pasta, nome + ".sup")
    with open(caminho_sup, "wb") as f:
        # um conjunto vazio em 0 s: sem ele, o FFmpeg levaria a 1a fala para o zero ao juntar (cada entrada e levada
        # para comecar no zero), e os tempos do MKV nao seriam os do .sup
        f.write(seg(PCS, 0, pcs(0, 0x80, [])) + seg(END, 0, b"") + sup_bytes)
    saida = os.path.join(pasta, nome + ".mkv")
    cmd = ["ffmpeg", "-v", "error", "-y"]
    if video:
        cmd += ["-f", "lavfi", "-i", "color=c=black:s=1920x1080:r=24:d=%g" % dur]
    cmd += ["-f", "lavfi", "-i", "sine=f=440:d=%g" % dur, "-i", caminho_sup]
    n = 1 if video else 0
    cmd += (["-map", "0:v"] if video else []) + ["-map", "%d:a" % n, "-map", "%d:s" % (n + 1)]
    cmd += (["-c:v", "mpeg4", "-q:v", "20"] if video else []) + ["-c:a", "flac", "-c:s", "copy",
                                                                 "-metadata:s:s:0", "language=eng", saida]
    subprocess.run(cmd, check=True)
    return saida
