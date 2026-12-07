# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_camadas.py - CAMADAS (1.6.3): falas e sons do clipe que a master nao tem.

Uma cena de filme ou um clipe de TV pode ter, por cima da musica, algo que a gravacao em alta qualidade nao tem: a
atriz fala antes de comecar a cantar, um apresentador anuncia a musica, um efeito sonoro. Com a master no lugar do
som do clipe, isso some. Aqui, como num programa de imagem com CAMADAS: a master fica EMBAIXO e o som do clipe entra
POR CIMA so nos trechos que a pessoa escolher. No resto, a master continua copia exata.

Tudo e matematica deterministica (espectro, percentis, mascara), sem IA e sem nada inventado: o que entra por cima
e o PROPRIO som do clipe, so sem a musica e o chiado dele.

  1. ACHAR (audio leve de analise, 8 kHz). O som do clipe e comparado, em bandas de 1/3 de oitava, com a master
     colocada como vai para o arquivo (pedacos, velocidade, curva da fita e fades do clipe). Em cada banda, o clipe
     e "a master vezes um ganho" (o EQ e o volume da fita) mais o chiado de fundo dele. Onde o clipe tem
     bem MAIS energia do que isso explica, na faixa da voz (250 a 3800 Hz), ha algo que a master nao tem. Trechos
     com essa sobra forte por pelo menos 0,3 s viram candidatos (pausas de ate 1,2 s entre frases juntam; 0,35 s de
     folga dos dois lados, para nao cortar comeco nem fim de palavra).
  2. O VOLUME DA MUSICA NO CLIPE. Quando alguem fala, o mixador do filme costuma ABAIXAR a musica. A curva de quanto
     ela foi abaixada e medida (percentil baixo da relacao clipe/master, que ignora a fala) e o trecho cresce ate
     a musica voltar ao volume normal. Com "abaixar" (o padrao), a master faz o mesmo nesse trecho: a cena soa como
     no filme, com a master no lugar da musica ruim.
  3. SEPARAR (taxa da master, no arquivo final e na previa). A mesma comparacao, em quadros de ~46 ms: em cada
     frequencia, o que a master (com a curva e o EQ medidos) mais o chiado do clipe explicam e tirado (mascara de
     Wiener com folga: 2x a musica, 2,5x o chiado). Sobra a fala, com a fase e o estereo do proprio clipe.
  4. MISTURAR. master x curva + fala x ganho. O ganho da fala e o inverso do ganho da musica no clipe: a fala fica
     com o mesmo equilibrio que tinha sobre a musica no filme. Se a soma passar do maximo (master masterizada no
     limite), so a fala desce (um ganho fixo no trecho, sem compressor). Entradas e saidas do trecho: 100 ms.

