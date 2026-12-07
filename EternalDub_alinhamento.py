# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_alinhamento.py - ALINHAMENTO GUIADO POR REFERENCIA (videoclipes, 1.6).

O som do clipe (ruim: VHS, TV, internet) e so um GUIA. A master (FLAC, a musica em alta qualidade) e o que vai para
o arquivo. Este modulo descobre como a master entra na linha do tempo do clipe e, principalmente, decide com rigor
quando ela pode ser CORTADA:

  CONTINUIDADE PRIMEIRO. A master so muda de lugar quando ha prova dos DOIS lados: antes do ponto o clipe bate com
  a master num lugar, depois dele bate em OUTRO lugar, e nao bate mais no primeiro. Isso e um CORTE DE EDICAO (o
  diretor tirou, repetiu ou pulou um pedaco): a master e cortada exatamente ali, para espelhar o clipe.

  DEFEITO DE FITA NAO E CORTE. Mudez, estatica, drop-out, fala ou vinheta por cima: o clipe deixa de bater com a
  master, mas quando volta a bater e NO MESMO lugar (a linha do tempo nao pulou). A master NAO e cortada: segue
  inteira por baixo do defeito ("cura" a fita com a qualidade da master).

  MUSICA REPETITIVA NAO E CORTE. Numa musica com bateria eletronica e baixo em loop, um trecho do clipe bate quase
  igual um compasso antes ou depois. A 1.5 escolhia o melhor lugar de cada trecho SOZINHO; nos trechos sem voz o
  "melhor" era um compasso vizinho, e dois trechos seguidos assim viravam "CORTES diferentes" (falso): a musica
  ia para a sincronia trecho por trecho, perdia pedacos e a velocidade da fita deixava de ser corrigida. Aqui um
  lugar vizinho que bate "tao bem quanto" nunca vence a continuidade: precisa bater MELHOR, por varios segundos.

Como funciona (tudo matematica deterministica: correlacao cruzada, programacao dinamica; nada de IA):

  1. GLOBAL: atraso e velocidade aproximados (correlacao da "forma" do som da musica inteira, como na deteccao de
     dublagens; candidatos de velocidade: quadros NTSC/PAL e pequenas diferencas de fita).
  2. CAMINHO: a cada segundo, 6 s do clipe sao comparados com a master INTEIRA (correlacao normalizada). Um
     caminho de maior evidencia (Viterbi) atravessa o clipe: ficar no mesmo lugar (ou escorregar 20 ms por
     segundo, a deriva de uma fita) nao custa nada; SALTAR para outro lugar custa caro, entao so acontece quando o
     outro lugar acumula evidencia de sobra. Janelas sem musica (fala, defeito) nao tem evidencia: o caminho
     atravessa sem mudar.
  3. FORMA DE ONDA: cada trecho do caminho e conferido e afinado com a propria onda (GCC-PHAT em janelas de 4 s,
     fracao de milissegundo): velocidade exata, atraso de cada trecho e a curva lenta da fita. Saltos pequenos e
     bruscos (quadros perdidos na captura, emenda da fita) aparecem aqui como degraus.
  4. PROVA DE CADA CORTE: em quadros de 100 ms, a semelhanca do clipe com a master colocada pela trilha de ANTES e
     pela de DEPOIS. O ponto do corte e onde a soma (antes - depois) e maxima; o corte so vale se o lado de antes
     for claramente melhor antes E o de depois claramente melhor depois. Senao as duas trilhas viram uma so
     (a master segue inteira) e o candidato fica registrado como rejeitado.
  5. RELATORIO: pedacos [[ini_clipe, fim_clipe, ini_master], ...], cortes confirmados (com a prova), candidatos
     rejeitados e os defeitos do clipe que foram ignorados.

Nada aqui depende da interface grafica nem do FFmpeg (so de numpy). Os sinais sao o audio leve de analise do
EternalDub (mono, 8 kHz): este modulo so MEDE; a montagem com a master original fica no EternalDub_core.

