# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_video.py - 1.6.8: o VIDEO confere as emendas grandes da sincronia por trechos (nada de interface grafica).

Um corte de censura (ou de uma versao com cortes diferentes) e um corte de IMAGEM: a dublagem foi cortada junto com
o video da fonte dela. Pelo som, o ponto exato de uma emenda sai das semelhancas de musica e efeitos dos dois lados,
e onde o som e fraco (uma cena so com falas) ele pode errar por mais de um segundo (no caso real que motivou isto,
1,5 s: a fala da cena seguinte entrava antes da hora). Quando o arquivo da dublagem TEM video (DVD, gravacao da TV,
outro remux), a imagem diz o quadro exato:

  * em volta da emenda, sao lidos alguns segundos de video do filme (perto do fim do trecho de antes e do comeco do
    de depois) e da fonte da dublagem (em volta do ponto onde ela foi emendada), em miniaturas de 16x12 sem as
    tarjas pretas, normalizadas (brilho e contraste nao importam);
  * cada quadro da fonte da dublagem e comparado com o quadro do filme no atraso de ANTES e no atraso de DEPOIS da
    emenda; a fonte da dublagem fica dividida em tres partes: o que combina com o filme no atraso de antes (A), o que
    nao combina com nenhum dos dois (Y: material que so a dublagem tem; costuma ser vazio ou poucos quadros de
    transicao) e o que combina no atraso de depois (B). A divisao e a de maior pontuacao (soma das semelhancas, com
    TAU para Y).
  * a emenda refinada: o trecho de antes acaba onde A acaba (no tempo do filme); o de depois comeca onde B comeca.
    O que fica entre os dois no filme e o pedaco que a dublagem nao tem (vai o audio original, se ligado); Y sai.

So vale com prova: semelhanca media >= PROVA nos SEGUNDOS_PROVA de A antes do ponto e de B depois dele. Sem prova
(imagens diferentes, outro enquadramento, tela preta), a emenda fica como o som a pos. O atraso de cada trecho
nunca muda: so o ponto onde a troca acontece.