Nada aqui depende da interface grafica nem do FFmpeg (so de numpy); ler o audio fica no EternalDub_core/master.
"""
import numpy as np

VERSAO_CAMADAS = "1.7.0"

# ---- 1. achar (audio leve)
DET_JANELA_S = 0.064             # quadro de analise (512 amostras a 8 kHz)
DET_PASSO = 4                    # quadros por janela (passo = janela / 4)
DET_BANDA_LO, DET_BANDA_HI = 100.0, 3900.0
DET_FALA_LO, DET_FALA_HI = 250.0, 3800.0
DET_GANHO_JANELA_S = 4.0         # o ganho clipe/master de cada banda: percentil 25 em +-4 s
DET_GANHO_GRADE_S = 0.5
DET_FOLGA_DB = 4.0               # a sobra so conta acima de 4 dB do que a master e o chiado explicam
SUAVE_S = 0.2
LIMIAR_FORTE = 0.5               # fracao da energia da voz que a master nao explica: prova de que ha algo ali
LIMIAR_FRACO = 0.2               # o trecho se estende enquanto ha pelo menos isto (comeco e fim de palavra)
JUNTAR_S = 1.2                   # pausa entre frases que ainda e o mesmo trecho
FALA_MIN_S = 0.3                 # menos que isto de prova forte nao e candidato
MARGEM_S = 0.35                  # folga dos dois lados (nao corta palavra)
CLARO_FORCA, CLARO_S = 0.5, 1.0  # candidato "claro": ja vem marcado na pergunta

# ---- 2. o volume da musica no clipe (abaixar)
ABAIXAR_JANELA_S = 0.4           # percentil 20 da relacao clipe/master em +-0,4 s
ABAIXAR_SUAVE_S = 1.0
ABAIXAR_SEGUE_DB = -1.5          # o trecho cresce enquanto a musica do clipe esta pelo menos 1,5 dB abaixo
ABAIXAR_MIN_DB = -30.0
ABAIXAR_CONTA_DB = -3.0          # menos que isto (em modulo) nao e "a musica foi abaixada"
ABAIXAR_ALCANCE_S = 30.0         # o trecho cresce no maximo isto para cada lado
CURVA_PASSO_S = 0.05

# ---- 3/4. separar e misturar (taxa da master)
SEP_JANELA_S = 0.046             # 2048 amostras a 44,1 kHz
SEP_BANDAS_OIT = 6
SEP_BANDA_LO = 50.0
ALFA_MUSICA = 2.0
ALFA_RUIDO = 2.5
CONTEXTO_S = 12.0                # musica lida antes e depois do trecho (o EQ do clipe e medido ali)
PEDACO_MAX_S = 60.0              # trechos mais longos sao separados em pedacos (memoria), cruzados em 1 s
CRUZA_S = 1.0
FADE_S = 0.1
PICO_MAX = 0.97                  # -0,26 dBFS
FALA_DESCE_MAX_DB = 6.0
# 1.6.4: onde a master nao toca (antes de ela entrar, ou num silencio inserido), o som do clipe vai INTEIRO, sem
# separar nada (nao ha musica dele a tirar): so o ganho da cena. Silencio da master: pelo menos SILENCIO_MIN_S; a
# passagem para a fala separada e um cruzamento de INTEIRO_CRUZA_S que termina exatamente onde a master entra.
SILENCIO_MIN_S = 0.25
INTEIRO_CRUZA_S = 0.02
INTEIRO_MIN_S = 1.0              # o comeco do clipe antes da musica so vira candidato com pelo menos isto          # para caber, a fala desce ate isto; o que faltar, a regiao inteira desce junto
GANHO_FALA_MAX_DB = 12.0

_E = 1e-14


class Cancelado(Exception):
    pass


def _cancelou(cancelar):
    if cancelar is not None and cancelar.is_set():
        raise Cancelado()


# ================================================================= espectro
def tamanho_janela(sr, alvo_s):
    """Potencia de 2 mais perto de alvo_s * sr (512 a 8 kHz, 2048 a 44,1 kHz)."""
    return int(2 ** max(6, int(round(np.log2(max(64.0, alvo_s * sr))))))


def _janela(N):
    return np.hanning(N + 1)[:-1]


def quadros(n, N, H):
    """Numero de quadros de um sinal de n amostras (com N de folga dos dois lados)."""
    return 1 + (n + 2 * N - N) // H


def centro_dos_quadros(nq, N, H, sr):
    """Tempo (s) do centro de cada quadro (o sinal ganha N amostras de folga na frente)."""
    return (np.arange(nq) * H - N / 2.0) / float(sr)


def stft(x, N, H):
    """Espectro (quadros, N/2+1) complex64, janela de Hann, N amostras de silencio dos dois lados."""
    x = np.asarray(x, dtype=np.float64)
    pad = np.concatenate([np.zeros(N), x, np.zeros(N)])
    nq = quadros(len(x), N, H)
    w = _janela(N)
    out = np.empty((nq, N // 2 + 1), np.complex64)
    passo = 512
    for a in range(0, nq, passo):
        b = min(nq, a + passo)
        idx = np.arange(N)[None, :] + H * np.arange(a, b)[:, None]
        out[a:b] = np.fft.rfft(pad[idx] * w, axis=1)
    return out


def istft(X, N, H, n):
    """Inversa de stft() (soma com sobreposicao, normalizada pela janela ao quadrado): n amostras."""
    w = _janela(N)
    nq = X.shape[0]
    L = N + H * (nq - 1)
    y = np.zeros(L)
    soma_w = np.zeros(L)
    passo = 512
    for a in range(0, nq, passo):
        b = min(nq, a + passo)
        q = np.fft.irfft(X[a:b], N, axis=1) * w
        for k in range(a, b):
            y[k * H:k * H + N] += q[k - a]
    w2 = w * w
    for k in range(nq):
        soma_w[k * H:k * H + N] += w2
    y /= np.maximum(soma_w, 1e-8)
    return y[N:N + n]


def _media_movel(x, k, eixo=0):
    """Media movel centrada de k pontos (nas bordas, a media do que existe)."""
    k = int(k)
    if k <= 1:
        return x
    n = x.shape[eixo]
    c = np.cumsum(x, axis=eixo, dtype=np.float64)
    zero = np.zeros_like(np.take(c, [0], axis=eixo))
    c = np.concatenate([zero, c], axis=eixo)
    i = np.arange(n)
    a = np.clip(i - k // 2, 0, n)
    b = np.clip(i - k // 2 + k, 0, n)
    forma = [1] * x.ndim
    forma[eixo] = -1
    return (np.take(c, b, axis=eixo) - np.take(c, a, axis=eixo)) / (b - a).reshape(forma)


def _maximo_movel(x, k, eixo=0):
    """Maximo em k pontos centrados (o som do clipe pode vir um pouco borrado no tempo: eco, fita)."""
    if k <= 1:
        return x
    out = x.copy()
    for d in range(1, k // 2 + 1):
        a = [slice(None)] * x.ndim
        b = [slice(None)] * x.ndim
        a[eixo], b[eixo] = slice(d, None), slice(None, -d)
        out[tuple(a)] = np.maximum(out[tuple(a)], x[tuple(b)])
        out[tuple(b)] = np.maximum(out[tuple(b)], x[tuple(a)])
    return out


def bandas(sr, N, lo, hi, por_oitava):
    """(banda de cada bin (-1 = fora), bordas). Bandas de 1/por_oitava de oitava de lo ate hi."""
    hi = min(hi, 0.5 * sr)
    nb = max(1, int(np.floor(np.log2(hi / lo) * por_oitava)))
    bordas = lo * 2.0 ** (np.arange(nb + 1) / float(por_oitava))
    fr = np.fft.rfftfreq(N, 1.0 / sr)
    idx = np.searchsorted(bordas, fr, side="right") - 1
    idx[(fr < lo) | (idx >= nb)] = -1
    return idx, bordas


def _somar_bandas(P, idx, nb):
    out = np.zeros((P.shape[0], nb))
    for b in range(nb):
        k = idx == b
        if k.any():
            out[:, b] = P[:, k].sum(1)
    return out


# ================================================================= 1 e 2: achar (audio leve)
def _percentil_ponderado(v, w, p):
    o = np.argsort(v)
    cw = np.cumsum(w[o])
    if cw[-1] <= 0:
        return np.nan
    return v[o][min(len(v) - 1, int(np.searchsorted(cw, p * cw[-1])))]


def _ganho_movel(lr, valido, fps, janela_s, grade_s, p):
    """Percentil p de lr (quadros, bandas) so nos quadros validos, em +-janela_s, numa grade de grade_s."""
    nq, nb = lr.shape
    W = max(1, int(round(janela_s * fps)))
    passo = max(1, int(round(grade_s * fps)))
    centros = np.arange(0, nq, passo)
    glob = np.array([np.percentile(lr[valido[:, b], b], p) if valido[:, b].sum() > 10 else np.nan
                     for b in range(nb)])
    G = np.empty((len(centros), nb))
    for j, c in enumerate(centros):
        a, z = max(0, c - W), min(nq, c + W + 1)
        for b in range(nb):
            v = valido[a:z, b]
            G[j, b] = np.percentile(lr[a:z, b][v], p) if v.mean() > 0.2 else glob[b]
    out = np.empty((nq, nb))
    for b in range(nb):
        out[:, b] = np.interp(np.arange(nq), centros, G[:, b])
    return out


def _abaixamento_rapido(rel, w, fps, janela_s, p=0.2):
    """
    O quanto a musica do clipe esta mais alta ou mais baixa que o normal em cada quadro (log10 de potencia):
    percentil p (ponderado pela energia da master) de rel (quadros, bandas) em +-janela_s. A fala so SOMA energia:
    o percentil baixo acompanha a musica (e o fader do mixador), nao a fala.
    """
    nq = rel.shape[0]
    W = max(1, int(round(janela_s * fps)))
    passo = max(1, int(round(0.05 * fps)))
    centros = np.arange(0, nq, passo)
    vals = np.full(len(centros), np.nan)
    for j, c in enumerate(centros):
        a, z = max(0, c - W), min(nq, c + W + 1)
        ww = w[a:z].ravel()
        if ww.sum() > 0:
            vals[j] = _percentil_ponderado(rel[a:z].ravel(), ww, p)
    ok = ~np.isnan(vals)
    if not ok.any():
        return np.zeros(nq)
    return np.interp(np.arange(nq), centros[ok], vals[ok])


def _sobra(PA, PB, fps, eh_fala, eh_usada):
    """
    Fracao da energia do clipe na faixa da voz que a master e o chiado nao explicam, quadro a quadro (0 a 1).
    O modelo do clipe em cada banda: master x (EQ da banda + o volume da musica no clipe naquele instante). O volume
    (o fader do mixador, que pode abaixar a musica 12 dB em um segundo) e acompanhado de perto (+-0,4 s); o EQ, que
    muda devagar, em +-4 s. Assim uma musica abaixada nao vira "sobra" nas beiradas do trecho abaixado.
    """
    lr = np.log10(PA + _E) - np.log10(PB + _E)
    valido = PB > np.percentile(PB, 50, axis=0)[None, :] * 1e-2
    nb = lr.shape[1]
    Gref = np.array([np.median(lr[valido[:, b], b]) if valido[:, b].sum() > 10 else 0.0 for b in range(nb)])
    w = (PB * valido)[:, eh_usada]
    d = _abaixamento_rapido((lr - Gref[None, :])[:, eh_usada], w, fps, ABAIXAR_JANELA_S)
    d = _media_movel(d, max(1, int(round(0.3 * fps))) | 1)
    G = _ganho_movel(lr - d[:, None], valido, fps, DET_GANHO_JANELA_S, DET_GANHO_GRADE_S, 25) + d[:, None]
    G = np.where(np.isnan(G), -np.inf, G)                     # banda sem musica nenhuma: nada a explicar por ela
    chiado = np.percentile(PA, 5, axis=0)[None, :]
    k = 10.0 ** (DET_FOLGA_DB / 10.0)
    X = np.maximum(0.0, PA - k * 10.0 ** G * PB - k * chiado)
    return X[:, eh_fala].sum(1) / (PA[:, eh_fala].sum(1) + _E)


def _trechos_da_sobra(s, fps, n_s):
    """Candidatos [(ini, fim, forca, prova_s)] em s (a sobra ja suavizada)."""
    forte = s >= LIMIAR_FORTE
    if not forte.any():
        return []
    idx = np.nonzero(forte)[0]
    grupos = [[idx[0], idx[0]]]
    juntar = int(round(JUNTAR_S * fps))
    for i in idx[1:]:
        if i - grupos[-1][1] <= juntar:
            grupos[-1][1] = i
        else:
            grupos.append([i, i])
    out = []
    for a, b in grupos:
        prova = forte[a:b + 1].sum() / fps
        if prova < FALA_MIN_S:
            continue
        while a > 0 and s[a - 1] >= LIMIAR_FRACO:             # comeco e fim de palavra (prova fraca)
            a -= 1
        while b + 1 < len(s) and s[b + 1] >= LIMIAR_FRACO:
            b += 1
        ini = max(0.0, a / fps - MARGEM_S)
        fim = min(n_s, (b + 1) / fps + MARGEM_S)
        forca = float(np.mean(s[a:b + 1][s[a:b + 1] >= LIMIAR_FRACO])) if (s[a:b + 1] >= LIMIAR_FRACO).any() else 0.0
        out.append([ini, fim, forca, float(prova)])
    juntos = []                                               # com a folga, dois trechos podem se encostar
    for t in out:
        if juntos and t[0] <= juntos[-1][1]:
            u = juntos[-1]
            p = u[3] + t[3]
            juntos[-1] = [u[0], max(u[1], t[1]), (u[2] * u[3] + t[2] * t[3]) / max(p, 1e-9), p]
        else:
            juntos.append(t)
    return juntos


def _curva_abaixar(lr, PB, valido, Gref, fps, fala_q, eh_usada):
    """
    Quanto (dB, <= 0) a musica esta abaixada no clipe em cada quadro, em relacao ao volume normal dela no clipe
    (_abaixamento_rapido, suavizado em 1 s; o normal e a mediana fora dos candidatos, onde a master toca).
    """
    w = (PB * valido)[:, eh_usada]
    d = _abaixamento_rapido((lr - Gref[None, :])[:, eh_usada], w, fps, ABAIXAR_JANELA_S)
    d = _media_movel(d, max(1, int(round(ABAIXAR_SUAVE_S * fps))) | 1)
    toca = valido[:, eh_usada].any(1) & ~fala_q
    ref = np.median(d[toca]) if toca.sum() > 2 * fps else (np.percentile(d, 75) if len(d) else 0.0)
    return np.clip(np.minimum(0.0, (d - ref) * 10.0), ABAIXAR_MIN_DB, 0.0)      # (log10 de potencia -> dB)


def procurar(filme, musica, sr, cancelar=None, prog=None):
    """
    Falas e sons do clipe que a master nao tem. filme, musica: mono float (o som do clipe, sem inversao de polaridade,
    e a master ja colocada como vai para o arquivo, na mesma linha do tempo do clipe), na taxa `sr` (o audio leve).
    Devolve {"trechos": [...], "ganho_db": ganho da fala, "n": quadros analisados}. Cada trecho (s do clipe):
      ini, fim:      onde ha a sobra (com a folga de MARGEM_S);
      ini_r, fim_r:  a REGIAO da camada: o trecho mais onde a musica do clipe esta abaixada em volta dele;
      forca:         fracao media da voz que a master nao explica (0 a 1); prova_s: segundos de prova forte;
      claro:         forca e duracao bastam para ja vir marcado;
      abaixa_db:     o quanto a musica do clipe esta abaixada no fundo do trecho (0 = nao esta);
      curva:         {"t0", "passo", "db": [...]} a curva de abaixar na regiao (None se a musica nao foi abaixada).
    """
    prog = prog or (lambda v: None)
    filme = np.asarray(filme, dtype=np.float64).ravel()
    musica = np.asarray(musica, dtype=np.float64).ravel()
    n = min(len(filme), len(musica))
    vazio = {"trechos": [], "ganho_db": 0.0, "n": 0}
    if n < sr:
        return vazio
    filme, musica = filme[:n], musica[:n]
    N = tamanho_janela(sr, DET_JANELA_S)
    H = N // DET_PASSO
    fps = sr / float(H)
    idx, bordas = bandas(sr, N, DET_BANDA_LO, min(DET_BANDA_HI, 0.4875 * sr), 3)
    nb = len(bordas) - 1
    PA = _somar_bandas(np.abs(stft(filme, N, H)) ** 2, idx, nb)
    _cancelou(cancelar)
    PB = _somar_bandas(np.abs(stft(musica, N, H)) ** 2, idx, nb)
    PA, PB = _media_movel(PA, 3), _media_movel(PB, 3)
    prog(30)
    _cancelou(cancelar)
    fc = np.sqrt(bordas[:-1] * bordas[1:])
    eh_fala = (fc >= DET_FALA_LO) & (fc <= DET_FALA_HI)
    if not eh_fala.any():
        return vazio
    usada = (fc >= 150) & (fc <= 4000)
    usada = usada if usada.any() else eh_fala
    s = _media_movel(_sobra(PA, PB, fps, eh_fala, usada), max(1, int(round(SUAVE_S * fps))))
    prog(60)
    _cancelou(cancelar)
    nq = len(s)
    t_q = centro_dos_quadros(nq, N, H, sr)
    brutos = _trechos_da_sobra(s, fps, n / float(sr))
    # o ganho de referencia de cada banda (volume normal da musica no clipe) e a curva de abaixar
    lr = np.log10(PA + _E) - np.log10(PB + _E)
    valido = PB > np.percentile(PB, 50, axis=0)[None, :] * 1e-2
    fala_q = np.zeros(nq, bool)
    for ini, fim, _f, _p in brutos:
        fala_q |= (t_q >= ini) & (t_q < fim)
    Gref = np.array([np.median(lr[valido[:, b] & ~fala_q, b]) if (valido[:, b] & ~fala_q).sum() > 10 else np.nan
                     for b in range(nb)])
    ok = ~np.isnan(Gref)
    ganho_db = 0.0
    if ok.any():
        Gref = np.interp(np.arange(nb), np.nonzero(ok)[0], Gref[ok])
        g = np.mean(10.0 ** Gref[eh_fala & (fc >= 300) & (fc <= 3000)]) if (eh_fala & (fc >= 300) & (fc <= 3000)).any() \
            else np.mean(10.0 ** Gref[eh_fala])
        ganho_db = float(np.clip(-10.0 * np.log10(max(g, _E)), -GANHO_FALA_MAX_DB, GANHO_FALA_MAX_DB))
        d = _curva_abaixar(lr, PB, valido, Gref, fps, fala_q, usada)
    else:
        Gref = np.zeros(nb)
        d = np.zeros(nq)
    prog(85)
    trechos = []
    alcance = int(round(ABAIXAR_ALCANCE_S * fps))
    for ini, fim, forca, prova in brutos:
        a = max(0, int(np.searchsorted(t_q, ini)))
        b = min(nq - 1, int(np.searchsorted(t_q, fim)))
        fundo = float(np.min(d[a:b + 1])) if b >= a else 0.0
        ra, rb = a, b
        if fundo <= ABAIXAR_CONTA_DB:
            while ra > 0 and a - ra < alcance and d[ra - 1] <= ABAIXAR_SEGUE_DB:
                ra -= 1
            while rb + 1 < nq and rb - b < alcance and d[rb + 1] <= ABAIXAR_SEGUE_DB:
                rb += 1
        ini_r = max(0.0, min(ini, t_q[ra] - FADE_S))
        fim_r = min(n / float(sr), max(fim, t_q[rb] + FADE_S))
        curva = None
        if fundo <= ABAIXAR_CONTA_DB:
            tt = np.arange(ini_r, fim_r + 1e-9, CURVA_PASSO_S)
            curva = {"t0": round(float(ini_r), 4), "passo": CURVA_PASSO_S,
                     "db": [round(float(v), 2) for v in np.interp(tt, t_q, d)]}
        trechos.append({"ini": round(float(ini), 3), "fim": round(float(fim), 3), "ini_r": round(float(ini_r), 3),
                        "fim_r": round(float(fim_r), 3), "forca": round(float(forca), 3),
                        "prova_s": round(float(prova), 2), "claro": bool(forca >= CLARO_FORCA and prova >= CLARO_S),
                        "abaixa_db": round(fundo, 1) if fundo <= ABAIXAR_CONTA_DB else 0.0, "curva": curva})
    # regioes que se encostam viram uma so (a curva e uma so)
    juntos = []
    for t in trechos:
        if juntos and t["ini_r"] <= juntos[-1]["fim_r"]:
            u = juntos[-1]
            p = u["prova_s"] + t["prova_s"]
            novo = dict(u)
            novo.update(fim=max(u["fim"], t["fim"]), fim_r=max(u["fim_r"], t["fim_r"]), prova_s=round(p, 2),
                        forca=round((u["forca"] * u["prova_s"] + t["forca"] * t["prova_s"]) / max(p, 1e-9), 3),
                        abaixa_db=min(u["abaixa_db"], t["abaixa_db"]))
            novo["claro"] = bool(novo["forca"] >= CLARO_FORCA and novo["prova_s"] >= CLARO_S)
            if u["curva"] or t["curva"]:
                tt = np.arange(novo["ini_r"], novo["fim_r"] + 1e-9, CURVA_PASSO_S)
                novo["curva"] = {"t0": round(float(novo["ini_r"]), 4), "passo": CURVA_PASSO_S,
                                 "db": [round(float(v), 2) for v in np.interp(tt, t_q, d)]}
            juntos[-1] = novo
        else:
            juntos.append(t)
    # 1.6.4: antes de a master entrar, o clipe vai inteiro ate ela entrar. Um trecho que comeca ali vai do comeco do
    # arquivo ate a entrada; sem trecho ali, o comeco vira um candidato proprio (se o clipe tiver som nele)
    toca = np.nonzero(np.abs(musica) > 1e-9)[0]
    entrada = float(toca[0]) / sr if len(toca) else n / float(sr)
    if entrada >= INTEIRO_MIN_S:
        cobre = [t for t in juntos if t["ini"] < entrada]
        for t in cobre:
            fim = max(t["fim"], entrada + FADE_S)             # (a descida da camada fica depois da entrada)
            t.update(ini=0.0, ini_r=0.0, fim=round(float(min(fim, n / float(sr))), 3),
                     fim_r=round(float(min(max(t["fim_r"], fim), n / float(sr))), 3), inteiro_s=round(float(entrada), 3))
            if t.get("curva"):
                tt = np.arange(0.0, t["fim_r"] + 1e-9, CURVA_PASSO_S)
                t["curva"] = {"t0": 0.0, "passo": CURVA_PASSO_S, "db": [round(float(v), 2) for v in np.interp(tt, t_q, d)]}
        if not cobre:
            # so se houver som de verdade ali (a "sobra" ja desconta o chiado do clipe: so chiado nao e oferecido)
            com_som = (s[t_q < entrada] >= LIMIAR_FRACO).sum() / fps
            if com_som >= FALA_MIN_S:
                fim = round(float(min(entrada + FADE_S, n / float(sr))), 3)
                juntos.insert(0, {"ini": 0.0, "fim": fim, "ini_r": 0.0, "fim_r": fim,
                                  "forca": 1.0, "prova_s": round(float(entrada), 2), "claro": True, "abaixa_db": 0.0,
                                  "curva": None, "inteiro_s": round(float(entrada), 3), "antes": True})
    prog(100)
    return {"trechos": juntos, "ganho_db": round(ganho_db, 2), "n": int(nq)}


def curva_em(curva, t):
    """A curva de abaixar (dB) nos tempos t (s); 0 fora dela ou sem curva."""
    t = np.asarray(t, dtype=np.float64)
    if not curva or not curva.get("db"):
        return np.zeros(t.shape)
    db = np.asarray(curva["db"], dtype=np.float64)
    tt = float(curva["t0"]) + float(curva["passo"]) * np.arange(len(db))
    return np.interp(t, tt, db, left=0.0, right=0.0)


# ================================================================= 3 e 4: separar e misturar
def separar(filme, musica, sr, t0, curva=None, fala=(), cancelar=None):
    """
    A fala do clipe sem a musica e sem o chiado (veja o topo). filme, musica: (n, C) float (-1 a 1) na taxa `sr`,
    da mesma janela da linha do tempo do clipe, que comeca em t0 s; musica = a master como vai para o arquivo.
    curva: a curva de abaixar (o volume da musica no clipe, para o modelo); fala: [(ini, fim)] s, trechos com fala
    (nao entram na medida do EQ do clipe). Devolve (fala (n, C), relatorio).
    """
    filme = np.asarray(filme, dtype=np.float64)
    musica = np.asarray(musica, dtype=np.float64)
    if filme.ndim == 1:
        filme = filme[:, None]
    if musica.ndim == 1:
        musica = musica[:, None]
    n = min(len(filme), len(musica))
    filme, musica = filme[:n], musica[:n]
    C = filme.shape[1]
    N = tamanho_janela(sr, SEP_JANELA_S)
    H = N // 4
    F = [stft(filme[:, c], N, H) for c in range(C)]
    _cancelou(cancelar)
    PM = np.abs(stft(musica.mean(1), N, H)).astype(np.float64) ** 2
    PF = sum(np.abs(X).astype(np.float64) ** 2 for X in F) / C
    _cancelou(cancelar)
    nq, nk = PF.shape
    t_q = t0 + centro_dos_quadros(nq, N, H, sr)
    d = curva_em(curva, t_q) / 10.0                             # dB -> log10 de potencia
    fala_q = np.zeros(nq, bool)
    for a, b in fala:
        fala_q |= (t_q >= a) & (t_q < b)
    idx, bordas = bandas(sr, N, SEP_BANDA_LO, 0.5 * sr, SEP_BANDAS_OIT)
    nb = len(bordas) - 1
    BF, BM = _somar_bandas(PF, idx, nb), _somar_bandas(PM, idx, nb)
    lr = np.log10(BF + _E) - np.log10(BM + _E) - d[:, None]   # o EQ do clipe, descontado o quanto ele abaixou
    forte = BM > np.percentile(BM, 60, axis=0)[None, :] * 0.03
    usar = forte & ~fala_q[:, None]
    Gref = np.array([np.median(lr[usar[:, b], b]) if usar[:, b].sum() > 20 else np.nan for b in range(nb)])
    ok = ~np.isnan(Gref)
    if ok.any():
        Gref = np.interp(np.arange(nb), np.nonzero(ok)[0], Gref[ok])
        Gk = np.where(idx >= 0, Gref[np.clip(idx, 0, nb - 1)], Gref[0])
        Pm = 10.0 ** (Gk[None, :] + d[:, None]) * _maximo_movel(PM, 5)
        Pm = _media_movel(Pm, 3, 1)
    else:                                                     # a master nao toca aqui: so o chiado sai
        Pm = np.zeros_like(PF)
    PFs = _media_movel(_media_movel(PF, 3, 0), 3, 1)
    chiado = np.repeat(np.percentile(PFs, 5, axis=0)[None, :], nq, axis=0)
    # 1.6.5: onde a master nao toca (antes de ela entrar), o fundo do clipe ali e medido ali mesmo ("so a voz" tira o
    # fundo constante daquele trecho, que pode ser bem diferente do chiado do resto do clipe)
    sem_master = PM.sum(1) <= 1e-12 * max(float(PM.sum(1).max()), 1e-30)
    if sem_master.sum() >= 40:
        chiado[sem_master] = np.percentile(PFs[sem_master], 10, axis=0)[None, :]
    mascara = np.clip(1.0 - (ALFA_MUSICA * Pm + ALFA_RUIDO * chiado) / (PFs + _E), 0.0, 1.0)
    mascara = _media_movel(mascara, 3, 0).astype(np.float32)
    del PF, PFs, Pm, PM
    _cancelou(cancelar)
    S = np.stack([istft(F[c] * mascara, N, H, n) for c in range(C)], 1)
    return S, {"bandas_medidas": int(ok.sum()), "quadros": int(nq)}


def janela_de_trabalho(trecho, total_s):
    """[c0, c1] s: a regiao da camada mais o contexto dos dois lados (onde o EQ do clipe e medido)."""
    return max(0.0, trecho["ini_r"] - CONTEXTO_S), min(total_s, trecho["fim_r"] + CONTEXTO_S)


def pesos_da_regiao(n0, n1, sr, r0, r1, inicio_livre=False, fim_livre=False):
    """
    Peso da camada (0 a 1) nas amostras [n0, n1): 1 dentro de [r0, r1) (amostras), subida e descida de FADE_S
    (seno/cosseno) dentro das bordas. inicio_livre/fim_livre: a regiao comeca no comeco (acaba no fim) do arquivo,
    sem subida (descida).
    """
    n = np.arange(n0, n1)
    w = ((n >= r0) & (n < r1)).astype(np.float64)
    F = max(1, int(round(FADE_S * sr)))
    if not inicio_livre:
        m = (n >= r0) & (n < r0 + F)
        w[m] = np.sin(0.5 * np.pi * (n[m] - r0 + 0.5) / F)
    if not fim_livre:
        m = (n >= r1 - F) & (n < r1)
        w[m] = np.minimum(w[m], np.cos(0.5 * np.pi * (n[m] - (r1 - F) + 0.5) / F))
    return w


def pesos_inteiro(musica, sr, minimo_s=SILENCIO_MIN_S, cruza_s=INTEIRO_CRUZA_S):
    """
    1.6.4: peso (0 a 1, por amostra) do som do clipe INTEIRO: 1 onde a master esta em silencio digital por pelo menos
    minimo_s (antes de ela entrar, silencio inserido), descendo em cruza_s ANTES de a master voltar (e subindo depois
    de ela sair), para nada do som do clipe inteiro tocar junto com a master.
    """
    m = np.asarray(musica)
    mudo = np.all(np.abs(m.reshape(len(m), -1)) < 1e-9, axis=1)
    n = len(mudo)
    w = np.zeros(n)
    if not mudo.any():
        return w
    X = max(1, int(round(cruza_s * sr)))
    minimo = int(round(minimo_s * sr))
    borda = np.diff(np.concatenate([[0], mudo.astype(np.int8), [0]]))
    for a, b in zip(np.nonzero(borda == 1)[0], np.nonzero(borda == -1)[0]):
        if b - a < minimo:
            continue
        w[a:b] = 1.0
        if b < n:                                              # a master entra em b: desce antes
            k = min(X, b - a)
            w[b - k:b] = np.minimum(w[b - k:b], np.cos(0.5 * np.pi * (np.arange(k) + 0.5) / k))
        if a > 0:                                              # a master acabou em a: sobe depois
            k = min(X, b - a)
            w[a:a + k] = np.minimum(w[a:a + k], np.sin(0.5 * np.pi * (np.arange(k) + 0.5) / k))
    return w


def misturar(musica, fala, sr, t0, trecho, abaixar=True, ganho_db=0.0, polaridade=1.0, inicio_livre=False,
             fim_livre=False, filme=None):
    """
    A regiao da camada pronta: (r0, r1, ganho_master (r1-r0,), soma (r1-r0, C), relatorio), r0/r1 em amostras da
    linha do tempo do clipe. Na regiao a saida e musica * ganho_master + soma. musica e fala: (n, C) da janela que
    comeca em t0 s. Se a soma passar de PICO_MAX onde a master sozinha nao passa, so a fala desce (ganho fixo).
    """
    musica = np.asarray(musica, dtype=np.float64)
    fala = np.asarray(fala, dtype=np.float64)
    if musica.ndim == 1:
        musica = musica[:, None]
    if fala.ndim == 1:
        fala = fala[:, None]
    if fala.shape[1] != musica.shape[1]:                      # (o clipe mono por cima de uma master estereo)
        fala = np.repeat(fala.mean(1, keepdims=True), musica.shape[1], axis=1)
    base = int(round(t0 * sr))
    r0 = max(base, int(round(trecho["ini_r"] * sr)))
    r1 = min(base + len(musica), int(round(trecho["fim_r"] * sr)))
    if r1 <= r0:
        return r0, r0, np.ones(0), np.zeros((0, musica.shape[1])), {"ganho_db": 0.0, "reduzido_db": 0.0}
    w = pesos_da_regiao(r0, r1, sr, r0, r1, inicio_livre, fim_livre)
    # a fala entra so no trecho dela (com a folga); a curva de abaixar vale na regiao inteira
    f0 = max(r0, int(round(trecho["ini"] * sr)))
    f1 = min(r1, int(round(trecho["fim"] * sr)))
    wf = pesos_da_regiao(r0, r1, sr, f0, f1, inicio_livre and f0 == r0, fim_livre and f1 == r1)
    t = np.arange(r0, r1) / float(sr)
    db = curva_em(trecho.get("curva"), t) if abaixar else np.zeros(len(t))
    gm = 1.0 + (10.0 ** (db / 20.0) - 1.0) * w
    m = musica[r0 - base:r1 - base] * gm[:, None]
    fs = fala[r0 - base:r1 - base]
    inteiro_s = 0.0
    voz = trecho.get("modo") == "voz"                         # 1.6.5: a pessoa escolheu "so a voz" ali
    if filme is not None and not voz:                         # 1.6.4: sem master, o som do clipe vai inteiro
        fb = np.asarray(filme, dtype=np.float64)
        if fb.ndim == 1:
            fb = fb[:, None]
        if fb.shape[1] != musica.shape[1]:
            fb = np.repeat(fb.mean(1, keepdims=True), musica.shape[1], axis=1)
        fb = fb[r0 - base:r1 - base]
        if len(fb) == len(fs):
            wi = pesos_inteiro(musica[r0 - base:r1 - base], sr)
            fs = fs * (1.0 - wi)[:, None] + fb * wi[:, None]
            inteiro_s = float((wi * wf).sum()) / sr
    s = fs * (float(polaridade) * 10.0 ** (ganho_db / 20.0)) * wf[:, None]
    # 1) a fala desce (ganho fixo g, no maximo FALA_DESCE_MAX_DB) ate a soma caber em max(PICO_MAX, |m|) onde a
    #    master tem folga: para s > 0, g <= (L - m) / s; para s < 0, g <= (L + m) / -s
    limite = np.maximum(PICO_MAX, np.abs(m))
    folga = np.abs(m) < PICO_MAX
    teto = np.full(s.shape, np.inf)
    pos, neg = (s > 0) & folga, (s < 0) & folga
    teto[pos] = (limite - m)[pos] / s[pos]
    teto[neg] = (limite + m)[neg] / -s[neg]
    g = float(min(1.0, np.min(teto))) if teto.size else 1.0
    g = max(g, 10.0 ** (-FALA_DESCE_MAX_DB / 20.0))
    # 2) se ainda passar (master ja no limite ali, ou a fala nao pode descer mais), a regiao inteira desce um ganho fixo
    #    h, que a mais nao passa nunca do maximo nem do que a propria master ja tinha
    soma = g * s
    mix = np.abs(m + soma)
    h = float(min(1.0, np.min(limite / np.maximum(mix, 1e-12)))) if mix.size else 1.0
    if h < 1.0:
        gm = gm * (1.0 + (h - 1.0) * w)
        soma = soma * h
    reduzido = -20.0 * np.log10(g) if g < 1.0 else 0.0
    return r0, r1, gm, soma, {"ganho_db": round(ganho_db - reduzido, 2), "reduzido_db": round(reduzido, 2),
                              "abaixa_db": round(float(db.min()) if len(db) else 0.0, 1),
                              "inteiro_s": round(inteiro_s, 2), "modo": "voz" if voz else "inteiro",
                              "antes_s": round(float(trecho.get("inteiro_s", 0.0)) if voz else 0.0, 2),
                              "regiao_db": round(20.0 * np.log10(h), 2) if h < 1.0 else 0.0}


def separar_longo(filme, musica, sr, t0, curva=None, fala=(), cancelar=None):
    """
    separar() para janelas longas: em pedacos de PEDACO_MAX_S (cada um com CONTEXTO_S dos dois lados, para o EQ do
    clipe ser medido em volta), somados com cruzamentos lineares de CRUZA_S nas divisas (memoria: o espectro de
    uma janela de 84 s ja ocupa algumas centenas de MB).
    """
    filme = np.asarray(filme, dtype=np.float64)
    musica = np.asarray(musica, dtype=np.float64)
    if filme.ndim == 1:
        filme = filme[:, None]
    n = min(len(filme), len(musica))
    L = int(round(PEDACO_MAX_S * sr))
    ctx = int(round(CONTEXTO_S * sr))
    if n <= L + 2 * ctx:
        return separar(filme[:n], musica[:n], sr, t0, curva, fala, cancelar)
    X = max(1, int(round(CRUZA_S * sr)))
    S = np.zeros((n, filme.shape[1]))
    inicios = list(range(0, n, L))
    if n - inicios[-1] < X:                                   # um ultimo pedaco minusculo vai junto com o anterior
        inicios.pop()
    rel = {"bandas_medidas": 0, "quadros": 0, "pedacos": len(inicios)}
    for i, a in enumerate(inicios):
        b = inicios[i + 1] if i + 1 < len(inicios) else n
        w0, w1 = max(0, a - ctx), min(n, b + ctx)
        Sp, r = separar(filme[w0:w1], musica[w0:w1], sr, t0 + w0 / float(sr), curva, fala, cancelar)
        rel["quadros"] += r["quadros"]
        rel["bandas_medidas"] = max(rel["bandas_medidas"], r["bandas_medidas"])
        k = np.arange(w0, w1, dtype=np.float64)
        w = np.ones(w1 - w0)
        if i > 0:
            w *= np.clip((k - (a - X / 2.0)) / X, 0.0, 1.0)
        if b < n:
            w *= np.clip(((b + X / 2.0) - k) / X, 0.0, 1.0)
        S[w0:w1] += Sp * w[:, None]
    return S, rel


def reamostrar(x, sr_de, sr_para):
    """Reamostragem pela FFT (so para a PREVIA de um trecho curto: o arquivo final fica na taxa da master)."""
    x = np.asarray(x, dtype=np.float64)
    if sr_de == sr_para or len(x) == 0:
        return x
    n = len(x)
    m = int(round(n * float(sr_para) / sr_de))
    X = np.fft.rfft(x, axis=0)
    Y = np.zeros((m // 2 + 1,) + X.shape[1:], np.complex128)
    k = min(len(X), len(Y))
    Y[:k] = X[:k]
    return np.fft.irfft(Y, m, axis=0) * (float(m) / n)