Convencoes (as mesmas do resto do projeto): tempo_clipe = r * tempo_master + atraso;  atempo = 1 / r;
pedaco [ini_clipe, fim_clipe, ini_master] com ini_master no tempo ORIGINAL da master.
"""
import numpy as np

import detectar_atraso as da
import EternalDub_musica as musica

VERSAO_ALINHAMENTO = "1.7.0"

SR = da.SR_AUDIO                 # 8000 Hz: o audio leve de analise
TAXA = da.TAXA_AUDIO             # 50 quadros de caracteristicas por segundo (20 ms)

# ---- etapa 2: o caminho (caracteristicas)
JANELA_S = 6.0                   # s do clipe em cada comparacao
PASSO_S = 1.0                    # uma comparacao por segundo
PISO_NCC = 0.20                  # semelhanca abaixo disto nao conta como evidencia
CUSTO_SALTO = 2.5                # evidencia que um salto precisa "pagar" (~6 a 8 s batendo bem melhor no outro lugar)
BONUS_GLOBAL = 0.03              # desempate: a trilha do atraso global vence um lugar vizinho que bate igual
FAIXA_GLOBAL_S = 0.30            # largura da trilha global (menos que meio compasso em qualquer musica)
NCC_FORTE = 0.40                 # janela que "bate de verdade"
EVIDENCIA_MIN = 1.0              # um trecho do caminho so vale com pelo menos isto de evidencia somada
JUNTAR_S = 0.10                  # trechos vizinhos com atrasos assim proximos sao o mesmo trecho

# ---- etapa 3: a forma de onda
ONDA_JANELA_S = 4.0
ONDA_PASSO_S = 1.0
BUSCA_LARGA_S = 0.25             # 1a passada: em volta do atraso do caminho
BUSCA_FINA_S = 0.015             # passadas seguintes: em volta da curva ja medida
Q_BOM = 1.3                      # pico da correlacao de fase / segundo pico: medida confiavel
DEGRAU_MIN_S = 0.025             # salto brusco minimo tratado como corte (um quadro de video tem 33 a 40 ms)
DEGRAU_DT_S = 3.0                # ... acontecendo em ate 3 s (mais devagar que isso e a propria fita: a curva segue)
DEGRAU_DEPOIS = 10               # ... e o novo nivel firme por pelo menos 10 medidas (~13 s). Um trecho deslocado mais
                                 #     curto (e que volta) fica para a etapa 4b, quadro a quadro, que mede o tamanho
                                 #     dele com precisao (com poucas janelas de 4 s ele saia uns 3 ms errado e a
                                 #     velocidade, entortada, deixava de ser exatamente 1)

# ---- etapa 4: a prova de cada corte (quadros de 100 ms)
QUADRO_S = 0.10
QUADRO_PASSO_S = 0.05
QUADRO_BUSCA_S = 0.002
GANHO_MIN = 15.0                 # soma de (semelhanca certa - errada) exigida de CADA lado: ~3 s batendo bem melhor
SEM_MUSICA = 0.30                # semelhanca abaixo disto: o clipe nao tem a musica naquele quadro
PAUSA_MIN_S = 0.25               # o clipe parou a musica por pelo menos isto (entra silencio)
DEFEITO_MIN_S = 0.30             # defeito do clipe mais curto que isto nem entra no relatorio

# ---- etapa 4b (1.6.1): TRECHOS CURTOS DESLOCADOS (micro-desvios), quadro a quadro
MICRO_MAX_S = 0.15               # procura +-150 ms em volta da trilha (alem disso e um corte de edicao, etapa 2)
MICRO_MIN_S = 0.006              # deslocamento menor que isto nao e corrigido (a conferencia final tolera 5 ms)
MICRO_BIN_S = 0.001              # o caminho fino anda em passos de 1 ms
MICRO_DUR_MIN_S = 1.0            # trecho deslocado mais curto que isto nao tem prova suficiente
MICRO_SALTO = 2.0                # evidencia que o caminho fino precisa "pagar" para mudar de deslocamento
MICRO_GANHO_MIN = 4.0            # dentro do trecho: soma de (semelhanca deslocada - semelhanca na trilha)
MICRO_VANTAGEM_MIN = 0.08        # ... e em media, por quadro
MICRO_CONCORDA_MIN = 0.6         # ... e o deslocamento vence em pelo menos 60% dos quadros
MICRO_SEMELHANCA_MIN = 0.25      # ... e o clipe TEM a musica ali (deslocada): semelhanca tipica
MICRO_FORA_S = 3.0               # fora do trecho, ate 3 s de cada lado ...
MICRO_GANHO_FORA = 2.0           # ... a trilha tem que vencer o deslocamento (o trecho tem comeco e fim)
MICRO_Q_MIN = 1.5                # confirmacao na banda larga: o pico deslocado / o pico na propria trilha
MICRO_Q_GLOBAL_MIN = 1.2         # ... e / o segundo maior pico em toda a faixa procurada
MICRO_CONFIRMA_S = 0.008         # ... e o pico perto do deslocamento que os quadros acharam (+-8 ms: nos graves a
                                 #     fase da fita puxa o pico dos quadros uns 3 a 5 ms)


class SemCorrespondencia(RuntimeError):
    """O clipe e a master nao sao a mesma gravacao (ou o som do clipe nao da para comparar)."""


# ================================================================= utilidades
def _f32(x):
    x = np.asarray(x)
    if x.dtype.kind in "iu":
        return x.astype(np.float32) / 32768.0
    return x.astype(np.float32, copy=False)


def _cancelado(cancelar):
    if cancelar is not None and cancelar.is_set():
        raise da.Cancelado()


def _posicoes(n, sr, atraso, atempo, deriva=None, i0=0):
    """Posicao na master (amostras, com fracao) das amostras [i0, i0 + n) do clipe, para UMA trilha (um atraso)."""
    t = (i0 + np.arange(n, dtype=np.float64)) / sr
    if deriva is not None:
        t = t + deriva(t)
    return (t - atraso) * float(atempo) * sr


def _colocar_trilha(mus, n, sr, atraso, atempo, deriva=None, i0=0):
    """A master tocada por UMA trilha (atraso unico, sem limites de pedaco) nas amostras [i0, i0 + n) do clipe."""
    pos = _posicoes(n, sr, atraso, atempo, deriva, i0)
    ok = (pos >= 0) & (pos < len(mus) - 1)
    y = np.zeros(n, np.float32)
    if ok.any():
        y[ok] = np.interp(pos[ok], np.arange(len(mus)), mus)
    return y, ok


def _colocar(mus, trilhas, inis, fins, n, sr, atempo, deriva=None):
    """
    A master na linha do tempo do clipe por varias trilhas: trilhas[k] = atraso (s) vale de inis[k] a fins[k]
    (s do clipe). Devolve (audio, de_qual_trilha) (-1 = sem musica).
    """
    t = np.arange(n, dtype=np.float64) / sr
    tt = t + deriva(t) if deriva is not None else t
    y = np.zeros(n, np.float32)
    idx = np.full(n, -1, np.int32)
    xp = np.arange(len(mus))
    for k, atraso in enumerate(trilhas):
        dentro = (t >= inis[k]) & (t < fins[k])
        if not dentro.any():
            continue
        pos = (tt[dentro] - atraso) * float(atempo) * sr
        ok = (pos >= 0) & (pos < len(mus) - 1)
        onde = np.where(dentro)[0][ok]
        y[onde] = np.interp(pos[ok], xp, mus)
        idx[onde] = k
    return y, idx


def _mediana_ponderada(v, w):
    v, w = np.asarray(v, dtype=np.float64), np.asarray(w, dtype=np.float64)
    if not len(v):
        return 0.0
    o = np.argsort(v)
    c = np.cumsum(w[o])
    return float(v[o][int(np.searchsorted(c, 0.5 * c[-1]))])


# ================================================================= etapa 2: o caminho de maior evidencia
def caminho(a, b, taxa=TAXA, q_global=None, cancelar=None, prog=None):
    """
    Caminho de maior evidencia do clipe pela master.
      a: caracteristicas do clipe (bandas x Na);  b: da master JA na velocidade do clipe (bandas x Nb);
      q_global: atraso global (quadros), que vence os empates.
    Devolve dict com, por janela: t (centro, s do clipe), atraso (s; tempo_clipe = tempo_b + atraso), ncc (a
    semelhanca nesse atraso, -1 a 1) e salto (True: o caminho saltou para chegar nesta janela).
    """
    w = int(round(JANELA_S * taxa))
    h = max(1, int(round(PASSO_S * taxa)))
    Na, Nb = a.shape[1], b.shape[1]
    if Na < w + h or Nb < w + h:
        raise SemCorrespondencia("curto")
    nb = a.shape[0]
    nfft = da.prox_pot2(Nb + w)
    B = np.fft.rfft(b, nfft, axis=1)
    e2 = np.concatenate([[0.0], np.cumsum((b.astype(np.float64) ** 2).sum(0))])
    Eb = e2[w:] - e2[:-w]                                      # energia de cada janela da master
    L = Nb - w + 1                                             # posicoes possiveis da janela na master
    inis = np.arange(0, Na - w + 1, h)
    M = (Na - w) + L                                           # atrasos possiveis: q = indice - (Nb - w) quadros
    q0 = -(Nb - w)
    minimo = 1e-6 * w * nb
    veio = np.zeros((len(inis), M), np.int8)                   # -1/0/+1: do atraso vizinho; 2: de um salto
    de_longe = np.zeros(len(inis), np.int64)
    faixa = int(round(FAIXA_GLOBAL_S * taxa))
    V = None
    for k, i0 in enumerate(inis):
        if k % 50 == 0:
            _cancelado(cancelar)
            if prog:
                prog(k / len(inis))
        fw = a[:, i0:i0 + w]
        Ef = float((fw.astype(np.float64) ** 2).sum())
        E = np.zeros(M)
        if Ef > minimo:
            S = (np.conj(np.fft.rfft(fw, nfft, axis=1)) * B).sum(0)
            c = np.fft.irfft(S, nfft)[:L]
            ncc = c / np.sqrt(Ef * Eb + 1e-9)
            ncc[Eb < minimo] = 0.0
            E[i0:i0 + L] = np.clip(ncc[::-1] - PISO_NCC, 0.0, None)
            if q_global is not None:                           # desempate a favor da trilha global
                g = int(q_global) - q0
                lo, hi = max(0, g - faixa), min(M, g + faixa + 1)
                if hi > lo:
                    E[lo:hi] += BONUS_GLOBAL * (E[lo:hi] > 0)
        if V is None:
            V = E
            continue
        melhor = V.copy()
        e = np.zeros(M, np.int8)
        viz = np.full(M, -np.inf)
        viz[1:] = V[:-1]
        m = viz > melhor
        melhor[m], e[m] = viz[m], -1
        viz = np.full(M, -np.inf)
        viz[:-1] = V[1:]
        m = viz > melhor
        melhor[m], e[m] = viz[m], 1
        j = int(np.argmax(V))
        m = (V[j] - CUSTO_SALTO) > melhor
        melhor[m], e[m] = V[j] - CUSTO_SALTO, 2
        veio[k], de_longe[k] = e, j
        V = melhor + E
    n = len(inis)
    q = np.empty(n, np.int64)
    q[-1] = int(np.argmax(V))
    salto = np.zeros(n, bool)
    for k in range(n - 1, 0, -1):
        e = int(veio[k, q[k]])
        if e == 2:
            q[k - 1], salto[k] = de_longe[k], True
        else:
            q[k - 1] = q[k] + e
    ncc = np.zeros(n)
    for k, i0 in enumerate(inis):                              # a semelhanca (sem piso nem bonus) ao longo do caminho
        j0 = int(i0 - (q[k] + q0))
        if 0 <= j0 <= Nb - w:
            fw = a[:, i0:i0 + w].astype(np.float64)
            sg = b[:, j0:j0 + w].astype(np.float64)
            den = np.sqrt((fw ** 2).sum() * (sg ** 2).sum())
            ncc[k] = float((fw * sg).sum() / den) if den > 0 else 0.0
    return {"t": (inis + w / 2.0) / taxa, "atraso": (q + q0) / float(taxa), "ncc": ncc, "salto": salto}


def trechos_do_caminho(cam, inclinacao=None):
    """
    Trechos do caminho com evidencia de verdade: [{"t0", "t1", "atraso", "inc", "n", "ncc"}] (t0/t1: centros da
    primeira e da ultima janela que batem; atraso(t) = atraso + inc * t). Trechos vizinhos com o mesmo atraso
    (um salto de ida e volta por janelas sem musica) viram um so.
    """
    t, atr, ncc, salto = cam["t"], cam["atraso"], cam["ncc"], cam["salto"]
    n = len(t)
    brutos, k0 = [], 0
    for k in range(1, n + 1):
        if k == n or salto[k]:
            brutos.append((k0, k - 1))
            k0 = k
    trechos = []
    for k0, k1 in brutos:
        sel = np.arange(k0, k1 + 1)
        forte = sel[ncc[sel] >= NCC_FORTE]
        if len(forte) < 2 or float(np.clip(ncc[sel] - PISO_NCC, 0, None).sum()) < EVIDENCIA_MIN:
            continue
        trechos.append({"k": forte, "t0": float(t[forte[0]]), "t1": float(t[forte[-1]])})
    # a inclinacao (velocidade) e a mesma para todos: a fita nao muda de velocidade num corte de edicao
    if inclinacao is None:
        maior = max(trechos, key=lambda s: len(s["k"])) if trechos else None
        inclinacao = 0.0
        if maior is not None and len(maior["k"]) >= 8:
            inclinacao = da.theil_sen(t[maior["k"]], atr[maior["k"]])[0]
    for s in trechos:
        k = s.pop("k")
        s["inc"] = float(inclinacao)
        s["atraso"] = float(np.median(atr[k] - inclinacao * t[k]))
        s["n"], s["ncc"] = int(len(k)), float(np.median(ncc[k]))
    juntos = []
    for s in trechos:
        if juntos and abs(s["atraso"] - juntos[-1]["atraso"]) < JUNTAR_S:
            u = juntos[-1]
            u["atraso"] = (u["atraso"] * u["n"] + s["atraso"] * s["n"]) / (u["n"] + s["n"])
            u["t1"], u["n"], u["ncc"] = s["t1"], u["n"] + s["n"], max(u["ncc"], s["ncc"])
        else:
            juntos.append(dict(s))
    return juntos


# ================================================================= etapa 3: a forma de onda
def _polaridade(ref, m, idx, sr, cancelar=None):
    """+1 ou -1: o som do clipe esta com a polaridade invertida em relacao a master? (algumas capturas invertem)"""
    W = int(round(ONDA_JANELA_S * sr))
    onde = np.where(idx >= 0)[0]
    if len(onde) < 2 * W:
        return 1.0
    pos = np.linspace(onde[0], max(onde[0], onde[-1] - W), 12).astype(np.int64)
    mais = menos = 0.0
    for i0 in pos:
        _cancelado(cancelar)
        a, b = ref[i0:i0 + W], m[i0:i0 + W]
        if len(a) < W or float(np.std(a)) < 1e-4 or float(np.std(b)) < 1e-4:
            continue
        mais += musica._atraso_gcc(a, b, sr, BUSCA_LARGA_S)[1]
        menos += musica._atraso_gcc(a, -b, sr, BUSCA_LARGA_S)[1]
    return -1.0 if menos > 1.3 * mais and menos > 0 else 1.0


def medir_residuos(ref, m, idx, sr, busca_s, cancelar=None):
    """
    Em janelas de 4 s a cada 1 s: quanto a master colocada (m, com idx = de qual trilha vem cada amostra) ainda esta
    fora do clipe (GCC-PHAT, fracao de ms). So contam janelas de UMA trilha (a que cobre 60% dela, com menos de 10%
    de outra). Devolve (tc, L, Q, trilha, janela): tempo da medida, desvio (s; a master esta L atrasada: o ponto
    certo e t + L), qualidade (pico / segundo pico), a trilha e o numero da janela (o mesmo de uma passada para a
    outra: a grade de janelas so depende do tamanho do clipe).
    """
    n = len(ref)
    W = int(round(ONDA_JANELA_S * sr))
    passo = int(round(ONDA_PASSO_S * sr))
    zeros = np.zeros(W, np.float32)
    refp = np.concatenate([zeros, ref.astype(np.float32), zeros])
    mp = np.concatenate([zeros, m, zeros])
    ip = np.concatenate([np.full(W, -1, np.int32), idx, np.full(W, -1, np.int32)])
    nt = int(idx.max()) + 1 if len(idx) and idx.max() >= 0 else 0
    tc, Ls, Qs, tr, jan = [], [], [], [], []
    amostra = np.arange(n + 2 * W, dtype=np.float64) - W
    for k, i0 in enumerate(range(W - int(0.4 * W), W + n - int(0.6 * W) + 1, passo)):
        if k % 40 == 0:
            _cancelado(cancelar)
        seg = ip[i0:i0 + W]
        com = seg[seg >= 0]
        if not len(com):
            continue
        cont = np.bincount(com, minlength=nt)
        p = int(np.argmax(cont))
        if cont[p] < 0.6 * W or len(com) - cont[p] > 0.1 * W:
            continue
        a, b = refp[i0:i0 + W], mp[i0:i0 + W]
        if float(np.std(a)) < 1e-4 or float(np.std(b)) < 1e-4:
            continue
        x, p1, p2 = musica._atraso_gcc(a, b, sr, busca_s)
        tc.append(float(amostra[i0:i0 + W][seg == p].mean()) / sr)
        Ls.append(x)
        Qs.append(p1 / max(p2, 1e-9))
        tr.append(p)
        jan.append(k)
    return np.array(tc), np.array(Ls), np.array(Qs), np.array(tr, dtype=np.int64), np.array(jan, dtype=np.int64)


def ajustar_curva(tc, L, Q, tr, n_trilhas, ini, fim, passo=None, suave=None, iteracoes=6, conta=None):
    """
    Modelo dos desvios: L = D[trilha] + curva(t). `curva` e lisa (a fita: a mesma para o clipe inteiro, porque os
    cortes de edicao foram feitos ANTES de a fita gravar); D e uma constante por trilha (o erro do atraso de cada
    trecho). As duas partes sao resolvidas JUNTAS (minimos quadrados com a penalidade de suavidade so na curva):
    um degrau entre duas trilhas vai inteiro para D, em vez de a curva tentar acompanha-lo e ficar torta perto do
    corte. Pesos robustos (Tukey), como em EternalDub_musica.suavizar_curva.
    So contam as janelas em que o clipe TEM a musica (`conta`, de musica.medidas_que_contam; sem ele, so o teste
    do Q); fora do trecho medido a curva fica no valor da ponta (musica.segurar_fora_das_medidas).
    Devolve (grade, curva, D, residuos, pesos_robustos). A trilha com mais medidas fica com D = 0; o peso robusto de
    uma medida que nao conta e 0.
    """
    passo = float(passo or musica.FITA_GRADE_S)
    suave = float(suave if suave is not None else musica.FITA_SUAVE)
    tc, L = np.asarray(tc, dtype=np.float64), np.asarray(L, dtype=np.float64)
    peso = musica.pesos_da_fita(Q, conta)
    conta = peso > 0
    if not conta.any():
        return np.array([float(ini)]), np.zeros(1), np.zeros(n_trilhas), L.copy(), np.zeros(len(L))
    base = int(np.argmax(np.bincount(tr[conta], minlength=n_trilhas)))
    livres = [s for s in range(n_trilhas) if s != base and (conta & (tr == s)).any()]
    if not livres:
        g, z, r, rob = musica.suavizar_curva(tc, L, peso, passo, suave, iteracoes, ini=ini, fim=fim)
        return g, musica.segurar_fora_das_medidas(g, z, tc, rob > 0.5), np.zeros(n_trilhas), r, rob
    a, b = min(tc.min(), ini), max(tc.max(), fim)
    g = np.arange(np.floor(a / passo) * passo, b + passo, passo)
    m = len(g)
    D = np.zeros(n_trilhas)
    if m < 3:
        for s in livres:
            D[s] = float(np.median(L[conta & (tr == s)]) - np.median(L[conta & (tr == base)]))
        z = np.full(max(m, 1), float(np.median((L - D[tr])[conta])))
        return (g[:len(z)] if len(g) else np.array([float(tc.min())])), z, D, L - D[tr] - z[0], \
            conta.astype(np.float64)
    i = np.clip(((tc - g[0]) / passo).astype(np.int64), 0, m - 2)
    f = (tc - g[i]) / passo
    lin = np.arange(m - 2)
    c0, c1, c2 = (np.bincount(lin + k, minlength=m).astype(np.float64) for k in range(3))
    p0, p1, p2 = c0 + 4.0 * c1 + c2, -2.0 * (c0 + c1), c0     # D^T D das segundas diferencas (5 diagonais)
    rob = np.ones(len(tc))
    z = np.zeros(m)
    r = L.copy()
    for _ in range(iteracoes):
        w = peso * rob
        d0 = suave * p0 + np.bincount(i, w * (1 - f) ** 2, m) + np.bincount(i + 1, w * f ** 2, m)
        d1 = suave * p1 + np.bincount(i, w * (1 - f) * f, m)
        d2 = suave * p2
        lado = lambda v: np.bincount(i, w * (1 - f) * v, m) + np.bincount(i + 1, w * f * v, m)   # noqa: E731
        z0 = musica._resolver_pentadiagonal(d0, d1, d2, lado(L) + 1e-12)
        qs = [lado((tr == s).astype(np.float64)) for s in livres]
        us = [musica._resolver_pentadiagonal(d0, d1, d2, q) for q in qs]
        A = np.zeros((len(livres), len(livres)))
        y = np.zeros(len(livres))
        for a_, s in enumerate(livres):
            sel = tr == s
            y[a_] = float((w[sel] * L[sel]).sum() - qs[a_] @ z0)
            for b_ in range(len(livres)):
                A[a_, b_] = -float(qs[a_] @ us[b_])
            A[a_, a_] += float(w[sel].sum())
        try:
            sol = np.linalg.solve(A + 1e-12 * np.eye(len(livres)), y)
        except np.linalg.LinAlgError:
            sol = np.zeros(len(livres))
        D[:] = 0.0
        z = z0.copy()
        for a_, s in enumerate(livres):
            D[s] = sol[a_]
            z -= sol[a_] * us[a_]
        r = L - D[tr] - (z[i] * (1 - f) + z[i + 1] * f)
        rn = r * np.sqrt(np.maximum(peso, 1e-6))
        esc = 1.4826 * float(np.median(np.abs(rn[conta]))) + 2e-5
        u = rn / (4.685 * esc)
        rob = np.where((np.abs(u) < 1.0) & conta, (1.0 - u ** 2) ** 2, 0.0)
    return g, musica.segurar_fora_das_medidas(g, z, tc, rob > 0.5), D, r, rob


def degraus(tc, L, conta, tr):
    """
    Saltos bruscos dentro de uma trilha (quadros perdidos na captura, emenda da fita, um corte pequeno): o desvio
    muda pelo menos DEGRAU_MIN_S entre duas medidas boas (`conta`) a menos de DEGRAU_DT_S uma da outra e CONTINUA
    mudado (a mediana das DEGRAU_DEPOIS medidas boas seguintes contra a das 5 anteriores). Uma variacao lenta e a
    propria fita: a curva segue. Um trecho curto deslocado que volta ao lugar fica para micro_desvios (1.6.1).
    Devolve [(trilha, t, tamanho_s)].
    """
    achados = []
    for s in np.unique(tr):
        sel = np.where((tr == s) & conta)[0]
        if len(sel) < 8:
            continue
        t, y = tc[sel], L[sel]
        k = 0
        while k < len(t) - 1:
            d = y[k + 1] - y[k]
            if abs(d) >= DEGRAU_MIN_S and t[k + 1] - t[k] <= DEGRAU_DT_S:
                antes, depois = y[max(0, k - 4):k + 1], y[k + 1:k + 1 + DEGRAU_DEPOIS]
                if len(antes) >= 3 and len(depois) >= DEGRAU_DEPOIS:
                    dd = float(np.median(depois) - np.median(antes))
                    firme = np.abs(depois - np.median(depois)).max() < 0.4 * abs(dd) and \
                        np.abs(antes - np.median(antes)).max() < 0.4 * abs(dd)
                    if abs(dd) >= DEGRAU_MIN_S and dd * d > 0 and firme:
                        achados.append((int(s), float(0.5 * (t[k] + t[k + 1])), dd))
                        k += 4
            k += 1
    return achados


# ================================================================= etapa 4: semelhanca por quadro e prova do corte
class _Quadros:
    """
    Semelhanca (correlacao normalizada, banda de 80 a 1000 Hz, busca de +-2 ms) do clipe com a master colocada por
    UMA trilha, em quadros de 100 ms. Guarda o clipe e a master filtrados uma vez so.
    """

    def __init__(self, ref, mus, sr, atempo, deriva=None, sinal=1.0):
        self.sr, self.atempo, self.deriva = sr, float(atempo), deriva
        self.refb = musica._banda(sinal * ref, sr)
        self.musb = musica._banda(mus, sr)
        self.n = len(ref)

    def medir(self, atraso, t0, t1, quadro_s=QUADRO_S, passo_s=QUADRO_PASSO_S, busca_s=QUADRO_BUSCA_S):
        """(tempos, semelhanca, energia_da_master, valido) dos quadros de [t0, t1] (s do clipe)."""
        sr = self.sr
        L, H, K = int(round(quadro_s * sr)), max(1, int(round(passo_s * sr))), max(1, int(round(busca_s * sr)))
        i_a = max(0, int(t0 * sr) - K)
        i_b = min(self.n, int(np.ceil(t1 * sr)) + L + K)
        if i_b - i_a < L + 2 * K + 1:
            z = np.zeros(0)
            return z, z, z, np.zeros(0, bool)
        m, ok = _colocar_trilha(self.musb, i_b - i_a, sr, atraso, self.atempo, self.deriva, i_a)
        inis = np.arange(K, i_b - i_a - L - K, H)
        g, e, c = musica._ganhos(self.refb[i_a:i_b], m, ok, inis, L, K)
        return (i_a + inis + L / 2.0) / sr, c, e, np.isfinite(g)


def provar_corte(q, atraso_a, atraso_b, t0, t1, cancelar=None):
    """
    A prova de um corte entre a trilha A (antes) e a B (depois), olhando o clipe de t0 a t1.
    Devolve dict: t (o ponto do corte, s do clipe), ganho_antes (quanto A bate MELHOR que B antes do ponto),
    ganho_depois (quanto B bate melhor que A depois), ncc_antes / ncc_depois (semelhanca tipica da trilha certa de
    cada lado), vazio (ini, fim): o trecho em volta do ponto em que o clipe nao tem a musica (nenhuma das duas bate).
    """
    _cancelado(cancelar)
    ta, sa, ea, va = q.medir(atraso_a, t0, t1)
    tb, sb, eb, vb = q.medir(atraso_b, t0, t1)
    n = min(len(ta), len(tb))
    vazio = {"t": 0.5 * (t0 + t1), "ganho_antes": 0.0, "ganho_depois": 0.0, "ncc_antes": 0.0, "ncc_depois": 0.0,
             "vazio": (0.5 * (t0 + t1), 0.5 * (t0 + t1))}
    if n < 4:
        return vazio
    t, sa, sb, ea, eb, va, vb = ta[:n], sa[:n].copy(), sb[:n].copy(), ea[:n], eb[:n], va[:n], vb[:n]
    # quadros em que a master esta em silencio (uma pausa da propria musica) nao dizem nada
    for s, e, v in ((sa, ea, va), (sb, eb, vb)):
        com = v & (e > 0)
        piso = 1e-3 * float(np.median(e[com])) if com.any() else 0.0
        s[~(v & (e > piso))] = 0.0
    dif = np.clip(sa, 0, None) - np.clip(sb, 0, None)
    D = np.concatenate([[0.0], np.cumsum(dif)])               # D[k]: o corte logo antes do quadro k
    k = int(np.argmax(D))
    topo = D[k]
    # plato: em volta do maximo, onde nenhuma das duas bate (D quase nao muda)
    lo = k
    while lo > 0 and D[lo - 1] >= topo - 1.0 and max(sa[lo - 1], sb[lo - 1]) < SEM_MUSICA:
        lo -= 1
    hi = k
    while hi < n and D[hi + 1] >= topo - 1.0 and max(sa[hi], sb[hi]) < SEM_MUSICA:
        hi += 1
    passo = float(np.median(np.diff(t))) if n > 1 else QUADRO_PASSO_S
    borda = lambda j: float(t[j] - passo / 2.0) if j < n else float(t[-1] + passo / 2.0)   # noqa: E731
    antes, depois = sa[:k], sb[k:]
    return {"t": borda(k), "ganho_antes": float(topo), "ganho_depois": float(topo - D[-1]),
            "ncc_antes": float(np.median(antes[antes > 0])) if (antes > 0).any() else 0.0,
            "ncc_depois": float(np.median(depois[depois > 0])) if (depois > 0).any() else 0.0,
            "vazio": (borda(lo), borda(hi))}


def afinar_corte(q, atraso_a, atraso_b, t, raio=0.15, lado=1.0):
    """
    O ponto exato do corte, amostra a amostra, em volta de t: a soma acumulada de clipe x (master_A - master_B).
    Antes do corte o clipe e a master pela trilha A (cada amostra soma A^2 - A.B, positivo em media); depois e a
    master pela trilha B (soma negativa). O maximo da soma e o ponto em que o clipe troca de uma para a outra.
    Usa todas as amostras (sem quadros): resolve o corte em poucos milissegundos mesmo com o chiado da fita.
    Antes, cada trilha e encaixada no clipe com folga de +-2 ms (no segundo `lado` antes / depois do ponto), porque
    perto de um corte a curva da fita e interpolada (nao ha janela de medida inteira de um lado so).
    """
    sr = q.sr
    K = max(1, int(round(QUADRO_BUSCA_S * sr)))
    i_a, i_b = max(0, int((t - raio - lado) * sr)), min(q.n, int((t + raio + lado) * sr))
    i_t = int(round(t * sr)) - i_a
    if i_b - i_a < 16 * K or i_t <= 2 * K or i_t >= i_b - i_a - 2 * K:
        return t
    ma, _ = _colocar_trilha(q.musb, i_b - i_a + 2 * K, sr, atraso_a, q.atempo, q.deriva, i_a - K)
    mb, _ = _colocar_trilha(q.musb, i_b - i_a + 2 * K, sr, atraso_b, q.atempo, q.deriva, i_a - K)
    ref = q.refb[i_a:i_b].astype(np.float64)
    n = len(ref)
    guarda = int(0.05 * sr)

    def encaixar(m, a, b):                                    # o deslocamento (+-K) que mais bate no trecho [a, b)
        a, b = max(0, a), min(n, b)
        if b - a < 4 * K:
            return m[K:K + n].astype(np.float64)
        pontos = [float(ref[a:b] @ m[K + d + a:K + d + b]) for d in range(-K, K + 1)]
        d = int(np.argmax(pontos)) - K
        return m[K + d:K + d + n].astype(np.float64)
    xa_ = encaixar(ma, 0, i_t - guarda)
    xb_ = encaixar(mb, i_t + guarda, n)
    j0, j1 = max(0, i_t - int(raio * sr)), min(n, i_t + int(raio * sr))
    C = np.concatenate([[0.0], np.cumsum(ref[j0:j1] * (xa_[j0:j1] - xb_[j0:j1]))])
    if float(C.max() - C.min()) <= 0:
        return t
    return (i_a + j0 + int(np.argmax(C))) / float(sr)


# ================================================================= etapa 4b: trechos curtos deslocados (1.6.1)
#
# O caso: o clipe fica alguns segundos com a musica deslocada uns poucos milissegundos (37 ms em "You, You", do
# Malaria!) e depois volta ao lugar. Quadros perdidos ou repetidos na captura, uma emenda da fita, o audio de uma
# cena montado um quadro fora. Para as janelas de 4 s da etapa 3 isso e invisivel: um trecho de 1 a 6 s nao enche
# uma janela, o pico da correlacao fica fraco (Q < 1,3) e a janela nao conta; a curva da fita (lisa) nao acompanha
# um degrau, e a deteccao de degraus precisa de 5 medidas firmes de cada lado. A conferencia final, que mede o
# arquivo pronto, via o deslocamento e acusava; agora ele e achado e provado antes, quadro a quadro.
#
# Como: em quadros de 100 ms (a cada 50 ms), a semelhanca do clipe com a master colocada pela trilha e DESLOCADA d,
# para d de -150 a +150 ms (P[quadro, d]). Um caminho de maior evidencia (como o da etapa 2, em escala fina) anda
# por d: ficar onde esta nao custa nada; mudar custa MICRO_SALTO. Onde o caminho sai de d = 0, ha um candidato. Ele
# so vale com prova: dentro, o deslocamento bate melhor (por pelo menos 1 s, na maioria dos quadros, com a musica
# claramente presente); fora, ate 3 s de cada lado, a trilha volta a bater melhor (o trecho tem comeco e fim, nao e
# a trilha inteira fora). O deslocamento exato vem da correlacao de fase do trecho todo e as pontas, da soma
# acumulada amostra a amostra (afinar_corte). Cada ponta vira um corte 'micro' (mostrado e confirmado como os
# outros); a master continua inteira, so salta aqueles milissegundos, como o clipe.
def _maximo_movel(x, k):
    """Maximo de x (2D, por linha) em janelas de 2k+1 colunas; nas bordas, so com o que existe."""
    y = x.copy()
    for s in range(1, int(k) + 1):
        np.maximum(y[:, s:], x[:, :-s], out=y[:, s:])
        np.maximum(y[:, :-s], x[:, s:], out=y[:, :-s])
    return y


def semelhanca_por_deslocamento(refb, musb, ok, i_ini, i_fim, sr, max_s=MICRO_MAX_S, bin_s=MICRO_BIN_S,
                                quadro_s=QUADRO_S, passo_s=QUADRO_PASSO_S, busca_s=QUADRO_BUSCA_S, cancelar=None):
    """
    Semelhanca (correlacao normalizada) de cada quadro do clipe em [i_ini, i_fim) (amostras) com a master colocada
    por UMA trilha e deslocada d, para d de -max_s a +max_s (d > 0: a master tocada d mais tarde).
      refb, musb: o clipe e a master (ja na linha do tempo do clipe) filtrados na banda de _Quadros;
      ok: onde a master existe (fora da musica, nada a comparar).
    Em degraus de bin_s; cada degrau fica com o melhor valor em +-busca_s (a mesma folga dos quadros de 100 ms).
    Devolve (t, d, P, valido): o centro de cada quadro (s), os deslocamentos (s), P[quadro, deslocamento] e quais
    quadros tem medida (a master existe e tem som em toda a faixa procurada; nos outros P = 0: sem evidencia).
    As contas sao por FFT, em blocos: a musica inteira, +-150 ms, leva uns 2 s.
    """
    L, H = int(round(quadro_s * sr)), max(1, int(round(passo_s * sr)))
    D, K, B = int(round(max_s * sr)), int(round(busca_s * sr)), max(1, int(round(bin_s * sr)))
    n = min(len(refb), len(musb))
    centros = np.arange(-((D - K) // B) * B, D - K + 1, B)
    i_ini, i_fim = max(int(i_ini), D), min(int(i_fim), n - D)
    if i_fim - i_ini < L:
        return np.zeros(0), centros / float(sr), np.zeros((0, len(centros)), np.float32), np.zeros(0, bool)
    inis = np.arange(i_ini, i_fim - L + 1, H)
    N = 1 << int(np.ceil(np.log2(2 * L + 2 * D)))
    mb = np.asarray(musb, dtype=np.float64)
    e2 = np.concatenate([[0.0], np.cumsum(mb * mb)])
    sem_master = np.concatenate([[0], np.cumsum(~np.asarray(ok, dtype=bool))])   # amostras sem master ate i
    e0 = e2[inis + L] - e2[inis]
    piso = 1e-3 * float(np.median(e0[e0 > 0])) if (e0 > 0).any() else 0.0        # master em silencio: -30 dB
    P = np.zeros((len(inis), len(centros)), np.float32)
    valido = np.zeros(len(inis), bool)
    desl = np.arange(2 * D + 1)
    for b0 in range(0, len(inis), 256):
        _cancelado(cancelar)
        ii = inis[b0:b0 + 256]
        R = np.stack([refb[i:i + L] for i in ii]).astype(np.float64)
        M = np.stack([mb[i - D:i + L + D] for i in ii])
        C = np.fft.irfft(np.conj(np.fft.rfft(R, N, axis=1)) * np.fft.rfft(M, N, axis=1), N, axis=1)[:, :2 * D + 1]
        ini_m = ii[:, None] - D + desl[None, :]                  # coluna j de C: a master deslocada D - j amostras
        Em = e2[ini_m + L] - e2[ini_m]
        Er = (R * R).sum(1)
        ncc = (C / np.sqrt(Em * Er[:, None] + 1e-12))[:, ::-1]   # agora a coluna j e o deslocamento j - D
        ncc[Em[:, ::-1] <= piso] = 0.0
        P[b0:b0 + len(ii)] = _maximo_movel(ncc, K)[:, D + centros]
        sem = sem_master[ii + L + D] - sem_master[ii - D]
        valido[b0:b0 + len(ii)] = (sem == 0) & (Er > 1e-9) & (e0[b0:b0 + len(ii)] > piso)
    P[~valido] = 0.0
    return (inis + L / 2.0) / sr, centros / float(sr), P, valido


def caminho_fino(P, b0, salto=MICRO_SALTO):
    """
    O caminho de maior evidencia pelos deslocamentos, quadro a quadro (a etapa 2 em escala fina): ficar no mesmo
    deslocamento nao custa nada; mudar para outro custa `salto`. Comeca na trilha (o deslocamento b0); quadros sem
    medida (P = 0) nao puxam para lado nenhum. Desempate: o deslocamento menor. Devolve o indice de cada quadro.
    """
    n, nb = P.shape
    if n == 0:
        return np.zeros(0, np.int64)
    pena = 1e-4 * np.abs(np.arange(nb) - b0)
    V = P[0] - pena - salto
    V[b0] = P[0, b0]
    de_salto = np.zeros((n, nb), bool)
    origem = np.zeros(n, np.int64)
    for j in range(1, n):
        k = int(np.argmax(V))
        pular = V[k] - salto
        de_salto[j] = pular > V
        origem[j] = k
        V = np.where(de_salto[j], pular, V) + P[j] - pena
    b = np.empty(n, np.int64)
    b[-1] = int(np.argmax(V))
    for j in range(n - 1, 0, -1):
        b[j - 1] = origem[j] if de_salto[j, b[j]] else b[j]
    return b


def micro_desvios(xa, xb, sr, atempo, atrasos, inis, fins, deriva=None, sinal=1.0, cancelar=None):
    """
    Trechos curtos do clipe em que a musica esta DESLOCADA alguns milissegundos em relacao a trilha em que estao
    (veja o comeco desta etapa). xa: som do clipe; xb: a master (tempo original); a trilha k (atraso atrasos[k])
    vale de inis[k] a fins[k] (s do clipe); deriva: a curva da fita; sinal: -1 se o clipe esta invertido.
    Devolve (achados, recusados):
      achados: [{"trilha", "ini", "fim", "d", "ganho", "vantagem", "concorda", "s_dentro", "s_antes", "s_depois",
                 "ganho_antes", "ganho_depois", "q", "ponta_ini", "ponta_fim"}]
               ini/fim: s do clipe, no ponto exato; d (s): a master toca d mais tarde ali (> 0: o clipe repetiu um
               pedacinho; < 0: pulou); ponta_ini/ponta_fim: o trecho comeca/acaba junto com a trilha (um corte ou a
               ponta da musica: dali nao ha o que comparar);
      recusados: [{"t", "salto_s", "motivo": "micro_sem_prova"}] candidatos de pelo menos meio segundo sem prova.
    """
    xa, xb = _f32(xa), _f32(xb)
    n = len(xa)
    q = _Quadros(xa, xb, sr, atempo, deriva, sinal)
    ref = (sinal * xa).astype(np.float32)
    D = int(round(MICRO_MAX_S * sr))
    folga = D + int(0.5 * sr)                                  # (a banda e filtrada com sobra: sem efeito de borda)
    achados, recusados = [], []
    nf = int(round(MICRO_FORA_S / QUADRO_PASSO_S))
    for k, a in enumerate(atrasos):
        t_a, t_b = max(0.0, float(inis[k])), min(n / float(sr), float(fins[k]))
        if t_b - t_a < MICRO_DUR_MIN_S + 2 * QUADRO_S:
            continue
        i_a, i_b = int(round(t_a * sr)), int(round(t_b * sr))
        j_a, j_b = max(0, i_a - folga), min(n, i_b + folga)
        y = np.zeros(n, np.float32)
        ok = np.zeros(n, bool)
        y[j_a:j_b], ok[j_a:j_b] = _colocar_trilha(xb, j_b - j_a, sr, a, atempo, deriva, j_a)
        yb = np.zeros(n, np.float32)
        yb[j_a:j_b] = musica._banda(y[j_a:j_b], sr)
        t, ds, P, val = semelhanca_por_deslocamento(q.refb, yb, ok, i_a, i_b, sr, cancelar=cancelar)
        if len(t) < 4:
            continue
        b0 = int(np.argmin(np.abs(ds)))
        cam = caminho_fino(P, b0)
        j = 0
        while j < len(cam):
            if cam[j] == b0:
                j += 1
                continue
            j1 = j
            while j1 + 1 < len(cam) and cam[j1 + 1] == cam[j]:
                j1 += 1
            achado = _provar_micro(t, ds, P, val, j, j1, int(cam[j]), b0, nf)
            j0_, j = j, j1 + 1
            if achado is None:
                continue
            if "motivo" in achado:
                if achado["dur"] >= 0.5 * MICRO_DUR_MIN_S and abs(ds[cam[j0_]]) >= MICRO_MIN_S:
                    recusados.append({"t": float(achado["ini"]), "salto_s": float(-ds[cam[j0_]] * atempo),
                                      "motivo": "micro_sem_prova"})
                continue
            # CONFIRMACAO pela correlacao de fase do trecho todo, na banda larga (150 a 3500 Hz), procurando em toda a
            # faixa (+-150 ms): o pico tem que estar no deslocamento achado, claramente acima de qualquer outro (o da
            # propria trilha incluido). Os quadros usam a banda de 80 a 1000 Hz, a unica em que o som de uma fita
            # gasta ainda bate; mas nela um baixo ou um bumbo quase periodicos as vezes batem um pouco melhor alguns
            # ms ao lado (a fase da fita nos graves). Na banda larga cada frequencia pesa igual e o pico e o do
            # instante certo. O deslocamento exato (fracao de ms) e o desse pico.
            s0, s1 = int((achado["ini"] + 0.05) * sr), int((achado["fim"] - 0.05) * sr)
            dv = float(ds[cam[j0_]])
            if s1 - s0 < int(0.5 * sr):
                continue
            x, p1, p2 = musica._atraso_gcc(ref[s0:s1], y[s0:s1], sr, MICRO_MAX_S)
            _x0, na_trilha, _ = musica._atraso_gcc(ref[s0:s1], y[s0:s1], sr, 0.003)      # o pico da propria trilha
            d = -x
            achado["q"] = float(p1 / max(na_trilha, p2 / MICRO_Q_MIN * MICRO_Q_GLOBAL_MIN, 1e-9))
            if abs(d - dv) > MICRO_CONFIRMA_S or abs(d) < MICRO_MIN_S or p1 < MICRO_Q_MIN * max(na_trilha, 0.0) \
                    or p1 < MICRO_Q_GLOBAL_MIN * p2:
                continue
            # as pontas exatas, amostra a amostra (as que nao coincidem com a ponta da trilha)
            dur = achado["fim"] - achado["ini"]
            raio, lado = min(0.25, 0.3 * dur), min(1.0, 0.8 * dur)
            if achado["ponta_ini"]:
                achado["ini"] = t_a
            else:
                achado["ini"] = afinar_corte(q, a, a + d, achado["ini"], raio, lado)
            if achado["ponta_fim"]:
                achado["fim"] = t_b
            else:
                achado["fim"] = afinar_corte(q, a + d, a, achado["fim"], raio, lado)
            if achado["fim"] - achado["ini"] < 0.5 * MICRO_DUR_MIN_S:
                continue
            achado.update(trilha=k, d=float(d))
            achado.pop("dur", None)
            achados.append(achado)
    return achados, recusados


def _provar_micro(t, ds, P, val, j0, j1, b, b0, nf):
    """
    A prova de um candidato do caminho fino (quadros j0..j1 no deslocamento b; b0 = a trilha). Devolve None (nada a
    registrar), {"motivo", "ini", "dur"} (sem prova) ou o achado (sem "d", "trilha" e "q", que o chamador poe).
    """
    n = len(t)
    meio = QUADRO_S / 2.0
    ini, fim = float(t[j0] - meio), float(t[j1] + meio)
    dentro = np.arange(j0, j1 + 1)
    dentro = dentro[val[dentro]]
    if len(dentro) < 4:
        return None
    dif = P[dentro, b] - P[dentro, b0]
    ganho = float(dif.sum())
    res = {"ini": ini, "fim": fim, "dur": fim - ini, "ganho": ganho, "vantagem": ganho / len(dentro),
           "concorda": float((dif > 0).mean()), "s_dentro": float(np.median(P[dentro, b]))}
    # fora: ate 3 s de cada lado, so quadros medidos; "ponta" quando nao ha nenhum (comeco/fim da trilha ou da musica)
    antes = np.arange(max(0, j0 - nf), j0)
    antes = antes[val[antes]]
    depois = np.arange(j1 + 1, min(n, j1 + 1 + nf))
    depois = depois[val[depois]]
    res["ponta_ini"] = len(antes) < 4 and not val[:j0].any()
    res["ponta_fim"] = len(depois) < 4 and not val[j1 + 1:].any()
    res["ganho_antes"] = float((P[antes, b0] - P[antes, b]).sum()) if len(antes) else 0.0
    res["ganho_depois"] = float((P[depois, b0] - P[depois, b]).sum()) if len(depois) else 0.0
    res["s_antes"] = float(np.median(P[antes, b0])) if len(antes) else 0.0
    res["s_depois"] = float(np.median(P[depois, b0])) if len(depois) else 0.0
    prova_antes = res["ganho_antes"] >= MICRO_GANHO_FORA
    prova_depois = res["ganho_depois"] >= MICRO_GANHO_FORA
    dentro_ok = (res["dur"] >= MICRO_DUR_MIN_S and ganho >= MICRO_GANHO_MIN and res["vantagem"] >= MICRO_VANTAGEM_MIN
                 and res["concorda"] >= MICRO_CONCORDA_MIN and res["s_dentro"] >= MICRO_SEMELHANCA_MIN)
    lados_ok = (prova_antes or res["ponta_ini"]) and (prova_depois or res["ponta_fim"]) and (prova_antes or prova_depois)
    if not (dentro_ok and lados_ok):
        res["motivo"] = "micro_sem_prova"
    return res


def pedacos_com_micro(pedacos, atempo, achados):
    """
    Os pedacos [[ini_clipe, fim_clipe, ini_master]] com os trechos deslocados (micro_desvios, com "trilha" = o
    indice do pedaco em ordem de ini_clipe) separados: cada trecho vira um pedaco com o deslocamento, e o que sobra
    do pedaco original continua como estava. Mesmo formato na saida.
    """
    atr, inis, fins = _trilhas_dos_pedacos(pedacos, atempo)
    novos = []
    for k, (a, i0, f0) in enumerate(zip(atr, inis, fins)):
        marcas = [(i0, a)]
        for x in sorted((x for x in achados if x["trilha"] == k), key=lambda x: x["ini"]):
            if x["ini"] <= i0 + 1e-6:
                marcas[0] = (i0, a + x["d"])
            else:
                marcas.append((x["ini"], a + x["d"]))
            if x["fim"] < f0 - 1e-6:
                marcas.append((x["fim"], a))
        for m, (ti, at) in enumerate(marcas):
            tf = marcas[m + 1][0] if m + 1 < len(marcas) else f0
            ti = max(ti, at)                                   # (nada antes do comeco da master)
            if tf - ti > 1e-4:
                novos.append([float(ti), float(tf), float((ti - at) * atempo)])
    return novos


# ================================================================= o alinhamento completo
def _trilhas_para_pedacos(atrasos, cortes, atempo, dur_clipe, dur_mus):
    """
    Pedacos [[ini_clipe, fim_clipe, ini_master]] das trilhas. cortes[k] = (fim_da_trilha_k, inicio_da_trilha_k+1)
    (iguais num corte seco; diferentes numa pausa do clipe, onde entra silencio).
    """
    pedacos = []
    for k, a in enumerate(atrasos):
        ini = cortes[k - 1][1] if k > 0 else 0.0
        fim = cortes[k][0] if k < len(cortes) else dur_clipe
        fi = max(ini, a, 0.0)                                  # nada antes do comeco da master
        ff = min(fim, a + dur_mus / atempo, dur_clipe)         # ... nem depois do fim dela
        if ff - fi > 0.02:
            pedacos.append([float(fi), float(ff), float(max(0.0, (fi - a) * atempo))])
    return pedacos


def _classificar_defeito(ref, sr, t0, t1, rel_energia):
    """'mudez' (o clipe ficou quase sem som), 'ruido' (estatica: som sem tom nenhum) ou 'outro_som' (fala, vinheta)."""
    if rel_energia < 0.1:
        return "mudez"
    x = ref[int(t0 * sr):int(t1 * sr)].astype(np.float64)
    if len(x) < 256:
        return "outro_som"
    esp = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2 + 1e-18
    f = np.fft.rfftfreq(len(x), 1.0 / sr)
    esp = esp[(f >= 300) & (f <= 3400)]
    # espectro em bandas de ~100 Hz: a estatica enche todas por igual; fala e musica tem picos e vales
    k = max(1, len(esp) // 31)
    bandas = esp[:len(esp) // k * k].reshape(-1, k).mean(axis=1)
    plano = float(np.exp(np.mean(np.log(bandas))) / np.mean(bandas))
    return "ruido" if plano > 0.6 else "outro_som"


def defeitos_do_clipe(q, ref, sr, atrasos, inis, fins, cancelar=None):
    """
    Trechos do clipe, no MEIO da musica, em que ele nao bate com a master (e ela tem som ali): defeitos da fita,
    falas, vinhetas. A master segue inteira por baixo deles. A trilha k vale de inis[k] a fins[k] (s do clipe).
    Devolve ([{"ini", "fim", "tipo"}], cobertura): a cobertura e a fracao dos quadros com musica em que o clipe
    bate com a master.
    """
    achados, bate, total = [], 0, 0
    for k, a in enumerate(atrasos):
        _cancelado(cancelar)
        t, s, e, v = q.medir(a, inis[k], fins[k])
        if not len(t):
            continue
        com = v & (e > 0)
        if com.sum() < 10:
            continue
        tem = com & (e > 1e-2 * float(np.median(e[com])))      # a master tem som (-20 dB do tipico)
        bom = s >= SEM_MUSICA
        tipico = float(np.median(s[tem & bom])) if (tem & bom).any() else 0.0
        if tipico <= 0:
            continue
        ruim = tem & (s < max(SEM_MUSICA, 0.5 * tipico))
        total += int(tem.sum())
        bate += int((tem & ~ruim).sum())
        onde_bate = np.where(tem & ~ruim)[0]
        if not len(onde_bate):
            continue
        i = int(onde_bate[0])                                  # (antes do 1o e depois do ultimo quadro que bate
        while i <= onde_bate[-1]:                              #  sao as PONTAS da musica no clipe, nao defeitos)
            if not ruim[i]:
                i += 1
                continue
            j = i
            while j + 1 <= onde_bate[-1] and (ruim[j + 1] or not tem[j + 1]):
                j += 1
            d0, d1 = float(t[i] - QUADRO_S / 2), float(t[j] + QUADRO_S / 2)
            if d1 - d0 >= DEFEITO_MIN_S:
                # energia do clipe no defeito, em relacao aos 2 s anteriores
                i_a, i_b = int(d0 * sr), int(d1 * sr)
                viz = q.refb[max(0, i_a - 2 * sr):i_a]
                e_ali = float(np.mean(q.refb[i_a:i_b].astype(np.float64) ** 2)) if i_b > i_a else 0.0
                e_viz = float(np.mean(viz.astype(np.float64) ** 2)) if len(viz) else e_ali
                achados.append({"ini": d0, "fim": d1,
                                "tipo": _classificar_defeito(ref, sr, d0, d1, e_ali / (e_viz + 1e-12))})
            i = j + 1
    return achados, (bate / total if total else 0.0)


class _Estado:
    """
    O alinhamento em construcao: a velocidade (atempo), o atraso de cada trilha e os cortes entre elas.
    cortes[k] = (fim_da_trilha_k, inicio_da_trilha_k+1), em s do clipe: iguais num corte seco; diferentes numa
    pausa do clipe (entre os dois fica silencio).
    """

    def __init__(self, xa, xb, sr, atempo, atrasos, cortes):
        self.xa, self.xb, self.sr = xa, xb, sr
        self.atempo, self.atrasos, self.cortes = float(atempo), list(atrasos), list(cortes)
        self.sinal, self.curva = 1.0, None
        self.validas = None                 # numeros das janelas em que o clipe tem a musica (ultima passada larga)
        self.dur_f, self.dur_m = len(xa) / float(sr), len(xb) / float(sr)

    def inicios(self):
        return [0.0] + [c[1] for c in self.cortes]

    def fins(self):
        return [c[0] for c in self.cortes] + [self.dur_f]

    def colocar(self, deriva=None):
        """A master na linha do tempo do clipe pelas trilhas atuais: (audio, de_qual_trilha)."""
        inis = [-np.inf] + [c[1] for c in self.cortes]         # (numa pausa, o intervalo fica sem musica)
        fins = [c[0] for c in self.cortes] + [np.inf]
        return _colocar(self.xb, self.atrasos, inis, fins, len(self.xa), self.sr, self.atempo, deriva)

    def afinar(self, busca, com_curva=False, cancelar=None):
        """
        Mede os desvios pela forma de onda e leva para o estado a velocidade, o atraso de cada trilha e a curva
        da fita. com_curva: mede em volta da curva que ja esta no estado (refinamento). None se nao deu para medir.
        """
        deriva = self.curva if com_curva else None
        m, idx = self.colocar(deriva)
        tc, L, Q, tr, jan = medir_residuos(self.sinal * self.xa, m, idx, self.sr, busca, cancelar)
        # as janelas em que o clipe TEM a musica: decididas na passada larga (pico claro + uma vizinha que concorda);
        # a passada fina procura numa faixa estreita, onde o ruido passa no teste do pico com muito mais facilidade
        if not com_curva or self.validas is None:
            conta = musica.medidas_que_contam(tc, L, Q, musica.FITA_TOL_LARGA, tr)
            self.validas = jan[conta]
        else:
            conta = musica.medidas_que_contam(tc, L, Q, musica.FITA_TOL_FINA, tr, np.isin(jan, self.validas))
        if conta.sum() < 4:
            return None
        onde = np.where(idx >= 0)[0]
        g, z, D, res, rob = ajustar_curva(tc, L, Q, tr, len(self.atrasos), onde[0] / self.sr, onde[-1] / self.sr,
                                          conta=conta)
        if deriva is not None:                                 # soma com a curva em volta da qual foi medido
            z = z + deriva(g)
        # nivel e tendencia (velocidade) vao para os atrasos e para a velocidade; a curva fica so com o que varia.
        # A reta e ajustada SO nos instantes medidos de verdade: onde o clipe nao tem a musica (uma fala antes dela,
        # um defeito) nao ha nada que diga a velocidade, e a curva ali esta apenas "segurada".
        tb = tc[rob > 0.5]
        zb = np.interp(tb, g, z) if len(tb) else np.zeros(0)
        if len(tb) >= 8 and float(tb.max() - tb.min()) >= 8.0:
            beta, d0 = np.polyfit(tb, zb, 1)
        else:
            beta, d0 = 0.0, float(np.median(zb)) if len(zb) else float(np.median(z))
        self.atrasos = [(a - D[k] - d0) / (1.0 + beta) for k, a in enumerate(self.atrasos)]
        self.atempo *= (1.0 + beta)
        resto = (z - (d0 + beta * g)) / (1.0 + beta)
        self.curva = musica.CurvaFita({"t0": float(g[0]), "passo": float(musica.FITA_GRADE_S), "d": resto})
        boas = rob > 0.5
        rm = musica.curva_no_trecho_medido(g, resto, tc, boas)   # (a variacao da fita: so pelo trecho medido)
        return {"tc": tc, "L": L, "Q": Q, "tr": tr, "boas": boas, "conta": conta,
                "resto_s": float(np.percentile(np.abs(res[boas]), 90)) if boas.any() else 0.0,
                "faixa_s": (float(rm.min()), float(rm.max()))}

    def dividir_nos_degraus(self, med):
        """Degraus bruscos dentro de uma trilha viram trilhas novas (candidatos a corte, provados depois)."""
        achados = degraus(med["tc"], med["L"], med["conta"], med["tr"])
        for s in sorted({d[0] for d in achados}, reverse=True):
            a, pos = self.atrasos[s], s
            for _s, t_deg, tam in sorted((d for d in achados if d[0] == s), key=lambda x: x[1]):
                a -= tam                                       # a master esta `tam` mais atrasada dali em diante
                pos += 1
                self.atrasos.insert(pos, a)
                self.cortes.insert(pos - 1, (t_deg, t_deg))
        return len(achados)

    def provar_cortes(self, rejeitados, provas, cancelar=None):
        """
        Prova cada corte (provar_corte). Os provados ganham o ponto exato (ou viram pausa); nos nao provados as duas
        trilhas viram uma so, e o candidato vai para `rejeitados`. Devolve True se a estrutura mudou.
        """
        q = _Quadros(self.xa, self.xb, self.sr, self.atempo, self.curva, self.sinal)
        mudou, k = False, 0
        while k < len(self.cortes):
            _cancelado(cancelar)
            t0 = self.cortes[k - 1][1] if k > 0 else 0.0
            t1 = self.cortes[k + 1][0] if k + 1 < len(self.cortes) else self.dur_f
            a, b = self.atrasos[k], self.atrasos[k + 1]
            p = provar_corte(q, a, b, t0, t1, cancelar)
            if p["ganho_antes"] >= GANHO_MIN and p["ganho_depois"] >= GANHO_MIN:
                v0, v1 = p["vazio"]
                extra = b - a                                  # > 0: o clipe tem tempo a mais (parou a musica)
                if extra >= PAUSA_MIN_S and (v1 - v0) >= 0.6 * extra:
                    novo = (v0, v0 + extra)                    # pausa: a master espera em silencio e continua
                else:
                    t_c = afinar_corte(q, a, b, p["t"])
                    novo = (t_c, t_c)
                if abs(novo[0] - self.cortes[k][0]) > 0.5 or abs(novo[1] - self.cortes[k][1]) > 0.5:
                    mudou = True                               # (o ponto andou muito: as medidas mudam de trilha)
                self.cortes[k] = novo
                provas[k] = p
                k += 1
                continue
            fica_a = p["ganho_antes"] >= p["ganho_depois"]     # nao provado: fica a trilha com mais apoio
            rejeitados.append({"t": float(p["t"]), "salto_s": float((a - b) * self.atempo),
                               "motivo": "sem_prova_depois" if fica_a else "sem_prova_antes"})
            del self.atrasos[k + 1 if fica_a else k]
            del self.cortes[k]
            for i in sorted(provas):
                if i >= k:
                    v = provas.pop(i)
                    if i > k:
                        provas[i - 1] = v
            mudou = True
        return mudou

    def aplicar_micro(self, achados, provas):
        """
        Os trechos deslocados (micro_desvios) viram trilhas novas, com um corte seco 'micro' em cada ponta que nao e
        a ponta da trilha. provas: a prova de cada corte atual (lista na ordem de self.cortes). Devolve a lista nova
        (os cortes novos com a prova dos quadros). Um corte de edicao vizinho de um trecho deslocado tem o ponto
        exato procurado de novo (o lado dele mudou alguns milissegundos).
        """
        if not achados:
            return provas
        ini = self.inicios()
        por_trilha = []
        for k, a in enumerate(self.atrasos):
            marcas = [[ini[k], a, None]]                       # [comeco, atraso, prova do corte que abre o pedaco]
            for x in sorted((x for x in achados if x["trilha"] == k), key=lambda x: x["ini"]):
                entra = {"ncc_antes": x["s_antes"], "ncc_depois": x["s_dentro"], "ganho_antes": x["ganho_antes"],
                         "ganho_depois": x["ganho"], "micro": True}
                sai = {"ncc_antes": x["s_dentro"], "ncc_depois": x["s_depois"], "ganho_antes": x["ganho"],
                       "ganho_depois": x["ganho_depois"], "micro": True}
                if x["ponta_ini"]:
                    marcas[0][1] = a + x["d"]
                else:
                    marcas.append([x["ini"], a + x["d"], entra])
                if not x["ponta_fim"]:
                    marcas.append([x["fim"], a, sai])
            por_trilha.append(marcas)
        atrasos, cortes, novas = [], [], []
        for k, marcas in enumerate(por_trilha):
            for m, (t, at, p) in enumerate(marcas):
                if m > 0:
                    cortes.append((float(t), float(t)))
                    novas.append(p)
                atrasos.append(float(at))
            if k + 1 < len(por_trilha):
                cortes.append(self.cortes[k])
                novas.append(provas[k] if k < len(provas) else {})
        q = _Quadros(self.xa, self.xb, self.sr, self.atempo, self.curva, self.sinal)
        for k, c in enumerate(cortes):                         # o corte de edicao com um lado deslocado
            p = novas[k] or {}
            if p.get("micro") or c[0] != c[1]:
                continue
            vizinho = [x for x in achados if (x["ponta_fim"] and abs(x["fim"] - c[0]) < 1e-6) or
                       (x["ponta_ini"] and abs(x["ini"] - c[1]) < 1e-6)]
            if vizinho:
                t_c = afinar_corte(q, atrasos[k], atrasos[k + 1], c[0], 0.25, 1.0)
                lo = cortes[k - 1][1] if k > 0 else 0.0
                hi = cortes[k + 1][0] if k + 1 < len(cortes) else self.dur_f
                if lo + 0.05 < t_c < hi - 0.05:
                    cortes[k] = (t_c, t_c)
        self.atrasos, self.cortes = atrasos, cortes
        return novas


LIMITE_DERIVA_S = 0.003          # diferenca de velocidade que da menos que isto na musica inteira nao e corrigida


def _velocidade_redonda(r, r0, dur_s, limite_s):
    """
    A velocidade "redonda" que a medida `r` confirma: 1 (a master entra sem ser reamostrada) ou a do candidato `r0`
    da busca global, se a diferenca para ela der menos de `limite_s` na musica inteira (`dur_s`). None: nenhuma
    (a velocidade medida vale como esta).
    """
    for alvo in (1.0, float(r0)):
        if abs(r / alvo - 1.0) * dur_s <= limite_s:
            return alvo
    return None


def alinhar(xa, xb, sr=SR, max_offset_s=None, cancelar=None, msg=None, prog=None, faixa_dub=0):
    """
    Alinhamento guiado por referencia. xa: som do clipe; xb: a master (mono, `sr`, tempo original).
    Devolve dict (o mesmo formato de detectar_atraso.analisar_musica, mais os campos novos):
      status: OK | VELOCIDADE | DERIVA | CORTES | BAIXA_CONFIANCA;  atraso (s, do trecho principal);
      r, extra_r (tempo_clipe = r * extra_r * tempo_master + atraso);  confianca;  fita_ms;
      pedacos: [[ini_clipe, fim_clipe, ini_master]] (ini_master no tempo original da master);
      atempo: a velocidade com que os pedacos foram medidos (1 / (r * extra_r));
      cortes: [{"t", "salto_s", "silencio_s", "tipo", "ncc_antes", "ncc_depois", "ganho_antes", "ganho_depois"}]
              salto_s > 0: a master pula para frente (o clipe nao tem esse pedaco); < 0: volta (o clipe repete);
              tipo: 'corte' (edicao), 'pausa' (o clipe parou a musica: entra silencio) ou 'micro' (menos de 0,25 s:
              quadros perdidos na captura ou emenda da fita);
      rejeitados: [{"t", "salto_s", "motivo"}] candidatos a corte que NAO foram provados (a master segue inteira);
      defeitos: [{"ini", "fim", "tipo"}] trechos do clipe sem a musica, no meio dela (mudez, ruido, outro_som);
      cobertura: fracao da musica em que o clipe bate com a master;  polaridade: -1 se o clipe esta invertido;
      forma_de_onda: False se a conferencia pela onda nao foi possivel (so o ritmo/espectro bateu).
    """
    prog = prog or (lambda f: None)
    xa, xb = _f32(xa), _f32(xb)
    taxa = TAXA
    a, b = da.caracteristicas_audio(xa), da.caracteristicas_audio(xb)
    dur_f, dur_m = len(xa) / float(sr), len(xb) / float(sr)
    max_offset_s = float(max_offset_s or (max(dur_f, dur_m) + 5.0))
    escolhido, tabela = da.busca_global(a, b, taxa, max_offset_s, da.CANDIDATOS_MUSICA)
    r0 = float(escolhido["r"])
    _cancelado(cancelar)
    # a velocidade muda o TOM junto (fita, quadros): a master e comparada ja tocada na velocidade do clipe
    if abs(r0 - 1.0) > 1e-9:
        n = int(len(xb) * r0)
        bw = da.caracteristicas_audio(np.interp(np.arange(n) / r0, np.arange(len(xb)), xb).astype(np.float32))
    else:
        bw = b
    base = {"r": r0, "extra_r": 1.0, "escolhido": escolhido, "tabela": tabela, "metodo": "audio", "modo": "completo",
            "faixa_dub": faixa_dub, "musica": True, "tempo_grupos": "filme", "grupos": [], "falhas": [],
            "janelas": [], "n_boas": 0, "n_total": 0, "z_mediano": 0.0, "ncc_mediano": 0.0, "pedacos": [],
            "cortes": [], "rejeitados": [], "defeitos": [], "cobertura": 0.0, "polaridade": 1.0,
            "forma_de_onda": False, "atraso": float(escolhido["offset"]), "atempo": 1.0 / r0, "motor": "referencia",
            "micro": []}

    def baixa(motivo=""):
        base.update(status="BAIXA_CONFIANCA", confianca="BAIXA", motivo=motivo)
        return base

    try:
        cam = caminho(a, bw, taxa, int(round(escolhido["offset"] * taxa)), cancelar, lambda f: prog(0.5 * f))
    except SemCorrespondencia as e:
        return baixa(str(e))
    trechos = trechos_do_caminho(cam)
    forte = cam["ncc"] >= NCC_FORTE
    base["janelas"] = [{"t": float(t), "offset": float(o), "z": 0.0, "ncc": float(c)}
                       for t, o, c in zip(cam["t"], cam["atraso"], cam["ncc"])]
    base.update(n_total=len(cam["t"]), n_boas=int(forte.sum()),
                ncc_mediano=float(np.median(cam["ncc"][forte])) if forte.any() else 0.0,
                falhas=[float(t) for t, c in zip(cam["t"], cam["ncc"]) if c < PISO_NCC])
    base["z_mediano"] = 20.0 * base["ncc_mediano"]             # (so para o registro: na escala das dublagens)
    if not trechos:
        return baixa("nao_bate")
    prog(0.55)

    # ---- forma de onda
    inc = trechos[0]["inc"]
    est = _Estado(xa, xb, sr, (1.0 - inc) / r0, [s["atraso"] / (1.0 - inc) for s in trechos],
                  [(0.5 * (trechos[k]["t1"] + trechos[k + 1]["t0"]),) * 2 for k in range(len(trechos) - 1)])
    base["saltos_caminho"] = len(est.cortes)
    est.sinal = _polaridade(xa, *est.colocar(), sr, cancelar)
    base["polaridade"] = est.sinal
    med = est.afinar(BUSCA_LARGA_S, cancelar=cancelar)
    if med is None:                                            # so o ritmo/espectro bateu
        return _resultado_do_caminho(base, trechos, r0, dur_f, dur_m)
    rejeitados, provas = [], {}
    if est.dividir_nos_degraus(med):
        med = est.afinar(BUSCA_LARGA_S, cancelar=cancelar) or med
    prog(0.65)
    for volta in range(3):                                     # prova os cortes -> mede de novo, ate estabilizar
        if not est.cortes or not est.provar_cortes(rejeitados, provas, cancelar):
            break
        med = est.afinar(BUSCA_LARGA_S, cancelar=cancelar) or med
        prog(0.7 + 0.06 * volta)
    for _ in range(2):                                         # refinamento em volta da curva (fracao de ms)
        med2 = est.afinar(BUSCA_FINA_S, com_curva=True, cancelar=cancelar)
        if med2 is None:
            break
        med = med2
    prog(0.92)
    # ---- o clipe e a master sao a mesma gravacao, amostra a amostra?
    # (pelo menos 8 janelas com a musica, concordando entre si; e nao so um canto do clipe: 10% das janelas)
    boas = med["boas"]
    if boas.sum() < 8 or boas.mean() < 0.1 or med["resto_s"] > 0.02:
        return _resultado_do_caminho(base, trechos, r0, dur_f, dur_m)
    # Uma diferenca de velocidade que da menos de 3 ms na musica inteira nao vira correcao de velocidade (a curva
    # cuida do que sobrar). A velocidade volta a ser EXATAMENTE 1 (a master entra sem ser reamostrada: copia
    # exata), mesmo que a busca global tenha partido de outro candidato; se nao for 1, a do candidato.
    r = 1.0 / est.atempo
    pedacos = _trilhas_para_pedacos(est.atrasos, est.cortes, est.atempo, dur_f, dur_m)
    if not pedacos:
        return baixa("sem_musica")
    alvo = _velocidade_redonda(r, r0, min(dur_f, dur_m * r), LIMITE_DERIVA_S)
    if alvo is not None:
        ini, fim = est.inicios(), est.fins()
        for k, at in enumerate(est.atrasos):                   # o mesmo ponto da master no meio de cada trilha
            t_meio = 0.5 * (max(ini[k], at) + min(fim[k], at + dur_m * r))
            est.atrasos[k] = t_meio - (t_meio - at) * est.atempo * alvo
        est.atempo, r = 1.0 / alvo, alvo
        pedacos = _trilhas_para_pedacos(est.atrasos, est.cortes, est.atempo, dur_f, dur_m)
        if abs(alvo - r0) > 1e-12:                             # (a descricao da velocidade acompanha)
            r0 = alvo
            base["r"] = alvo
            base["escolhido"] = next((dict(x) for x in tabela if abs(x["r"] - alvo) < 1e-9), escolhido)
    # ---- 1.6.1: trechos curtos do clipe com a musica deslocada alguns ms (quadro a quadro, etapa 4b). Depois da
    # velocidade final: a velocidade redonda recentraliza o atraso de cada trilha no meio dela, e as duas pontas de
    # uma trilha separada por um trecho deslocado tem de continuar com o MESMO atraso.
    provas_lista = [provas.get(k, {}) for k in range(len(est.cortes))]
    micro, micro_rec = micro_desvios(xa, xb, sr, est.atempo, est.atrasos, est.inicios(), est.fins(), est.curva,
                                     est.sinal, cancelar)
    base["micro_recusados"] = len(micro_rec)       # (candidatos sem prova: so contados; quase sempre ruido)
    base["micro"] = [{"ini": float(x["ini"]), "fim": float(x["fim"]), "d_ms": 1000.0 * float(x["d"]),
                      "ganho": float(x["ganho"]), "q": float(x["q"])} for x in micro]
    if micro:
        provas_lista = est.aplicar_micro(micro, provas_lista)
        pedacos = _trilhas_para_pedacos(est.atrasos, est.cortes, est.atempo, dur_f, dur_m)
    prog(0.96)
    q = _Quadros(xa, xb, sr, est.atempo, est.curva, est.sinal)
    defeitos, cobertura = defeitos_do_clipe(q, est.sinal * xa, sr, est.atrasos, est.inicios(), est.fins(), cancelar)
    lista = []
    for k, c in enumerate(est.cortes):
        p = provas_lista[k] if k < len(provas_lista) else {}
        salto = (est.atrasos[k] - est.atrasos[k + 1] + (c[1] - c[0])) * est.atempo
        lista.append({"t": float(c[0]), "salto_s": float(salto), "silencio_s": float(c[1] - c[0]),
                      "tipo": "pausa" if c[1] - c[0] >= PAUSA_MIN_S else ("micro" if abs(salto) < 0.25 else "corte"),
                      "ncc_antes": float(p.get("ncc_antes", 0.0)), "ncc_depois": float(p.get("ncc_depois", 0.0)),
                      "ganho_antes": float(p.get("ganho_antes", 0.0)),
                      "ganho_depois": float(p.get("ganho_depois", 0.0))})
    maior = max(range(len(est.atrasos)),                       # a trilha principal (a mais longa) da "o" atraso
                key=lambda k: min(est.fins()[k], est.atrasos[k] + dur_m * r) - max(est.inicios()[k], est.atrasos[k]))
    faixa = med["faixa_s"]
    base.update(pedacos=pedacos, cortes=lista, rejeitados=rejeitados, defeitos=defeitos, cobertura=float(cobertura),
                forma_de_onda=True, atraso=float(est.atrasos[maior]), extra_r=r / r0, atempo=float(est.atempo),
                resto_ms=1000.0 * med["resto_s"])
    if 1000.0 * (faixa[1] - faixa[0]) >= 4.0:
        base["fita_ms"] = (1000.0 * faixa[0], 1000.0 * faixa[1])
    if lista:
        base["status"] = "CORTES"
        base["grupos"] = [{"ini": float(p[0]), "fim": float(p[1]), "atraso": float(p[0] - p[2] * r)} for p in pedacos]
    elif abs(r - 1.0) < 1e-9:
        base.update(status="OK", r=1.0, extra_r=1.0)
    elif abs(r / r0 - 1.0) < 1e-12:
        base.update(status="VELOCIDADE", extra_r=1.0)
    else:
        base["status"] = "DERIVA" if abs(r0 - 1.0) < 1e-9 else "VELOCIDADE"
    if abs(r - 1.0) < 1e-9:                                    # (com cortes tambem: 1 e 1, sem sobra de arredondamento)
        base.update(r=1.0, extra_r=1.0, atempo=1.0)
    base["confianca"] = "ALTA" if cobertura >= 0.5 and boas.sum() >= 5 and not lista else "MEDIA"
    prog(1.0)
    return base


def _resultado_do_caminho(base, trechos, r0, dur_f, dur_m):
    """
    Sem conferencia pela forma de onda (o som do clipe e a master batem no ritmo/espectro, mas nao amostra a amostra:
    outra masterizacao muito diferente, velocidade corrigida mantendo o tom...): o resultado e so o do caminho, com
    confianca MEDIA no maximo, e so vale como um atraso (nenhum corte e proposto sem prova).
    """
    maior = max(trechos, key=lambda s: s["n"])
    if maior["n"] < 5 or maior["ncc"] < 0.5:
        base.update(status="BAIXA_CONFIANCA", confianca="BAIXA", motivo="nao_bate")
        return base
    inc = maior["inc"]
    r = r0 / (1.0 - inc)
    atraso = maior["atraso"] / (1.0 - inc)
    # (sem a onda, a medida tem a resolucao de um quadro de caracteristicas: 20 ms; menos que isso na musica inteira
    # nao e uma diferenca de velocidade)
    alvo = _velocidade_redonda(r, r0, min(dur_f, dur_m * r), 1.0 / TAXA)
    if alvo is not None:
        t_meio = 0.5 * (max(0.0, atraso) + min(dur_f, atraso + dur_m * r))
        atraso = t_meio - (t_meio - atraso) * alvo / r
        r = alvo
        if abs(alvo - r0) > 1e-12:
            r0 = alvo
            base["r"] = alvo
            base["escolhido"] = next((dict(x) for x in base["tabela"] if abs(x["r"] - alvo) < 1e-9),
                                     base["escolhido"])
    base.update(forma_de_onda=False, atraso=float(atraso), extra_r=r / r0, confianca="MEDIA", atempo=1.0 / r,
                pedacos=[[max(0.0, atraso), min(dur_f, atraso + dur_m * r), max(0.0, -atraso) / r]])
    if alvo is not None:
        base["extra_r"] = 1.0
        base["status"] = "OK" if abs(r - 1.0) < 1e-9 else "VELOCIDADE"
    else:
        base["status"] = "DERIVA" if abs(r0 - 1.0) < 1e-9 else "VELOCIDADE"
    return base


# ================================================================= medidas sobre uma sincronia ja escolhida
def _trilhas_dos_pedacos(pedacos, atempo):
    """Dos pedacos [[ini_clipe, fim_clipe, ini_master]]: (atraso de cada um, inicios, fins), em ordem."""
    ped = sorted(pedacos, key=lambda p: p[0])
    return [p[0] - p[2] / float(atempo) for p in ped], [float(p[0]) for p in ped], [float(min(p[1], 1e9)) for p in ped]


def polaridade(ref, mus, pedacos, atempo=1.0, sr=SR, cancelar=None):
    """+1 ou -1: o som do clipe esta invertido em relacao a master colocada por `pedacos`?"""
    ref, mus = _f32(ref), _f32(mus)
    atr, inis, fins = _trilhas_dos_pedacos(pedacos, atempo)
    m, idx = _colocar(mus, atr, inis, fins, len(ref), sr, atempo)
    return _polaridade(ref, m, idx, sr, cancelar)


def medir_fita(ref, mus, pedacos, atempo=1.0, sr=SR, fim_s=None, cancelar=None):
    """
    A curva da fita de uma musica montada em VARIOS pedacos (cortes de edicao). Mesmo resultado de
    EternalDub_musica.medir_fita (curva, ajuste_s, faixa_ms, resto_ms, n, ok, motivo), mais degraus_ms: quanto cada
    pedaco esta fora em relacao ao mais longo (so informa; os pedacos nao sao mexidos aqui).
    Diferencas para a medida de um pedaco so: as janelas que pegam dois pedacos nao contam (medem uma mistura), e a
    curva e resolvida junto com uma constante por pedaco (ajustar_curva), para um pequeno erro no atraso de um
    pedaco nao entortar a curva perto do corte. A curva e UMA para o clipe inteiro: a fita gravou o clipe ja editado.
    """
    ref, mus = _f32(ref), _f32(mus)
    n = len(ref)
    if fim_s:
        n = min(n, int(fim_s * sr))
    vazio = {"curva": None, "ajuste_s": 0.0, "faixa_ms": (0.0, 0.0), "resto_ms": 0.0, "n": 0, "ok": False,
             "motivo": "", "degraus_ms": []}
    W = int(round(ONDA_JANELA_S * sr))
    if n < W + sr or len(mus) < W:
        vazio["motivo"] = "curto"
        return vazio
    ref = ref[:n]
    atr, inis, fins = _trilhas_dos_pedacos(pedacos, atempo)
    m, idx = _colocar(mus, atr, inis, fins, n, sr, atempo)
    onde = np.where(idx >= 0)[0]
    if len(onde) < 2 * sr:
        vazio["motivo"] = "sem_musica"
        return vazio
    lim = (onde[0] / sr, onde[-1] / sr)
    ref = _polaridade(ref, m, idx, sr, cancelar) * ref
    tc, L, Q, tr, jan = medir_residuos(ref, m, idx, sr, musica.FITA_BUSCA_S, cancelar)
    conta = musica.medidas_que_contam(tc, L, Q, musica.FITA_TOL_LARGA, tr)     # as janelas que tem a musica
    if conta.sum() < 8:
        vazio["motivo"] = "sem_musica"
        return vazio
    validas = jan[conta]
    g, z, D, r, rob = ajustar_curva(tc, L, Q, tr, len(atr), lim[0], lim[1], conta=conta)
    if np.mean(rob[conta] > 0.5) < 0.5:                        # a maioria das medidas nao concorda entre si
        vazio["motivo"] = "nao_bate"
        return vazio
    for _ in range(2):                                         # refinamento: recoloca a musica pela curva e mede o resto
        curva = musica.CurvaFita({"t0": g[0], "passo": musica.FITA_GRADE_S, "d": z})
        m2, idx2 = _colocar(mus, [a - d for a, d in zip(atr, D)], inis, fins, n, sr, atempo, curva)
        tc, L, Q, tr, jan = medir_residuos(ref, m2, idx2, sr, musica.FITA_FINO_S, cancelar)
        conta = musica.medidas_que_contam(tc, L, Q, musica.FITA_TOL_FINA, tr, np.isin(jan, validas))
        if conta.sum() < 8:
            break
        g2, z2, D2, r, rob = ajustar_curva(tc, L, Q, tr, len(atr), lim[0], lim[1], conta=conta)
        z = musica.segurar_fora_das_medidas(g, z + np.interp(g, g2, z2), tc, rob > 0.5)
        D = D + D2
    boas = rob > 0.5
    resto = float(np.percentile(np.abs(r[boas]), 90)) if boas.any() else 0.0
    if resto > musica.FITA_RESTO_MAX_S or np.mean(rob[conta] > 0.5) < 0.5:
        vazio.update(motivo="nao_bate", resto_ms=1000.0 * resto)
        return vazio
    zm = musica.curva_no_trecho_medido(g, z, tc, boas)        # ("a fita variou?": so pelo trecho medido)
    ajuste = round(float(np.median(zm)) * 1000.0) / 1000.0    # em ms inteiros: vai para o atraso
    res = {"curva": None, "ajuste_s": 0.0, "faixa_ms": (1000.0 * float(zm.min()), 1000.0 * float(zm.max())),
           "resto_ms": 1000.0 * resto, "n": int(boas.sum()), "ok": True, "motivo": "",
           "degraus_ms": [1000.0 * float(d) for d in D]}
    if float(zm.max() - zm.min()) >= musica.FITA_MINIMO_S:
        res["curva"] = {"t0": round(float(g[0]), 3), "passo": float(musica.FITA_GRADE_S),
                        "d": [round(float(v) - ajuste, 6) for v in z]}
        res["ajuste_s"] = ajuste
    return res


LIMITE_SINCRONIA_S = 0.005        # a conferencia final acusa a musica mais de 5 ms fora do clipe


def conferir_sincronia(ref, mus, sr=SR, cancelar=None):
    """
    A PROVA FINAL: o som do clipe e a musica JA MONTADA, as duas lidas do arquivo gerado (a mesma linha do tempo).
    A cada segundo, 4 s das duas sao comparados (GCC-PHAT, fracao de ms): se a musica esta no lugar, a diferenca e
    zero do comeco ao fim. Devolve dict:
      n: pontos medidos com seguranca;  mediana_ms, min_ms, max_ms: a diferenca nesses pontos;
      fora: [(t, ms)] pontos mais de 5 ms fora (dois vizinhos concordando: uma medida sozinha nao acusa nada);
      janelas: quantas janelas tem som nos dois (o clipe e a musica);  sem_musica: em quantas delas a musica NAO
               pode ser comparada com o som do clipe: ou o clipe nao a tem ali (fala, vinheta, defeito), ou ela
               esta mais de 50 ms fora do lugar (um corte do clipe que nao foi aplicado);  ok.
    """
    ref, mus = _f32(ref), _f32(mus)
    n = len(ref)
    m = np.zeros(n, np.float32)
    k = min(n, len(mus))
    m[:k] = mus[:k]
    idx = np.full(n, -1, np.int32)
    idx[:k] = 0
    vazio = {"n": 0, "mediana_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0, "fora": [], "sem_musica": 0, "janelas": 0,
             "ok": False}
    if n < int((ONDA_JANELA_S + 1) * sr):
        return vazio
    ref = _polaridade(ref, m, idx, sr, cancelar) * ref
    tc, L, Q, _tr, _jan = medir_residuos(ref, m, idx, sr, 0.05, cancelar)
    # Aqui a regra e mais dura que na medida da fita: so janelas de pico claro, e cada uma com uma vizinha (ate
    # 2,5 s) que mede o mesmo em 2 ms. Uma janela fraca ou sem a musica nao acusa nem absolve nada.
    firme = musica.medidas_que_contam(tc, L, Q, (0.002, 0.0), candidatas=Q >= Q_BOM)
    if firme.sum() < 3:
        vazio["sem_musica"] = vazio["janelas"] = int(len(tc))
        return vazio
    t, y = tc[firme], L[firme]
    fora = [(float(a), 1000.0 * float(b)) for a, b in zip(t, y) if abs(b) > LIMITE_SINCRONIA_S]
    return {"n": int(len(t)), "mediana_ms": 1000.0 * float(np.median(y)), "min_ms": 1000.0 * float(y.min()),
            "max_ms": 1000.0 * float(y.max()), "fora": fora, "sem_musica": int((~firme).sum()),
            "janelas": int(len(tc)), "ok": True}


# ----------------------------------------------------------------- 1.7: SHOW / AO VIVO
# Num show (a mesma apresentacao: o video da TV ou do VHS e um audio melhor dela, remasterizado, da mesa de som ou
# do radio), o video costuma ter MUITA coisa que o audio do show nao tem: a abertura da transmissao, entrevistas,
# vinhetas, intervalos. Nesses trechos o caminho por caracteristicas ainda acha "um lugar" no audio do show (uma
# musica com a mesma forma), mas a FORMA DE ONDA nao bate (no caso real, Kid Abelha no Rock in Rio 1985: os 148 s de
# abertura da TV "batiam" com o fim do show pelas caracteristicas e tinham semelhanca de onda 0,02 a 0,09; o show de
# verdade, 0,7). Aqui cada pedaco precisa da prova da propria onda: janelas de PROVA_VIVO_JANELA_S em que a
# correlacao de fase acha o audio do show a menos de PROVA_VIVO_TOL_S do lugar, com pico claro. Pedaco sem prova sai
# inteiro; as pontas sem prova de um pedaco saem (o meio fica: uma fala da TV por cima nao e um corte). Onde o audio
# do show nao fica, entra o som do proprio video (EternalDub_core, preservar_original).
PROVA_VIVO_JANELA_S = 4.0
PROVA_VIVO_PASSO_S = 1.0
PROVA_VIVO_TOL_S = 0.006
PROVA_VIVO_BLOCO = 8              # uma ponta conta como provada quando metade das 8 janelas seguintes e provada
PROVA_VIVO_MIN = 3                # um pedaco com menos janelas provadas que isto sai inteiro...
PROVA_VIVO_FRACAO_MIN = 0.25      # ... ou com menos que esta fracao das janelas (com som) provadas
BORDA_VIVO_QUADRO_S = 0.1         # a ponta de um pedaco aparado e afinada em quadros de 100 ms...
BORDA_VIVO_NIVEL = 0.5            # ... ate onde a semelhanca cai abaixo de metade da tipica do pedaco
BORDA_VIVO_FALHAS = 3             # quadros seguidos abaixo do nivel que encerram a ponta (0,3 s)


def _janela_provada(ref, mu, i0, W, sr):
    a, b = ref[i0:i0 + W], mu[i0:i0 + W]
    if len(a) < W or len(b) < W or float(np.std(a)) < 1e-4 or float(np.std(b)) < 1e-4:
        return None                                       # (silencio: nem prova nem desmente)
    x, p1, p2 = musica._atraso_gcc(a, b, sr, 0.05)
    return bool(abs(x) <= PROVA_VIVO_TOL_S and p1 >= musica.FITA_Q_MIN * max(p2, 1e-12))


def _ncc_quadro(a, b):
    a = a - a.mean()
    b = b - b.mean()
    d = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum()) / d if d > 1e-12 else 0.0


def _afinar_borda(ref, mu, sr, t_firme, t_limite, tipica):
    """
    A ponta de um pedaco aparado: andando de t_firme (dentro da parte provada) para t_limite (fora), o ultimo quadro de
    BORDA_VIVO_QUADRO_S em que a semelhanca ainda passa de BORDA_VIVO_NIVEL x a tipica (BORDA_VIVO_FALHAS quadros
    abaixo seguidos encerram). Devolve o tempo da ponta (s).
    """
    Q = int(round(BORDA_VIVO_QUADRO_S * sr))
    passo = Q if t_limite > t_firme else -Q
    i = int(round(t_firme * sr))
    lim = int(round(t_limite * sr))
    ultimo, abaixo = i, 0
    while (passo > 0 and i + Q <= lim) or (passo < 0 and i - Q >= lim):
        j0 = i if passo > 0 else i - Q
        s = _ncc_quadro(ref[j0:j0 + Q], mu[j0:j0 + Q]) if j0 >= 0 and j0 + Q <= len(ref) else 0.0
        if s >= BORDA_VIVO_NIVEL * tipica:
            ultimo, abaixo = i + passo, 0
        else:
            abaixo += 1
            if abaixo >= BORDA_VIVO_FALHAS:
                break
        i += passo
    return ultimo / float(sr)


def provar_pedacos_ao_vivo(ref, mus, pedacos, atempo=1.0, sr=SR, deriva=None, cancelar=None):
    """
    1.7: so os pedacos (e as partes deles) em que a forma de onda prova que o audio do show esta ali.
    ref: som do video (mono, sr); mus: audio do show (tempo original); pedacos [[ini_video, fim_video, ini_show]].
    Devolve (pedacos, relatorio): relatorio = {"tirados": [[ini, fim, motivo]], "aparados": [[ini, fim, novo_ini,
    novo_fim]], "provadas", "janelas"} (tempos do video).
    """
    W = int(round(PROVA_VIVO_JANELA_S * sr))
    P = int(round(PROVA_VIVO_PASSO_S * sr))
    n = len(ref)
    novos, tirados, aparados = [], [], []
    total_prov = total_jan = 0
    for fi, ff, di in sorted(pedacos, key=lambda v: v[0]):
        _cancelado(cancelar)
        fim = min(ff, n / float(sr), fi + (len(mus) / float(sr) - di) / float(atempo or 1.0))
        if fim - fi < PROVA_VIVO_JANELA_S:
            tirados.append([fi, ff, "curto"])
            continue
        mu, ok = musica.musica_na_linha_do_clipe(mus, [[fi, fim, di]], atempo, n, sr, deriva)
        inis = list(range(int(fi * sr), int(fim * sr) - W + 1, P))
        prov = [_janela_provada(ref, mu, i0, W, sr) for i0 in inis]
        com_som = [k for k, v in enumerate(prov) if v is not None]
        boas = [k for k in com_som if prov[k]]
        total_prov += len(boas)
        total_jan += len(com_som)
        if len(boas) < PROVA_VIVO_MIN or len(boas) < PROVA_VIVO_FRACAO_MIN * max(1, len(com_som)):
            tirados.append([round(fi, 4), round(fim, 4), "sem_prova"])
            continue
        # as pontas: a primeira (e a ultima) janela a partir da qual metade do bloco seguinte e provada
        def firme(k, sentido):
            bloco = [prov[j] for j in (range(k, min(len(prov), k + PROVA_VIVO_BLOCO)) if sentido > 0 else
                                       range(max(0, k - PROVA_VIVO_BLOCO + 1), k + 1)) if prov[j] is not None]
            return prov[k] is True and len(bloco) > 0 and sum(1 for v in bloco if v) >= 0.5 * len(bloco)
        k0 = next(k for k in range(len(prov)) if firme(k, 1))
        k1 = next(k for k in range(len(prov) - 1, -1, -1) if firme(k, -1))
        tipica = float(np.median([_ncc_quadro(ref[inis[k]:inis[k] + W], mu[inis[k]:inis[k] + W]) for k in boas]))
        ini_novo, fim_novo = fi, fim
        # (a janela provada pode ter so o fim dela no show: a ponta e procurada a partir do fim da janela, para tras.
        # A ponta achada ganha um quadro a mais para fora - na duvida o audio do show fica, e ali ele entra/sai em
        # rampa -, sem passar de onde o proprio audio do show comeca ou acaba)
        q = BORDA_VIVO_QUADRO_S
        t_m0 = fi - di / float(atempo or 1.0)                 # onde (no video) fica o comeco do audio do show
        if k0 > 0:
            t_firme = (inis[k0] + W) / float(sr) - 0.5
            ini_novo = max(fi, t_m0, _afinar_borda(ref, mu, sr, t_firme, fi, tipica) - q)
        if k1 < len(prov) - 1:
            t_firme = inis[k1] / float(sr) + 0.5
            fim_novo = min(fim, _afinar_borda(ref, mu, sr, t_firme, fim, tipica) + q)
        if fim_novo - ini_novo < PROVA_VIVO_JANELA_S:
            tirados.append([round(fi, 4), round(fim, 4), "sem_prova"])
            continue
        if ini_novo > fi + 1e-3 or fim_novo < fim - 1e-3:
            aparados.append([round(fi, 4), round(fim, 4), round(ini_novo, 4), round(fim_novo, 4)])
        di_novo = di + (ini_novo - fi) * float(atempo or 1.0)
        ff_novo = ff if fim_novo >= fim - 1e-3 else fim_novo
        novos.append([round(ini_novo, 4), round(ff_novo, 4), round(di_novo, 4)])
    return novos, {"tirados": tirados, "aparados": aparados, "provadas": total_prov, "janelas": total_jan}


def resultado_ao_vivo(res, ref, mus, sr=SR, cancelar=None):
    """
    1.7: o resultado de alinhar() para um SHOW: so os pedacos provados pela forma de onda (provar_pedacos_ao_vivo).
    Os cortes que ficam sao so os entre pedacos que continuam se emendando; um pedaco que saiu vira um trecho "so no
    video" (onde entra o som do proprio video). O atraso principal passa a ser o do maior pedaco que ficou. Sem
    nenhum pedaco provado: BAIXA_CONFIANCA (motivo "sem_prova"). res["vivo"] = o relatorio da prova.
    """
    if res.get("status") == "BAIXA_CONFIANCA" or not res.get("pedacos"):
        return res
    at = float(res.get("atempo") or 1.0)
    ref = np.asarray(ref, dtype=np.float32) * float(res.get("polaridade", 1.0) or 1.0)   # (som do video invertido)
    pedacos, rel = provar_pedacos_ao_vivo(ref, mus, res["pedacos"], at, sr, cancelar=cancelar)
    res["vivo"] = rel
    if not pedacos:
        res.update(status="BAIXA_CONFIANCA", confianca="BAIXA", motivo="sem_prova", pedacos=[])
        return res
    r = 1.0 / at
    cortes = []
    for A, B in zip(pedacos, pedacos[1:]):
        if B[0] - A[1] > 0.01:                                # entre os dois o video tem outra coisa: nao e corte
            continue
        c = next((x for x in res.get("cortes", []) if abs(x["t"] - A[1]) < 0.05), None)
        if c is not None:
            cortes.append(c)
    maior = max(pedacos, key=lambda p: min(p[1], p[0] + (len(mus) / float(sr) - p[2]) * r) - p[0])
    res.update(pedacos=pedacos, cortes=cortes, atraso=float(maior[0] - maior[2] * r))
    if len(pedacos) > 1:
        res["status"] = "CORTES"
        res["grupos"] = [{"ini": float(p[0]), "fim": float(p[1]), "atraso": float(p[0] - p[2] * r)} for p in pedacos]
    elif res.get("status") == "CORTES":
        res["grupos"] = []
        res["status"] = "OK" if abs(r - 1.0) < 1e-9 else "VELOCIDADE"
    return res
