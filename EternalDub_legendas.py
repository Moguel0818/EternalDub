# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_legendas.py - 1.6.9: a LEGENDA DOS TRECHOS SEM DUBLAGEM (nada de interface grafica).

Onde a dublagem nao tem um trecho do filme (censura, corte diferente), o EternalDub poe o audio original (1.6.8).
Este modulo faz a legenda desses trechos: das falas de uma legenda do filme (ou de uma legenda externa), so as que
caem nos trechos sem dublagem, nos tempos dela; cada uma pode ganhar uma traducao digitada pela pessoa. Duas faixas
podem sair dai, ambas forcadas (aparecem sozinhas, so nesses trechos):
  * a TRADUCAO (texto, SRT): a traducao de cada fala; uma fala de texto ainda sem traducao vai com o texto original;
    uma fala em imagem (PGS) sem traducao fica de fora;
  * o ORIGINAL so nesses trechos: num PGS (legenda em imagem do Blu-ray), os proprios pacotes do disco, copiados
    sem mudar nada (as imagens ficam identicas); numa legenda de texto, o texto de cada fala (SRT).

Leitura:
  * legendas de texto (SubRip, ASS/SSA, WebVTT, mov_text...): o FFmpeg converte para SRT (o texto e os tempos; os
    estilos do ASS ficam de fora) e as falas sao lidas daqui;
  * PGS (hdmv_pgs_subtitle): o FFmpeg copia a faixa para um .sup (sem decodificar) e os segmentos sao lidos aqui:
    PCS (composicao), WDS (janelas), PDS (paleta), ODS (imagem, RLE), END. Cada fala comeca num conjunto que mostra
    objetos e acaba no conjunto seguinte (que apaga ou troca a imagem). A imagem de cada fala e montada (objetos nas
    posicoes da composicao, paleta YCbCr -> RGB) so para a pessoa ler e traduzir.
  * VobSub (DVD) e DVB: ainda nao (o editor avisa).