Convencoes: tempos do filme e da dublagem na linha do tempo da analise (o tempo do arquivo menos o comeco dele);
pedacos [[ini_filme, fim_filme, ini_dub]] com ini_dub no tempo ORIGINAL da dublagem; tempo "esticado" da dublagem =
original / atempo; atraso de um pedaco = ini_filme - ini_dub / atempo.
"""
import re
import subprocess
import sys
import tempfile

import numpy as np

from EternalDub_i18n import tr

VERSAO_VIDEO = "1.7.0"

MINIATURA = (12, 16)       # linhas x colunas das miniaturas
LADO = 64                  # o FFmpeg entrega 64x48 em cinza (depois as tarjas saem e vira 16x12)
JANELA_S = 6.0             # s de video em volta do ponto que o som achou
DELTA_MIN = 0.3            # s: emendas menores que isto nao sao conferidas (nao sao cortes de imagem)
TAU = 0.5                  # pontuacao de um quadro que nao combina com nenhum dos dois lados
CRIAR_SEM_JANELA = 0x08000000 if sys.platform == "win32" else 0
PROVA = 0.8                # semelhanca media minima dos dois lados do ponto
SEGUNDOS_PROVA = 1.0
MAX_EMENDAS = 40
LIMIAR_TARJA = 12.0        # brilho medio (0-255) abaixo do qual uma linha/coluna e tarja preta


class Cancelado(Exception):
    pass


def tem_video(arquivo):
    """O arquivo (core.Arquivo) tem um video de verdade (nao uma capa embutida)?"""
    try:
        return bool(arquivo.imagens)
    except AttributeError:
        return False


def comando_quadros(ffmpeg, caminho, pos_video, t0, dur, lado=LADO):
    """Quadros em cinza 64x48 (rawvideo) de t0 a t0 + dur (s, tempo da analise), com o horario de cada um no stderr."""
    return [ffmpeg, "-hide_banner", "-nostdin", "-v", "info", "-ss", "%.6f" % max(0.0, t0), "-i", caminho,
            "-t", "%.6f" % dur, "-map", "0:v:%d" % int(pos_video), "-an", "-sn", "-dn",
            "-vf", "scale=%d:%d:flags=area,format=gray,showinfo" % (lado, lado * 3 // 4),
            "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]


_PTS = re.compile(r"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*(-?[0-9.]+)")


def ler_quadros(ffmpeg, caminho, pos_video, t0, dur, cancelar=None):
    """
    (tempos, quadros): os quadros (N, 48, 64) uint8 de [t0, t0 + dur] e o tempo de cada um na linha do tempo da
    analise (busca com -ss: o primeiro horario de saida corresponde a t0). Vazio se o video nao der.
    """
    t0 = max(0.0, float(t0))
    cmd = comando_quadros(ffmpeg, caminho, pos_video, t0, dur)
    err = tempfile.TemporaryFile()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL,
                         creationflags=CRIAR_SEM_JANELA)
    partes = []
    try:
        while True:
            if cancelar is not None and cancelar.is_set():
                raise Cancelado()
            dados = p.stdout.read(1 << 20)
            if not dados:
                break
            partes.append(dados)
        p.wait()
        err.seek(0)
        texto = err.read().decode("utf-8", "replace")
    finally:
        if p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
            p.wait()
        p.stdout.close()
        err.close()
    h, w = LADO * 3 // 4, LADO
    bruto = b"".join(partes)
    n = len(bruto) // (h * w)
    tempos = [float(x) for x in _PTS.findall(texto)]
    n = min(n, len(tempos))
    if n == 0:
        return np.zeros(0), np.zeros((0, h, w), np.uint8)
    q = np.frombuffer(bruto[:n * h * w], np.uint8).reshape(n, h, w)
    return t0 + np.array(tempos[:n]), q


def miniaturas(q):
    """Quadros (N, 48, 64) -> miniaturas (N, 192) sem as tarjas pretas, com media 0 e norma 1."""
    x = np.asarray(q, np.float32)
    if not len(x):
        return np.zeros((0, MINIATURA[0] * MINIATURA[1]), np.float32)
    m = x.mean(axis=0)
    linhas = np.flatnonzero(m.mean(axis=1) > LIMIAR_TARJA)
    colunas = np.flatnonzero(m.mean(axis=0) > LIMIAR_TARJA)
    H, W = x.shape[1:]
    if len(linhas) >= H // 2 and len(colunas) >= W // 2:
        x = x[:, linhas[0]:linhas[-1] + 1, colunas[0]:colunas[-1] + 1]
    n, h, w = x.shape
    yi = np.linspace(0, h, MINIATURA[0] + 1).astype(int)
    xi = np.linspace(0, w, MINIATURA[1] + 1).astype(int)
    out = np.empty((n, MINIATURA[0], MINIATURA[1]), np.float32)
    for a in range(MINIATURA[0]):
        for b in range(MINIATURA[1]):
            out[:, a, b] = x[:, yi[a]:max(yi[a] + 1, yi[a + 1]), xi[b]:max(xi[b] + 1, xi[b + 1])].mean(axis=(1, 2))
    out = out.reshape(n, -1)
    out -= out.mean(axis=1, keepdims=True)
    return out / (np.linalg.norm(out, axis=1, keepdims=True) + 1e-3)


def semelhanca_perto(t_ref, M_ref, t, M, folga):
    """
    Para cada quadro i (miniatura M[i], no tempo t[i]): a maior semelhanca com os quadros de M_ref a ate `folga` s
    de t[i] (o mais perto e os vizinhos). Com taxas de quadro diferentes (23,976 x 29,97 de uma conversao PAL/NTSC), o
    quadro "certo" pode ser o vizinho: numa cena que pisca a cada quadro, so o mais perto dava semelhanca negativa
    na metade dos quadros. Sem quadro do filme ate la: 0.
    """
    out = np.zeros(len(t), np.float32)
    if not len(t_ref):
        return out
    j = np.searchsorted(t_ref, t)
    for d in (-2, -1, 0, 1):
        k = np.clip(j + d, 0, len(t_ref) - 1)
        ok = np.abs(t_ref[k] - t) <= folga
        s = (M * M_ref[k]).sum(axis=1)
        out = np.where(ok, np.maximum(out, s), out)
    return out


def dividir(sA, sB, tau=TAU, max_y=None):
    """
    Melhor divisao da sequencia em A | Y | B: maximiza soma(sA[:i1]) + tau * (i2 - i1) + soma(sB[i2:]).
    Devolve (i1, i2). max_y: tamanho maximo de Y (quadros).
    """
    n = len(sA)
    CA = np.concatenate([[0.0], np.cumsum(sA)])
    CB = np.concatenate([[0.0], np.cumsum(sB)])
    max_y = n if max_y is None else int(max_y)
    # f(i1, i2) = CA[i1] - tau*i1 + (tau*i2 + CB[n] - CB[i2]); para cada i2, o melhor i1 em [i2 - max_y, i2]
    esq = CA - tau * np.arange(n + 1)
    dir_ = tau * np.arange(n + 1) + CB[n] - CB
    melhor, b1, b2 = -np.inf, 0, 0
    for i2 in range(n + 1):
        lo = max(0, i2 - max_y)
        k = lo + int(np.argmax(esq[lo:i2 + 1]))
        v = esq[k] + dir_[i2]
        if v > melhor:
            melhor, b1, b2 = v, k, i2
    return b1, b2


def refinar_emenda(ffmpeg, filme, pos_v_filme, dub, pos_v_dub, atempo, dA, dB, t_emenda, cancelar=None,
                   janela_s=JANELA_S):
    """
    Confere pela imagem a emenda em `t_emenda` (tempo do filme, onde o trecho de antes acaba) entre um trecho com
    atraso dA e o seguinte com atraso dB (s; tempo_filme = tempo_dub_esticado + atraso).
    Devolve None (sem prova) ou {"fim_a", "ini_b" (tempo do filme), "x1", "x2" (dublagem esticada), "prova_a",
    "prova_b", "y_s"}.
    """
    s = t_emenda - dA                                        # ponto da dublagem (esticada) que o som achou
    td, qd = ler_quadros(ffmpeg, dub, pos_v_dub, (s - janela_s) * atempo, 2 * janela_s * atempo, cancelar)
    if len(td) < 10:
        return None
    x = td / atempo                                          # quadros da dublagem no tempo esticado
    Md = miniaturas(qd)
    margem = 1.0
    largura = x[-1] - x[0] + 2 * margem
    if abs(dB - dA) < largura:                               # as duas janelas do filme se tocam: uma leitura so
        t_ini = min(dA, dB) + x[0] - margem
        tf, qf = ler_quadros(ffmpeg, filme, pos_v_filme, t_ini, largura + abs(dB - dA), cancelar)
        ta, Ma = tb, Mb = tf, miniaturas(qf)
    else:
        ta, qa = ler_quadros(ffmpeg, filme, pos_v_filme, x[0] + dA - margem, largura, cancelar)
        tb, qb = ler_quadros(ffmpeg, filme, pos_v_filme, x[0] + dB - margem, largura, cancelar)
        Ma, Mb = miniaturas(qa), miniaturas(qb)
    if len(ta) < 10 or len(tb) < 10:
        return None
    passo = float(np.median(np.diff(ta))) if len(ta) > 1 else 0.05
    sA = semelhanca_perto(ta, Ma, x + dA, Md, 1.5 * passo)
    sB = semelhanca_perto(tb, Mb, x + dB, Md, 1.5 * passo)
    i1, i2 = dividir(sA, sB, TAU)
    n = len(x)
    if i1 == 0 or i2 >= n:                                   # o ponto nao caiu dentro da janela
        return None
    k = max(3, int(round(SEGUNDOS_PROVA / max(1e-3, float(np.median(np.diff(x)))))))
    prova_a = float(np.mean(sA[max(0, i1 - k):i1]))
    prova_b = float(np.mean(sB[i2:i2 + k]))
    if prova_a < PROVA or prova_b < PROVA:
        return None
    x1 = 0.5 * (x[i1 - 1] + x[i1])                           # entre o ultimo quadro de A e o seguinte
    x2 = 0.5 * (x[i2 - 1] + x[i2]) if i2 > 0 else x[0]
    return {"fim_a": x1 + dA, "ini_b": x2 + dB, "x1": x1, "x2": x2, "prova_a": prova_a, "prova_b": prova_b,
            "y_s": x2 - x1}


def refinar_pedacos(ffmpeg, filme, dub, pedacos, atempo, cancelar=None, msg=None, prog=None, pos_v_filme=0,
                    pos_v_dub=0):
    """
    Confere pela imagem as emendas grandes (|mudanca de atraso| >= DELTA_MIN) entre os pedacos
    [[ini_filme, fim_filme, ini_dub], ...] (ini_dub no tempo original da dublagem). Devolve (novos_pedacos,
    relatorio): relatorio = [{"t_som", "fim_a", "ini_b", "mudou_s", "prova_a", "prova_b", "y_s", "ok"}].
    Os atrasos dos pedacos nao mudam; so onde cada um acaba e o seguinte comeca.
    """
    msg = msg or (lambda m: None)
    prog = prog or (lambda f: None)
    at = float(atempo or 1.0)
    P = [list(p) for p in pedacos]
    rel = []
    alvos = []
    for k in range(len(P) - 1):
        dA = P[k][0] - P[k][2] / at
        dB = P[k + 1][0] - P[k + 1][2] / at
        if abs(dB - dA) >= DELTA_MIN:
            alvos.append(k)
    alvos = alvos[:MAX_EMENDAS]
    for n, k in enumerate(alvos):
        if cancelar is not None and cancelar.is_set():
            raise Cancelado()
        prog(n / max(1, len(alvos)))
        A, B = P[k], P[k + 1]
        dA, dB = A[0] - A[2] / at, B[0] - B[2] / at
        try:
            r = refinar_emenda(ffmpeg, filme, pos_v_filme, dub, pos_v_dub, at, dA, dB, A[1], cancelar)
        except Cancelado:
            raise
        except Exception:                                    # video que o FFmpeg nao le: fica como o som pos
            r = None
        item = {"t_som": A[1], "delta": dB - dA, "ok": False}
        if r is not None:
            fim_a, ini_b = r["fim_a"], r["ini_b"]
            fim_ant = P[k - 1][1] if k > 0 else 0.0
            ini_prox = P[k + 2][0] if k + 2 < len(P) else float("inf")
            # o refinado precisa caber entre os vizinhos e deixar os dois trechos com tamanho
            if A[0] + 0.05 < fim_a and ini_b + 0.05 < B[1] and fim_a >= fim_ant and ini_b <= ini_prox and \
                    fim_a <= ini_b + 1e-6:
                item.update(ok=True, fim_a=float(fim_a), ini_b=float(ini_b), mudou_s=float(fim_a - A[1]),
                            prova_a=float(r["prova_a"]), prova_b=float(r["prova_b"]), y_s=float(r["y_s"]))
                A[1] = round(float(fim_a), 4)
                B[2] = round(float(B[2] + (ini_b - B[0]) * at), 4)
                B[0] = round(float(ini_b), 4)
        rel.append(item)
    prog(1.0)
    return P, rel


def descrever(rel):
    """Linhas do Registro sobre a conferencia pelo video."""
    from EternalDub_core import fmt_tempo_curto            # (so na hora: o nucleo importa este modulo)
    linhas = []
    feitas = [r for r in rel if r["ok"]]
    if not rel:
        return linhas
    linhas.append(tr("Emendas conferidas pela imagem: %d de %d (as outras ficam como o som achou: sem prova na "
                     "imagem).") % (len(feitas), len(rel)))
    for r in feitas:
        buraco = r["ini_b"] - r["fim_a"]
        txt = tr("   %s: o trecho de antes acaba em %s (%+.2f s do que o som achou)") % (
            fmt_tempo_curto(r["t_som"]), fmt_tempo_curto(r["fim_a"]), r["mudou_s"])
        if buraco > 0.01:
            txt += tr("; a dublagem não tem %.2f s do filme") % buraco
        if r["y_s"] > 0.01:
            txt += tr("; saem %.2f s que só a dublagem tem") % r["y_s"]
        linhas.append(txt)
    return linhas