Os tempos sao os da linha do tempo da analise (o comeco do arquivo e o zero, como o FFmpeg le ao juntar), os mesmos
dos trechos sem dublagem (core.buracos).
"""
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from collections import OrderedDict
from pathlib import Path

import numpy as np

from EternalDub_i18n import tr

VERSAO_LEGENDAS = "1.7.0"

CODECS_TEXTO = ("subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "microdvd", "subviewer", "jacosub",
                "sami", "realtext", "mpl2", "pjs", "vplayer", "stl", "eia_608")
CODEC_PGS = "hdmv_pgs_subtitle"
CRIAR_SEM_JANELA = 0x08000000 if sys.platform == "win32" else 0

FRACAO_MIN = 0.5           # uma fala entra se pelo menos metade dela cai num trecho sem dublagem...
SOBRA_MIN_S = 1.0          # ... ou se pelo menos 1 s dela cai la
MARGEM_LISTA_S = 2.0       # o editor tambem mostra (desmarcadas) as falas a ate 2 s de um trecho

PCS, WDS, PDS, ODS, END = 0x16, 0x17, 0x14, 0x15, 0x80
EPOCA, PONTO, NORMAL = 0x80, 0x40, 0x00          # estado da composicao: comeco de epoca, ponto de aquisicao


class LegendaNaoSuportada(Exception):
    pass


# ----------------------------------------------------------------- falas
class Fala:
    """
    Uma fala da legenda de origem: ini/fim (s), texto (legenda de texto) ou imagem (RGBA, PGS).
    1.6.10: a imagem de uma fala PGS so e montada quando alguem a pede (fazer_imagem, uma vez; as copias da mesma
    fala dividem o resultado). Um episodio tem centenas de falas e o editor mostra so as perto dos trechos sem
    dublagem: montar todas (RLE em Python) levava segundos a cada abertura. em_imagem diz se a fala e imagem sem
    precisar monta-la.
    """
    __slots__ = ("ini", "fim", "texto", "_imagem", "_fazer", "conj")

    def __init__(self, ini, fim, texto="", imagem=None, conj=None, fazer_imagem=None):
        self.ini, self.fim, self.texto, self.conj = float(ini), float(fim), texto, conj
        self._imagem, self._fazer = imagem, fazer_imagem

    @property
    def imagem(self):
        if self._imagem is None and self._fazer is not None:
            self._imagem = self._fazer()
            self._fazer = None
        return self._imagem

    @imagem.setter
    def imagem(self, valor):
        self._imagem, self._fazer = valor, None

    @property
    def em_imagem(self):
        return self._imagem is not None or self._fazer is not None

    def copia(self, desloc=0.0):
        """A mesma fala deslocada `desloc` s (a imagem, montada ou nao, e dividida)."""
        f = Fala(self.ini + desloc, self.fim + desloc, self.texto, self._imagem, self.conj, self._fazer)
        return f

    def chave(self):
        """Identidade da fala entre aberturas (a traducao fica presa a ela): os tempos em ms."""
        return "%d-%d" % (int(round(self.ini * 1000)), int(round(self.fim * 1000)))

    def __repr__(self):
        return "Fala(%.3f, %.3f, %r)" % (self.ini, self.fim, "<imagem>" if self.em_imagem else self.texto)


# ----------------------------------------------------------------- SRT
_TEMPO = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")


def _segundos(m):
    h, mi, s, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def ler_srt(texto):
    """Falas de um SRT (texto ja decodificado). Blocos sem tempo valido sao ignorados."""
    falas = []
    blocos = re.split(r"\r?\n[ \t]*\r?\n", texto.replace("﻿", "").strip())
    for b in blocos:
        linhas = [l for l in b.splitlines()]
        for i, l in enumerate(linhas):
            if "-->" in l:
                a, _, c = l.partition("-->")
                ma, mc = _TEMPO.search(a), _TEMPO.search(c)
                if ma and mc:
                    t = "\n".join(x.rstrip() for x in linhas[i + 1:]).strip("\n")
                    if t.strip():
                        falas.append(Fala(_segundos(ma), _segundos(mc), t))
                break
    falas.sort(key=lambda f: (f.ini, f.fim))
    return falas


def tempo_srt(s):
    ms = int(round(max(0.0, s) * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def escrever_srt(itens):
    """itens: [(ini, fim, texto)] -> texto SRT (CRLF), numerado em ordem."""
    out = []
    for n, (a, b, t) in enumerate(sorted(itens, key=lambda x: (x[0], x[1])), 1):
        t = "\r\n".join(l.rstrip() for l in str(t).strip().splitlines() if l.strip())
        out.append("%d\r\n%s --> %s\r\n%s\r\n" % (n, tempo_srt(a), tempo_srt(b), t))
    return "\r\n".join(out)


# ----------------------------------------------------------------- PGS (.sup)
class Segmento:
    __slots__ = ("tipo", "pts", "dts", "dados")

    def __init__(self, tipo, pts, dts, dados):
        self.tipo, self.pts, self.dts, self.dados = tipo, pts, dts, dados

    def bruto(self):
        return b"PG" + struct.pack(">IIBH", self.pts & 0xFFFFFFFF, self.dts & 0xFFFFFFFF, self.tipo,
                                   len(self.dados)) + self.dados


def ler_sup(dados):
    """Segmentos de um .sup (PGS). Para no primeiro pedaco que nao e um segmento (arquivo cortado)."""
    segs, i, n = [], 0, len(dados)
    while i + 13 <= n:
        if dados[i:i + 2] != b"PG":
            raise LegendaNaoSuportada(tr("O arquivo não é uma legenda PGS válida (posição %d).") % i)
        pts, dts, tipo, tam = struct.unpack(">IIBH", dados[i + 2:i + 13])
        if i + 13 + tam > n:
            break
        segs.append(Segmento(tipo, pts, dts, bytes(dados[i + 13:i + 13 + tam])))
        i += 13 + tam
    return segs


class Composicao:
    """Um PCS lido: tamanho do video, numero/estado, paleta e os objetos mostrados [(obj, janela, x, y, corte)]."""

    def __init__(self, dados):
        (self.largura, self.altura, self.fps, self.numero, self.estado, self.so_paleta, self.paleta,
         n) = struct.unpack(">HHBHBBBB", dados[:11])
        self.objetos, i = [], 11
        for _ in range(n):
            oid, jan, flag, x, y = struct.unpack(">HBBHH", dados[i:i + 8])
            i += 8
            corte = None
            if flag & 0x80:
                corte = struct.unpack(">HHHH", dados[i:i + 8])
                i += 8
            self.objetos.append((oid, jan, x, y, corte))


class Conjunto:
    """Um conjunto de exibicao (display set): do PCS ate o END."""

    def __init__(self, segs):
        self.segs = segs
        self.pcs = Composicao(segs[0].dados)
        self.pts = segs[0].pts

    def tem(self, tipo):
        return any(s.tipo == tipo for s in self.segs)


def conjuntos_pgs(segs):
    """Agrupa os segmentos em conjuntos (PCS ... END). Segmentos fora de um conjunto sao ignorados."""
    out, atual = [], None
    for s in segs:
        if s.tipo == PCS:
            atual = [s]
        elif atual is not None:
            atual.append(s)
            if s.tipo == END:
                out.append(Conjunto(atual))
                atual = None
    if atual:                                           # sem END no fim do arquivo: fecha assim mesmo
        out.append(Conjunto(atual))
    return out


def decodificar_rle(dados, largura, altura):
    """A imagem de um objeto PGS (indices da paleta, altura x largura) a partir do RLE."""
    img = np.zeros((altura, largura), np.uint8)
    x = y = 0
    i, n = 0, len(dados)
    while i < n and y < altura:
        b = dados[i]
        i += 1
        if b:
            if x < largura:
                img[y, x] = b
            x += 1
            continue
        if i >= n:
            break
        f = dados[i]
        i += 1
        if f == 0:                                      # fim da linha
            x, y = 0, y + 1
            continue
        tipo = f >> 6
        cont = f & 0x3F
        if tipo & 1:                                    # contagem de 14 bits
            if i >= n:
                break
            cont = (cont << 8) | dados[i]
            i += 1
        cor = 0
        if tipo & 2:
            if i >= n:
                break
            cor = dados[i]
            i += 1
        if cor and y < altura:
            img[y, x:min(largura, x + cont)] = cor
        x += cont
    return img


def paleta_rgba(dados, hd=True):
    """Tabela de 256 cores RGBA (uint8) de um PDS. Cores YCbCr em faixa limitada (BT.709 no HD, BT.601 no SD)."""
    tab = np.zeros((256, 4), np.uint8)
    i = 2
    while i + 5 <= len(dados):
        k, y, cr, cb, a = dados[i:i + 5]
        i += 5
        yy = 1.164 * (y - 16)
        if hd:
            r, g, b = yy + 1.793 * (cr - 128), yy - 0.213 * (cb - 128) - 0.533 * (cr - 128), yy + 2.112 * (cb - 128)
        else:
            r, g, b = yy + 1.596 * (cr - 128), yy - 0.391 * (cb - 128) - 0.813 * (cr - 128), yy + 2.018 * (cb - 128)
        tab[k] = [int(np.clip(round(r), 0, 255)), int(np.clip(round(g), 0, 255)), int(np.clip(round(b), 0, 255)), a]
    return tab


class _Epoca:
    """
    O que vale dentro de uma epoca PGS: objetos, paletas e janelas (os segmentos originais). 1.6.10: so o bruto;
    a imagem de um objeto e decodificada quando alguem pede (_objeto_decodificado), e uma vez so.
    """

    def __init__(self):
        self.ods = {}            # id -> [segmentos ODS] (o objeto inteiro, como veio)
        self.pds = {}            # id da paleta -> segmento PDS
        self.wds = None          # ultimo segmento WDS

    def foto(self):
        """O estado de agora (copia rasa: os segmentos sao divididos, nunca alterados)."""
        e = _Epoca()
        e.ods, e.pds, e.wds = dict(self.ods), dict(self.pds), self.wds
        return e

    def aplicar(self, conj, hd=True):
        pedacos = {}
        for s in conj.segs:
            if s.tipo == PDS:
                self.pds[s.dados[0]] = s
            elif s.tipo == WDS:
                self.wds = s
            elif s.tipo == ODS:
                oid, _ver, seq = struct.unpack(">HBB", s.dados[:4])
                if seq & 0x80:                           # primeiro pedaco do objeto
                    pedacos[oid] = [s]
                elif oid in pedacos:
                    pedacos[oid].append(s)
                else:
                    continue
                if seq & 0x40:                           # ultimo pedaco: o objeto esta inteiro
                    self.ods[oid] = pedacos.pop(oid)

    def imagem(self, pcs, hd, cache=None):
        """A composicao montada (RGBA) recortada em volta dos objetos, e a posicao (x, y) do recorte."""
        tab = paleta_rgba(self.pds[pcs.paleta].dados, hd) if pcs.paleta in self.pds else None
        if tab is None:
            return None, None
        caixas = []
        for oid, _jan, x, y, corte in pcs.objetos:
            idx = _objeto_decodificado(self.ods.get(oid), {} if cache is None else cache)
            if idx is None:
                continue
            if corte is not None:
                cx, cy, cw, ch = corte
                idx = idx[cy:cy + ch, cx:cx + cw]
            caixas.append((x, y, idx))
        if not caixas:
            return None, None
        x0 = min(c[0] for c in caixas)
        y0 = min(c[1] for c in caixas)
        x1 = max(c[0] + c[2].shape[1] for c in caixas)
        y1 = max(c[1] + c[2].shape[0] for c in caixas)
        img = np.zeros((y1 - y0, x1 - x0, 4), np.uint8)
        for x, y, idx in caixas:
            rgba = tab[idx]
            alvo = img[y - y0:y - y0 + idx.shape[0], x - x0:x - x0 + idx.shape[1]]
            a = rgba[..., 3:4].astype(np.float32) / 255.0
            alvo[...] = (rgba.astype(np.float32) * a + alvo.astype(np.float32) * (1 - a)).astype(np.uint8)
            alvo[..., 3] = np.maximum(alvo[..., 3], rgba[..., 3])
        return img, (x0, y0)


def _objeto_decodificado(segs, cache):
    """Os indices (altura x largura) de um objeto (a lista de segmentos ODS), decodificados uma vez por cache."""
    if not segs:
        return None
    guardado = cache.get(id(segs))
    if guardado is not None and guardado[0] is segs:
        return guardado[1]
    corpo = segs[0].dados[4:]
    w, h = struct.unpack(">HH", corpo[3:7])
    rle = corpo[7:] + b"".join(x.dados[4:] for x in segs[1:])
    idx = decodificar_rle(rle, w, h)
    cache[id(segs)] = (segs, idx)
    return idx


def falas_pgs(conjuntos):
    """
    As falas de um PGS: cada conjunto que mostra objetos comeca uma fala (e acaba a anterior); um conjunto sem objetos
    acaba a fala aberta. Uma troca so de paleta (fade) com os mesmos objetos nao abre outra fala. fala.conj =
    (indice do conjunto que comeca, indice do que acaba ou None).
    """
    hd = True
    falas, epoca, aberta = [], _Epoca(), None
    cache = {}                                            # objetos ja decodificados (divididos entre as falas)

    def fazer(foto, pcs, hd):
        return lambda: foto.imagem(pcs, hd, cache)[0]
    for i, c in enumerate(conjuntos):
        hd = c.pcs.altura > 576
        if c.pcs.estado & EPOCA:
            epoca = _Epoca()
        epoca.aplicar(c, hd)
        objs = [(o[0], o[2], o[3], o[4]) for o in c.pcs.objetos]
        if aberta is not None:
            if objs and c.pcs.so_paleta and objs == aberta[1]:
                continue                                  # so a paleta mudou (fade): a mesma fala
            f = aberta[0]
            f.fim = c.pts / 90000.0
            f.conj = (f.conj[0], i)
            aberta = None
        if objs:                                          # a imagem: so quando alguem pedir (Fala.imagem)
            f = Fala(c.pts / 90000.0, c.pts / 90000.0, conj=(i, None), fazer_imagem=fazer(epoca.foto(), c.pcs, hd))
            falas.append(f)
            aberta = (f, objs)
    if aberta is not None:                                # a ultima fala sem fim: 5 s
        aberta[0].fim = aberta[0].ini + 5.0
    return [f for f in falas if f.fim > f.ini]


def _pcs_bruto(pcs, numero, estado, objetos=True):
    """Os bytes de um PCS com outro numero/estado (e sem os objetos, se objetos=False)."""
    cab = struct.pack(">HHBHBBB", pcs.largura, pcs.altura, pcs.fps, numero & 0xFFFF, estado,
                      0, pcs.paleta)
    if not objetos:
        return cab + b"\x00"
    corpo = b""
    for oid, jan, x, y, corte in pcs.objetos:
        corpo += struct.pack(">HBBHH", oid, jan, 0x80 if corte else 0, x, y)
        if corte:
            corpo += struct.pack(">HHHH", *corte)
    return cab + struct.pack(">B", len(pcs.objetos)) + corpo


def recortar_pgs(conjuntos, falas, desloc=0.0):
    """
    Um .sup so com as falas `falas` (de falas_pgs sobre os mesmos `conjuntos`), com os segmentos ORIGINAIS: cada fala
    entra completa (se o conjunto dela depende de objetos/paleta de antes, eles entram copiados dos conjuntos de
    antes, e ela vira comeco de epoca) e acaba num conjunto que apaga a tela no fim dela (o original, se ele so
    apaga; senao um feito aqui, so com PCS + WDS + END). Um conjunto vazio em 0 s abre o arquivo: assim o FFmpeg nao
    leva a primeira fala para o zero ao juntar (cada entrada e levada para comecar no zero).
    desloc (s): quanto as falas foram deslocadas em relacao aos conjuntos (o atraso de uma legenda externa); os
    tempos gravados sao os dos conjuntos (o atraso entra de novo ao juntar).
    """
    if not conjuntos:
        return b""
    out = bytearray()
    p0 = conjuntos[0].pcs
    out += Segmento(PCS, 0, 0, _pcs_bruto(p0, 0, EPOCA, objetos=False)).bruto()
    out += Segmento(END, 0, 0, b"").bruto()
    numero = 1
    epocas = []                                           # o estado da epoca antes de cada conjunto
    ep = _Epoca()
    for c in conjuntos:
        if c.pcs.estado & EPOCA:
            ep = _Epoca()
        antes = _Epoca()
        antes.ods, antes.pds, antes.wds = dict(ep.ods), dict(ep.pds), ep.wds
        epocas.append(antes)
        for s in c.segs:                                  # (so o bruto: sem decodificar de novo)
            if s.tipo == PDS:
                ep.pds[s.dados[0]] = s
            elif s.tipo == WDS:
                ep.wds = s
            elif s.tipo == ODS:
                oid, _v, seq = struct.unpack(">HBB", s.dados[:4])
                if seq & 0x80:
                    ep.ods[oid] = [s]
                elif oid in ep.ods:
                    ep.ods[oid] = ep.ods[oid] + [s]
    for f in sorted(falas, key=lambda x: x.ini):
        i0, i1 = f.conj
        c = conjuntos[i0]
        precisa = {o[0] for o in c.pcs.objetos}
        if c.pcs.estado & (EPOCA | PONTO):                # o conjunto ja traz tudo: os segmentos como vieram
            for s in c.segs:
                out += s.bruto()
        else:                                             # monta o conjunto inteiro com o que ja valia
            ep = epocas[i0]
            pts, dts = c.segs[0].pts, c.segs[0].dts
            out += Segmento(PCS, pts, dts, _pcs_bruto(c.pcs, c.pcs.numero, EPOCA)).bruto()
            wds = next((s for s in c.segs if s.tipo == WDS), ep.wds)
            if wds is not None:
                out += Segmento(WDS, pts, dts, wds.dados).bruto()
            pds = next((s for s in c.segs if s.tipo == PDS), ep.pds.get(c.pcs.paleta))
            if pds is not None:
                out += Segmento(PDS, pts, dts, pds.dados).bruto()
            for oid in sorted(precisa):
                segs = [s for s in c.segs if s.tipo == ODS and struct.unpack(">H", s.dados[:2])[0] == oid] or \
                    ep.ods.get(oid, [])
                for s in segs:
                    out += Segmento(ODS, pts, dts, s.dados).bruto()
            out += Segmento(END, pts, dts, b"").bruto()
        numero = max(numero, c.pcs.numero) + 1
        fim_pts = int(round((f.fim - desloc) * 90000))
        apaga = conjuntos[i1] if i1 is not None and i1 < len(conjuntos) else None
        if apaga is not None and not apaga.pcs.objetos and apaga.pts == fim_pts:
            for s in apaga.segs:
                out += s.bruto()
        else:
            out += Segmento(PCS, fim_pts, fim_pts, _pcs_bruto(c.pcs, numero, NORMAL, objetos=False)).bruto()
            wds = next((s for s in c.segs if s.tipo == WDS), epocas[i0].wds)
            if wds is not None:
                out += Segmento(WDS, fim_pts, fim_pts, wds.dados).bruto()
            out += Segmento(END, fim_pts, fim_pts, b"").bruto()
            numero += 1
    return bytes(out)


# ----------------------------------------------------------------- leitura direta do MKV pelo indice (1.6.10)
# Para tirar UMA faixa de legenda, o FFmpeg le o MKV inteiro (os blocos de todas as faixas vem misturados): num
# BDRemux sao GBs, e num HD isso leva minutos. O MKV feito pelo mkvmerge (quase todo BDRemux) traz um indice (Cues)
# com a posicao de CADA bloco de legenda e, nas tags de estatistica, quantos blocos cada faixa tem
# (NUMBER_OF_FRAMES). Com os dois, so os blocos da legenda sao lidos (alguns MB, menos de 1 s) e saem os MESMOS
# bytes que o FFmpeg daria (.sup: os segmentos do disco com os tempos em 90 kHz; texto: o SRT). So vale se a conta
# fechar exatamente (cada bloco do indice achado, da faixa certa, e o total igual ao da tag); qualquer duvida
# (arquivo de outro programa, indice incompleto, compressao que nao seja zlib ou "header stripping", blocos
# agrupados) e o FFmpeg le como antes.

class _NaoDa(Exception):
    """O caminho rapido nao serve para este arquivo (o FFmpeg le)."""


_ID_EBML, _ID_DOCTYPE, _ID_SEGMENTO = 0x1A45DFA3, 0x4282, 0x18538067
_ID_SEEKHEAD, _ID_SEEK, _ID_SEEKID, _ID_SEEKPOS = 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC
_ID_INFO, _ID_ESCALA = 0x1549A966, 0x2AD7B1
_ID_TRACKS, _ID_TRACK, _ID_TNUM, _ID_TUID, _ID_TTIPO, _ID_CODEC = 0x1654AE6B, 0xAE, 0xD7, 0x73C5, 0x83, 0x86
_ID_CENCS, _ID_CENC, _ID_CENC_ESCOPO, _ID_CENC_TIPO = 0x6D80, 0x6240, 0x5032, 0x5033
_ID_CCOMP, _ID_CCOMP_ALGO, _ID_CCOMP_AJUSTE = 0x5034, 0x4254, 0x4255
_ID_TAGS, _ID_TAG, _ID_ALVOS, _ID_ALVO_TRACK, _ID_SIMPLETAG, _ID_TAGNOME, _ID_TAGTEXTO = (
    0x1254C367, 0x7373, 0x63C0, 0x63C5, 0x67C8, 0x45A3, 0x4487)
_ID_CUES, _ID_CUEPOINT, _ID_CUETEMPO, _ID_CUEPOS, _ID_CUETRACK, _ID_CUECLUSTER, _ID_CUEREL, _ID_CUEDUR = (
    0x1C53BB6B, 0xBB, 0xB3, 0xB7, 0xF7, 0xF1, 0xF0, 0xB2)
_ID_CLUSTER, _ID_CLUSTER_TEMPO, _ID_SIMPLEBLOCK, _ID_BLOCKGROUP, _ID_BLOCK, _ID_BLOCKDUR = (
    0x1F43B675, 0xE7, 0xA3, 0xA0, 0xA1, 0x9B)
_TIPOS_COM_FLUXO = (0x01, 0x02, 0x11, 0x21)      # video, audio, legenda, metadados: viram fluxos no FFmpeg
_CODEC_MKV = {CODEC_PGS: "S_HDMV/PGS", "subrip": "S_TEXT/UTF8", "srt": "S_TEXT/UTF8"}


def _vint(buf, i, e_id=False):
    """(valor, proxima posicao) de um numero de tamanho variavel do EBML; valor None = tamanho desconhecido."""
    if i >= len(buf):
        raise _NaoDa("fim dos dados")
    x = buf[i]
    n = 1
    m = 0x80
    while n <= 8 and not x & m:
        m >>= 1
        n += 1
    if n > (4 if e_id else 8) or i + n > len(buf):
        raise _NaoDa("numero EBML invalido")
    if e_id:
        return int.from_bytes(buf[i:i + n], "big"), i + n
    v = x & (m - 1)
    tudo_um = v == m - 1
    for c in buf[i + 1:i + n]:
        v = (v << 8) | c
        tudo_um = tudo_um and c == 0xFF
    return (None if tudo_um else v), i + n


def _filhos(buf, ini=0, fim=None):
    """[(id, inicio dos dados, tamanho)] dos elementos de buf[ini:fim]."""
    fim = len(buf) if fim is None else fim
    out, i = [], ini
    while i < fim:
        eid, i = _vint(buf, i, True)
        t, i = _vint(buf, i)
        if t is None or i + t > fim:
            raise _NaoDa("elemento sem tamanho ou cortado")
        out.append((eid, i, t))
        i += t
    return out


def _uint(buf, i, t):
    return int.from_bytes(buf[i:i + t], "big")


class _Arquivo:
    def __init__(self, caminho):
        self.f = open(caminho, "rb")
        self.tamanho = os.fstat(self.f.fileno()).st_size

    def ler(self, pos, n):
        self.f.seek(pos)
        d = self.f.read(n)
        if len(d) != n:
            raise _NaoDa("arquivo menor que o indice")
        return d

    def cabecalho(self, pos):
        """(id, inicio dos dados, tamanho ou None) do elemento em pos."""
        d = self.ler(pos, min(12, self.tamanho - pos))
        eid, i = _vint(d, 0, True)
        t, i = _vint(d, i)
        return eid, pos + i, t

    def elemento(self, pos, esperado, limite=64 << 20):
        eid, ini, t = self.cabecalho(pos)
        if eid != esperado or t is None or t > limite:
            raise _NaoDa("elemento %x inesperado" % eid)
        return self.ler(ini, t)

    def fechar(self):
        self.f.close()


def _estrutura_mkv(a):
    """Info, faixas, tags e indice do MKV: {"seg0", "escala", "faixas": [...], "tags": bytes, "cues": bytes}."""
    eid, ini, t = a.cabecalho(0)
    if eid != _ID_EBML:
        raise _NaoDa("nao e EBML")
    doc = next((bytes(a.ler(ini, t)[j:j + k]) for i_, j, k in _filhos(a.ler(ini, t)) if i_ == _ID_DOCTYPE), b"")
    if doc not in (b"matroska", b"webm"):
        raise _NaoDa("nao e Matroska")
    eid, seg0, tseg = a.cabecalho(ini + t)
    if eid != _ID_SEGMENTO:
        raise _NaoDa("sem segmento")
    fim_seg = a.tamanho if tseg is None else min(a.tamanho, seg0 + tseg)
    pos = {}
    vistos = set()
    fila = []
    p = seg0
    while p < fim_seg:                                   # os elementos do comeco, ate o primeiro Cluster
        eid, ini, t = a.cabecalho(p)
        if eid == _ID_CLUSTER or t is None:
            break
        if eid in (_ID_INFO, _ID_TRACKS, _ID_TAGS, _ID_CUES):
            pos.setdefault(eid, p)
        elif eid == _ID_SEEKHEAD:
            fila.append(p)
        p = ini + t
    while fila:                                          # o que o SeekHead aponta (indice e tags ficam no fim)
        p = fila.pop()
        if p in vistos:
            continue
        vistos.add(p)
        buf = a.elemento(p, _ID_SEEKHEAD)
        for eid, i, t in _filhos(buf):
            if eid != _ID_SEEK:
                continue
            alvo = destino = None
            for e2, i2, t2 in _filhos(buf, i, i + t):
                if e2 == _ID_SEEKID:
                    alvo = _uint(buf, i2, t2)
                elif e2 == _ID_SEEKPOS:
                    destino = seg0 + _uint(buf, i2, t2)
            if alvo == _ID_SEEKHEAD and destino is not None:
                fila.append(destino)
            elif alvo in (_ID_INFO, _ID_TRACKS, _ID_TAGS, _ID_CUES) and destino is not None:
                pos.setdefault(alvo, destino)
    if _ID_TRACKS not in pos or _ID_CUES not in pos or _ID_TAGS not in pos:
        raise _NaoDa("sem indice, faixas ou tags")
    escala = 1000000
    if _ID_INFO in pos:
        buf = a.elemento(pos[_ID_INFO], _ID_INFO)
        for eid, i, t in _filhos(buf):
            if eid == _ID_ESCALA:
                escala = _uint(buf, i, t)
    buf = a.elemento(pos[_ID_TRACKS], _ID_TRACKS)
    faixas = []
    for eid, i, t in _filhos(buf):
        if eid != _ID_TRACK:
            continue
        fx = {"num": None, "uid": None, "tipo": None, "codec": "", "encs": []}
        for e2, i2, t2 in _filhos(buf, i, i + t):
            if e2 == _ID_TNUM:
                fx["num"] = _uint(buf, i2, t2)
            elif e2 == _ID_TUID:
                fx["uid"] = _uint(buf, i2, t2)
            elif e2 == _ID_TTIPO:
                fx["tipo"] = _uint(buf, i2, t2)
            elif e2 == _ID_CODEC:
                fx["codec"] = bytes(buf[i2:i2 + t2]).split(b"\0", 1)[0].decode("ascii", "replace")
            elif e2 == _ID_CENCS:
                for e3, i3, t3 in _filhos(buf, i2, i2 + t2):
                    if e3 != _ID_CENC:
                        continue
                    enc = {"escopo": 1, "tipo": 0, "algo": None, "ajuste": b""}
                    for e4, i4, t4 in _filhos(buf, i3, i3 + t3):
                        if e4 == _ID_CENC_ESCOPO:
                            enc["escopo"] = _uint(buf, i4, t4)
                        elif e4 == _ID_CENC_TIPO:
                            enc["tipo"] = _uint(buf, i4, t4)
                        elif e4 == _ID_CCOMP:
                            enc["algo"] = 0
                            for e5, i5, t5 in _filhos(buf, i4, i4 + t4):
                                if e5 == _ID_CCOMP_ALGO:
                                    enc["algo"] = _uint(buf, i5, t5)
                                elif e5 == _ID_CCOMP_AJUSTE:
                                    enc["ajuste"] = bytes(buf[i5:i5 + t5])
                    fx["encs"].append(enc)
        faixas.append(fx)
    return {"seg0": seg0, "escala": escala, "faixas": faixas,
            "tags": a.elemento(pos[_ID_TAGS], _ID_TAGS), "cues": a.elemento(pos[_ID_CUES], _ID_CUES)}


def _estatisticas_da_tag(tags, uid):
    """As tags de estatistica da faixa (NUMBER_OF_FRAMES, NUMBER_OF_BYTES... do mkvmerge): {nome: texto}."""
    for eid, i, t in _filhos(tags):
        if eid != _ID_TAG:
            continue
        alvos, nomes = [], {}
        for e2, i2, t2 in _filhos(tags, i, i + t):
            if e2 == _ID_ALVOS:
                alvos += [_uint(tags, i3, t3) for e3, i3, t3 in _filhos(tags, i2, i2 + t2) if e3 == _ID_ALVO_TRACK]
            elif e2 == _ID_SIMPLETAG:
                nome = texto = None
                for e3, i3, t3 in _filhos(tags, i2, i2 + t2):
                    if e3 == _ID_TAGNOME:
                        nome = bytes(tags[i3:i3 + t3]).decode("utf-8", "replace")
                    elif e3 == _ID_TAGTEXTO:
                        texto = bytes(tags[i3:i3 + t3]).decode("utf-8", "replace")
                if nome:
                    nomes[nome] = texto
        if uid in alvos and (nomes.get("NUMBER_OF_FRAMES") or "").strip().isdigit():
            return {k: (v or "").strip() for k, v in nomes.items()}
    return {}


def _posicoes_no_indice(cues, num):
    """[(posicao do cluster, posicao relativa ou None, tempo do indice)] dos blocos da faixa `num` (sem repetir)."""
    out, vistos = [], set()
    for eid, i, t in _filhos(cues):
        if eid != _ID_CUEPOINT:
            continue
        tempo = None
        posicoes = []
        for e2, i2, t2 in _filhos(cues, i, i + t):
            if e2 == _ID_CUETEMPO:
                tempo = _uint(cues, i2, t2)
            elif e2 == _ID_CUEPOS:
                d = {}
                for e3, i3, t3 in _filhos(cues, i2, i2 + t2):
                    d[e3] = _uint(cues, i3, t3)
                if d.get(_ID_CUETRACK) == num and _ID_CUECLUSTER in d:
                    posicoes.append((d[_ID_CUECLUSTER], d.get(_ID_CUEREL)))
        for cl, rel in posicoes:
            k = (cl, rel, None if rel is not None else tempo)
            if k not in vistos:
                vistos.add(k)
                out.append((cl, rel, tempo))
    return out


def _bloco(buf, num):
    """(tempo relativo ao cluster, dados) de um Block/SimpleBlock da faixa `num` (sem blocos agrupados)."""
    n, i = _vint(buf, 0)
    if n != num or i + 3 > len(buf):
        raise _NaoDa("bloco de outra faixa")
    tc = struct.unpack(">h", bytes(buf[i:i + 2]))[0]
    if buf[i + 2] & 0x06:
        raise _NaoDa("blocos agrupados (lacing)")
    return tc, bytes(buf[i + 3:])


def blocos_pelo_indice(caminho, idx_fluxo, codec, cancelar=None):
    """
    Os blocos da faixa de legenda pelo indice do MKV: (escala em ns, [(tempo absoluto, duracao ou None, dados)],
    estatisticas da faixa), em ordem de tempo. _NaoDa se nao der para ter CERTEZA de que todos os blocos foram
    achados (a faixa certa: veja extrair, que confere as estatisticas com as que o FFmpeg ve nessa faixa).
    """
    alvo_codec = _CODEC_MKV.get((codec or "").lower())
    if alvo_codec is None:
        raise _NaoDa("codec %s: so pelo FFmpeg" % codec)
    a = _Arquivo(caminho)
    try:
        e = _estrutura_mkv(a)
        com_fluxo = [fx for fx in e["faixas"] if fx["tipo"] in _TIPOS_COM_FLUXO and fx["codec"]]
        if not 0 <= int(idx_fluxo) < len(com_fluxo):
            raise _NaoDa("faixa fora da lista")
        fx = com_fluxo[int(idx_fluxo)]
        if fx["tipo"] != 0x11 or fx["codec"] != alvo_codec or fx["num"] is None or fx["uid"] is None:
            raise _NaoDa("a faixa %d nao e a legenda esperada" % idx_fluxo)
        encs = fx["encs"]
        if len(encs) > 1 or any(x["tipo"] != 0 or x["algo"] not in (0, 3) or not x["escopo"] & 1 for x in encs):
            raise _NaoDa("codificacao do conteudo nao suportada")
        estat = _estatisticas_da_tag(e["tags"], fx["uid"])
        if not estat:
            raise _NaoDa("sem a contagem de blocos (tag NUMBER_OF_FRAMES)")
        total = int(estat["NUMBER_OF_FRAMES"])
        posicoes = _posicoes_no_indice(e["cues"], fx["num"])
        if len(posicoes) != total:
            raise _NaoDa("o indice tem %d blocos e a faixa %d" % (len(posicoes), total))
        clusters = {}
        blocos = []
        for k, (cl, rel, tempo_ind) in enumerate(posicoes):
            if cancelar is not None and k % 64 == 0 and cancelar.is_set():
                raise KeyboardInterrupt()
            p = e["seg0"] + cl
            if p not in clusters:
                eid, ini, t = a.cabecalho(p)
                if eid != _ID_CLUSTER:
                    raise _NaoDa("o indice nao aponta um cluster")
                cab = a.ler(ini, min(64, a.tamanho - ini))
                tempo_cl = None
                j = 0
                while j < len(cab) and tempo_cl is None:      # o Timestamp vem no comeco do cluster
                    e2, j2 = _vint(cab, j, True)
                    t2, j2 = _vint(cab, j2)
                    if t2 is None or j2 + t2 > len(cab):
                        break
                    if e2 == _ID_CLUSTER_TEMPO:
                        tempo_cl = _uint(cab, j2, t2)
                    j = j2 + t2
                if tempo_cl is None:
                    raise _NaoDa("cluster sem tempo")
                clusters[p] = (ini, t, tempo_cl)
            ini, t, tempo_cl = clusters[p]
            if rel is None:
                raise _NaoDa("indice sem a posicao do bloco no cluster")
            eid, dini, dt = a.cabecalho(ini + rel)
            if dt is None or dt > (16 << 20):
                raise _NaoDa("bloco sem tamanho")
            corpo = a.ler(dini, dt)
            dur = None
            if eid == _ID_SIMPLEBLOCK:
                tc, dados = _bloco(corpo, fx["num"])
            elif eid == _ID_BLOCKGROUP:
                tc = dados = None
                for e2, i2, t2 in _filhos(corpo):
                    if e2 == _ID_BLOCK:
                        tc, dados = _bloco(corpo[i2:i2 + t2], fx["num"])
                    elif e2 == _ID_BLOCKDUR:
                        dur = _uint(corpo, i2, t2)
                if dados is None:
                    raise _NaoDa("grupo sem bloco")
            else:
                raise _NaoDa("o indice nao aponta um bloco")
            if tempo_ind is not None and tempo_cl + tc != tempo_ind:
                raise _NaoDa("o tempo do bloco nao bate com o do indice")
            for enc in encs:                                  # o conteudo como o FFmpeg entrega
                if enc["algo"] == 3:
                    dados = enc["ajuste"] + dados
                else:
                    try:
                        dados = zlib.decompress(dados)
                    except zlib.error:
                        raise _NaoDa("bloco zlib invalido")
            blocos.append((tempo_cl + tc, dur, dados))
        blocos.sort(key=lambda b: b[0])                       # (estavel: mesma ordem do arquivo no empate)
        return e["escala"], blocos, estat
    finally:
        a.fechar()


def _arredondar(num, den):
    """num/den inteiro, com o meio para longe do zero (como o av_rescale_q do FFmpeg)."""
    q = (abs(num) * 2 + den) // (2 * den)
    return q if num >= 0 else -q


def _desloc_do_inicio(inicio_s, escala):
    """O start_time do arquivo (como o FFmpeg tira de cada pacote) na escala da faixa (ns por unidade)."""
    return _arredondar(int(round(inicio_s * 1e6)) * 1000, escala)


def sup_dos_blocos(escala, blocos, inicio_s):
    """O .sup que `ffmpeg -c:s copy -f sup` daria: cada segmento com "PG", pts e dts (90 kHz), desde o inicio."""
    desloc = _desloc_do_inicio(inicio_s, escala)
    out = bytearray()
    for tempo, _dur, dados in blocos:
        pts = _arredondar((tempo - desloc) * escala * 90000, 1000000000) & 0xFFFFFFFF
        i = 0
        while i < len(dados):
            if i + 3 > len(dados):
                raise _NaoDa("segmento PGS cortado")
            tam = struct.unpack(">H", dados[i + 1:i + 3])[0]
            if i + 3 + tam > len(dados):
                raise _NaoDa("segmento PGS cortado")
            out += b"PG" + struct.pack(">II", pts, pts) + dados[i:i + 3 + tam]
            i += 3 + tam
    return bytes(out)


def srt_dos_blocos(escala, blocos, inicio_s):
    """O SRT de uma faixa S_TEXT/UTF8 (cada bloco: o texto; o fim vem da duracao do bloco)."""
    desloc = _desloc_do_inicio(inicio_s, escala)
    linhas = []
    for tempo, dur, dados in blocos:
        if dur is None:
            raise _NaoDa("fala de texto sem duracao")
        texto = dados.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if texto.strip():
            ini = (tempo - desloc) * escala / 1e9
            linhas.append((ini, ini + dur * escala / 1e9, texto))
    return escrever_srt(linhas).encode("utf-8")


# ----------------------------------------------------------------- extracao (FFmpeg)
CACHE = Path.home() / ".eternaldub" / "cache" / "legendas"


def _chave_cache(caminho, idx_fluxo, formato, id_ffmpeg=""):
    try:
        st = os.stat(caminho)
        base = "%s|%d|%d|%d|%s|%s" % (os.path.abspath(caminho), st.st_size, int(st.st_mtime), idx_fluxo, formato,
                                      id_ffmpeg)
    except OSError:
        base = "%s|%d|%s" % (os.path.abspath(caminho), idx_fluxo, formato)
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:20]


def _eh_mkv(caminho):
    try:
        with open(caminho, "rb") as f:
            return f.read(4) == b"\x1a\x45\xdf\xa3"
    except OSError:
        return False


def _ffprobe_ao_lado(ffmpeg):
    pasta, nome = os.path.split(ffmpeg or "")
    nome = nome.lower().replace("ffmpeg", "ffprobe") if "ffmpeg" in nome.lower() else "ffprobe"
    cand = os.path.join(pasta, nome) if pasta else nome
    return cand if not pasta or os.path.isfile(cand) else "ffprobe"


def tags_pelo_ffprobe(ffmpeg, caminho, idx_fluxo):
    """(codec, {tag: valor}, start_time do arquivo) do fluxo como o FFmpeg o ve (sufixo de idioma tirado)."""
    p = subprocess.run([_ffprobe_ao_lado(ffmpeg), "-v", "error", "-select_streams", str(int(idx_fluxo)),
                        "-show_entries", "stream=codec_name:stream_tags:format=start_time", "-of", "json", caminho],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                       creationflags=CRIAR_SEM_JANELA, timeout=60)
    j = json.loads(p.stdout.decode("utf-8", "replace") or "{}")
    st = (j.get("streams") or [{}])[0]
    tags = {}
    for k, v in (st.get("tags") or {}).items():
        tags[re.sub(r"-[a-z]{2,3}(-[A-Za-z0-9]+)*$", "", k).upper()] = str(v).strip()
    try:
        inicio = max(0.0, float((j.get("format") or {}).get("start_time") or 0.0))
    except ValueError:
        inicio = 0.0
    return (st.get("codec_name") or "").lower(), tags, inicio


def _pelo_ffmpeg(ffmpeg, caminho, idx_fluxo, args, tmp, cancelar, duracao, progresso):
    """O FFmpeg le o arquivo inteiro e grava a faixa em tmp; progresso(fracao) pelo tempo ja lido."""
    prog = tmp + ".progresso"
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-y", "-nostats", "-progress", prog, "-i", caminho, "-map",
           "0:%d" % int(idx_fluxo), "-vn", "-an", "-dn"] + args + [tmp]
    err = tempfile.TemporaryFile()
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err, stdin=subprocess.DEVNULL,
                         creationflags=CRIAR_SEM_JANELA)
    try:
        while True:
            try:
                p.wait(0.3)
                break
            except subprocess.TimeoutExpired:
                if cancelar is not None and cancelar.is_set():
                    p.kill()
                    p.wait()
                    raise KeyboardInterrupt()
                if progresso is not None and duracao:
                    try:
                        with open(prog, "rb") as f:
                            f.seek(max(0, os.fstat(f.fileno()).st_size - 4096))
                            ult = re.findall(rb"out_time_us=(\d+)", f.read())
                        if ult:
                            progresso(min(1.0, int(ult[-1]) / 1e6 / duracao))
                    except (OSError, ValueError):
                        pass
        err.seek(0)
        texto_erro = err.read().decode("utf-8", "replace").strip()
    finally:
        err.close()
        try:
            os.remove(prog)
        except OSError:
            pass
    if p.returncode != 0 or not os.path.isfile(tmp):
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError(tr("O FFmpeg não conseguiu ler a legenda.") + "\n" + texto_erro[-600:])


def extrair(ffmpeg, caminho, idx_fluxo, codec, cancelar=None, id_ffmpeg="", inicio=None, duracao=None,
            progresso=None, como=None, ao_comecar=None):
    """
    Os bytes da faixa de legenda (indice do fluxo no arquivo): PGS -> .sup (copia, sem decodificar); texto -> SRT
    (UTF-8). Guarda no cache (o filme so e lido uma vez). Devolve (tipo, bytes): tipo 'pgs' ou 'texto'.
    1.6.10: num MKV com indice completo (blocos_pelo_indice) so os blocos da legenda sao lidos; senao o FFmpeg le
    o arquivo inteiro, com progresso(fracao) se a duracao (s) for conhecida. inicio: o start_time do arquivo (ou
    uma funcao que o devolve; None = perguntar ao ffprobe). como (lista): recebe "cache", "indice" ou "ffmpeg".
    ao_comecar(metodo): avisa antes de ler ("indice" ou "ffmpeg").
    """
    codec = (codec or "").lower()
    if codec == CODEC_PGS:
        tipo, args, ext = "pgs", ["-c:s", "copy", "-f", "sup"], ".sup"
    elif codec in CODECS_TEXTO or not codec:
        tipo, args, ext = "texto", ["-c:s", "srt", "-f", "srt"], ".srt"
    else:
        raise LegendaNaoSuportada(tr("A legenda %s ainda não pode ser usada aqui (só legendas de texto e PGS do "
                                     "Blu-ray).") % codec)
    CACHE.mkdir(parents=True, exist_ok=True)
    destino = CACHE / (_chave_cache(caminho, idx_fluxo, tipo, id_ffmpeg) + ext)
    if destino.is_file():
        if como is not None:
            como.append("cache")
        return tipo, destino.read_bytes()
    tmp = str(destino) + ".parcial"
    dados = None
    if codec in _CODEC_MKV and _eh_mkv(caminho) and USAR_INDICE:
        if ao_comecar is not None:
            ao_comecar("indice")
        try:
            escala, blocos, estat = blocos_pelo_indice(caminho, idx_fluxo, codec, cancelar)
            # a faixa lida tem de ser a MESMA que o FFmpeg chama de fluxo idx_fluxo: as estatisticas batem
            cod_ff, tags_ff, inicio_ff = tags_pelo_ffprobe(ffmpeg, caminho, idx_fluxo)
            if cod_ff != codec or any(tags_ff.get(k) != estat.get(k) for k in ("NUMBER_OF_FRAMES", "NUMBER_OF_BYTES")
                                      if k in estat):
                raise _NaoDa("a faixa do indice nao e a que o FFmpeg le como %d" % idx_fluxo)
            ini = inicio() if callable(inicio) else (inicio_ff if inicio is None else float(inicio))
            dados = (sup_dos_blocos if tipo == "pgs" else srt_dos_blocos)(escala, blocos, ini)
            with open(tmp, "wb") as f:
                f.write(dados)
            if como is not None:
                como.append("indice")
        except (_NaoDa, OSError, struct.error, ValueError, IndexError, KeyError,
                subprocess.TimeoutExpired) as e:
            dados = None
            MOTIVO_SEM_INDICE[os.path.abspath(caminho)] = str(e)
    if dados is None:
        if ao_comecar is not None:
            ao_comecar("ffmpeg")
        _pelo_ffmpeg(ffmpeg, caminho, idx_fluxo, args, tmp, cancelar, duracao, progresso)
        if como is not None:
            como.append("ffmpeg")
    os.replace(tmp, destino)
    return tipo, destino.read_bytes()


MOTIVO_SEM_INDICE = {}      # caminho -> por que o indice do MKV nao serviu (para o registro e os testes)
USAR_INDICE = True          # (os testes desligam para comparar com o FFmpeg)

_MEMORIA = OrderedDict()    # (arquivo, tamanho, data, faixa, codec, ffmpeg) -> (tipo, falas, conjuntos)
_TRAVA = threading.Lock()
_MEMORIA_MAX = 6


def ler_faixa(ffmpeg, caminho, idx_fluxo, codec, cancelar=None, id_ffmpeg="", inicio=None, duracao=None,
              progresso=None, ao_comecar=None):
    """
    (tipo, falas, conjuntos, como) de uma faixa de legenda. 1.6.10: guardado tambem na memoria (abrir o editor de
    novo, trocar de legenda e voltar, gerar o arquivo: nada e lido de novo). As falas devolvidas sao copias (podem
    ser deslocadas pelo atraso sem mexer no que esta guardado); as imagens ja montadas sao divididas.
    como: "memoria", "cache" (o arquivo ja extraido antes), "indice" (pelo indice do MKV) ou "ffmpeg".
    """
    try:
        st = os.stat(caminho)
        chave = (os.path.abspath(caminho), st.st_size, st.st_mtime_ns, int(idx_fluxo), (codec or "").lower(),
                 id_ffmpeg)
    except OSError:
        chave = None
    with _TRAVA:
        guardado = _MEMORIA.get(chave) if chave is not None else None
        if guardado is not None:
            _MEMORIA.move_to_end(chave)
    if guardado is not None:
        tipo, falas, conj = guardado
        return tipo, [f.copia() for f in falas], conj, "memoria"
    como = []
    tipo, dados = extrair(ffmpeg, caminho, idx_fluxo, codec, cancelar, id_ffmpeg, inicio, duracao, progresso, como,
                          ao_comecar)
    falas, conj = falas_do_arquivo(tipo, dados)
    if chave is not None:
        with _TRAVA:
            _MEMORIA[chave] = (tipo, falas, conj)
            while len(_MEMORIA) > _MEMORIA_MAX:
                _MEMORIA.popitem(last=False)
    return tipo, [f.copia() for f in falas], conj, (como or ["ffmpeg"])[0]


def falas_do_arquivo(tipo, dados):
    """(falas, conjuntos) a partir do que extrair() devolveu (conjuntos = None numa legenda de texto)."""
    if tipo == "pgs":
        conj = conjuntos_pgs(ler_sup(dados))
        return falas_pgs(conj), conj
    return ler_srt(dados.decode("utf-8", "replace")), None


# ----------------------------------------------------------------- escolha das falas
def dentro(fala, buracos):
    """Quanto (s) da fala cai nos trechos sem dublagem."""
    return sum(max(0.0, min(fala.fim, b1) - max(fala.ini, b0)) for b0, b1 in buracos)


def entra_sozinha(fala, buracos):
    """A regra automatica: metade da fala (ou 1 s dela) num trecho sem dublagem."""
    d = dentro(fala, buracos)
    dur = max(1e-6, fala.fim - fala.ini)
    return d >= FRACAO_MIN * dur or d >= SOBRA_MIN_S


def perto(fala, buracos, margem=MARGEM_LISTA_S):
    return any(fala.fim > b0 - margem and fala.ini < b1 + margem for b0, b1 in buracos)


def itens_do_editor(falas, buracos, estado_itens=None):
    """
    As falas que o editor mostra (as que tocam um trecho sem dublagem, com 2 s de folga), cada uma com
    {"fala", "chave", "dentro", "auto", "incluir", "traducao"}: `incluir` e o que a pessoa marcou (ou o automatico).
    estado_itens: o que ja foi feito ({chave: {"incluir": bool ou None, "traducao": str}}), preso a cada fala.
    """
    estado_itens = estado_itens or {}
    out = []
    for f in falas:
        if not perto(f, buracos):
            continue
        k = f.chave()
        e = estado_itens.get(k) or {}
        auto = entra_sozinha(f, buracos)
        inc = e.get("incluir")
        out.append({"fala": f, "chave": k, "dentro": dentro(f, buracos), "auto": auto,
                    "incluir": auto if inc is None else bool(inc), "traducao": e.get("traducao", "") or ""})
    return out


def srt_da_traducao(itens):
    """O SRT da traducao: as falas marcadas; sem traducao, o texto original (as em imagem ficam de fora)."""
    linhas, faltam = [], 0
    for it in itens:
        if not it["incluir"]:
            continue
        t = (it["traducao"] or "").strip()
        if not t:
            if not it["fala"].em_imagem and (it["fala"].texto or "").strip():
                t = it["fala"].texto
            else:
                faltam += 1
                continue
        linhas.append((it["fala"].ini, it["fala"].fim, t))
    return escrever_srt(linhas), len(linhas), faltam


def original_dos_trechos(itens, tipo, conjuntos, desloc=0.0):
    """
    O original so com as falas marcadas: .sup (PGS, os pacotes do disco) ou SRT (texto). (bytes, extensao, n).
    desloc: o atraso ja somado as falas (num .sup os tempos ficam os do disco; o atraso entra ao juntar).
    """
    marcadas = [it["fala"] for it in itens if it["incluir"]]
    if tipo == "pgs":
        return recortar_pgs(conjuntos, marcadas, desloc), ".sup", len(marcadas)
    return escrever_srt([(f.ini, f.fim, f.texto) for f in marcadas]).encode("utf-8"), ".srt", len(marcadas)
