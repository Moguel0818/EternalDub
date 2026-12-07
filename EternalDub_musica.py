# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_musica.py - VIDEOCLIPES: a musica em alta qualidade (FLAC, MP3...) no lugar do som ruim do clipe.

Nada aqui depende da interface grafica nem do FFmpeg (so de numpy):
  * sugerir o nome da faixa de uma musica (tags ARTIST e TITLE). (Na 1.4 e na 1.5 este modulo tambem ADIVINHAVA se
    um arquivo arrastado era musica ou dublagem, pelas tags, pela extensao e pela duracao do video; na 1.6 isso
    acabou: quem decide e a pessoa, no assistente de entrada. Veja EternalDub_fluxo.)
  * PONTAS: medir como o clipe faz a musica aparecer e sumir (fade-in, fade-out ou corte seco) e descrever isso
    como uma curva de volume, que a montagem (EternalDub_core.MontadorPedacos) aplica a musica. Assim a musica em
    alta qualidade comeca e termina como no clipe, em vez de tocar inteira por cima da vinheta da TV ou depois de o
    clipe ja ter feito o fade.

Como as pontas sao medidas: o clipe e a musica sao a MESMA gravacao. Em cada quadro de 100 ms, o ganho coerente
<clipe, musica> / <musica, musica> (na banda de 80 a 1000 Hz, com uma busca de +-2 ms para acompanhar o wow da fita)
diz quanto da musica esta no clipe naquele momento. Falas, aplausos e o chiado da fita quase nao entram nessa conta
(nao se parecem com a musica), entao um locutor falando por cima do fim nao atrapalha. Dividindo pelo ganho tipico
(a mediana da musica inteira), o fade aparece como uma curva que vai de 1 a 0. Uma curva lisa (linear, cosseno ou
exponencial) e ajustada a ela: duas masterizacoes nunca tem exatamente a mesma dinamica, e a curva ajustada ignora
essas pequenas variacoes. Um corte seco (o clipe corta a musica de uma vez) e localizado com quadros de 20 ms.

O meio da musica nunca e mexido: so o comeco e o fim seguem o clipe.

  * FITA (1.5): a velocidade de um VHS varia um pouco e devagar ao longo da musica (o motor da fita nao e perfeito,
    a fita estica). Uma velocidade unica deixa a musica ate dezenas de ms fora do lugar em partes do clipe. Aqui a
    variacao e medida janela por janela (medir_fita) e vira uma curva lisa (CurvaFita); a montagem le a musica com a
    velocidade acompanhando a curva, como uma fita (ReamostradorFita): o tom acompanha (variacoes de 0,1% = 1,7
    cents, inaudivel), o tempo fica certo em cada ponto da musica e nao ha emendas nem estalos.
"""
import os
import re

import numpy as np

VERSAO_MUSICA = "1.7.0"

FORMAS = ("lin", "cos", "exp")     # linear, cosseno (suave nas pontas) e exponencial (reta em dB, ate -60 dB)
NOMES_FORMAS = {"lin": "linear", "cos": "cosseno", "exp": "exponencial"}

SR_ANALISE = 8000                  # o audio leve de analise do EternalDub (mono, 8 kHz)
CHEIO = 0.6                        # a musica esta "inteira" no clipe (relativo ao ganho tipico)
SUMIU = 0.06                       # ... e "sumiu" (-24 dB): fim do fade-out / comeco do fade-in
CORTE_MAX = 0.5                    # s: fade mais curto que isto e conferido com quadros de 20 ms (corte seco?)
BORDA_S = 90.0                     # s analisados com resolucao fina no comeco e no fim da musica dentro do clipe
# 1.6.7: ONDE a musica existe no clipe, pela semelhanca de cada quadro (e nao pelo volume). Antes de ela entrar (ou
# depois de sair) o clipe pode ter OUTROS sons: batidas, uma vinheta, aplausos, um locutor. Pelo volume coerente
# esses sons parecem "um pouco da musica" e viravam um fade longo e errado (Rita Lee, "Atlantida": batidas soltas de
# 0 a 7,8 s e a musica entrando num corte seco viravam um fade-in de 6,6 a 11,1 s, por cima das batidas).
PRES_FIRME = 0.6                   # semelhanca do quadro relativa a tipica (suavizada): a musica esta ali
PRES_AUSENTE = 0.45                # media abaixo disto num trecho: a musica NAO esta ali (outro som ou silencio)...
REL_AUSENTE = 0.2                  # ... o volume coerente dela e no maximo isto (-14 dB, contando a sorte do melhor
#                                    deslocamento de cada quadro): nao e so a musica abaixada...
ENERGIA_AUSENTE_DB = 0.0           # ... e o clipe ali nao tem mais som (na banda) do que a musica teria no volume dela:
#                                    se ela estivesse ali, apareceria (a presenca baixa nao e ela encoberta por outro
#                                    som mais alto, como aplausos ou uma fala no fim do clipe, nem ela sumindo no chiado)
AUSENTE_MIN_S = 0.6                # pelo menos isto sem a musica antes de ela entrar (ou depois de ela sair)
FIRME_S = 3.0                      # a musica "entrou" quando fica presente em 70% dos 3 s seguintes
PRES_SUAVE = 4                     # a presenca e suavizada em 2 x 4 + 1 quadros (0,45 s)
NCC_MIN = 0.3                      # semelhanca tipica clipe x musica abaixo disto: "nao bate" (sincronia sem prova)
NCC_MIN_PROVADA = 0.12             # ... com a sincronia provada pela forma de onda (_sincronia_provada): o som de TV
#                                    ou de VHS gasto fica em 0,2 a 0,3 mesmo com a musica no lugar certo
PROVA_JANELA_S = 4.0               # a prova: janelas de 4 s (como as da fita) espalhadas pela musica...
PROVA_JANELAS = 24
PROVA_TOL_S = 0.006                # ... em que a correlacao de fase acha a musica no lugar (+-6 ms), com pico claro


# ----------------------------------------------------------------- arquivos de musica
def tem_video(arq):
    """O arquivo tem imagem de verdade? (capa de disco embutida, 'attached_pic', nao conta)"""
    return any(f.tipo == "video" and not f.disposicao.get("attached_pic") for f in arq.faixas)


def nome_da_musica(arq, padrao="Música"):
    """'Artista - Título' pelas tags; senao o nome do arquivo sem o numero da faixa ('01 - Musica.flac' -> 'Musica')."""
    tags = getattr(arq, "tags", None) or {}
    artista = (tags.get("artist") or tags.get("album_artist") or tags.get("albumartist") or "").strip()
    titulo = (tags.get("title") or "").strip()
    if artista and titulo:
        return "%s - %s" % (artista, titulo)
    if titulo:
        return titulo
    base = os.path.splitext(os.path.basename(arq.caminho))[0]
    base = re.sub(r"^\s*\d{1,3}\s*[-._)]+\s*", "", base).strip()
    return base or padrao


def cents(atempo):
    """Quanto o tom muda (cents; 100 = um semitom) ao mudar a velocidade como numa fita (tempo_esticado = t / atempo)."""
    return 1200.0 * float(np.log2(float(atempo or 1.0)))


# ----------------------------------------------------------------- curva de volume (fade-in e fade-out)
def _forma(nome, s):
    """Ganho de um fade-out na fracao s (0 = comeco do fade, 1 = fim): 1 -> 0."""
    s = np.clip(s, 0.0, 1.0)
    if nome == "cos":
        return 0.5 * (1.0 + np.cos(np.pi * s))
    if nome == "exp":
        return np.where(s >= 1.0, 0.0, 10.0 ** (-3.0 * s))          # reta em dB ate -60 dB, depois silencio
    return 1.0 - s


def ganho_fades(t, entrada=None, saida=None):
    """
    Ganho (0 a 1) da musica em cada tempo t (s, linha do tempo do filme/clipe).
      entrada: [t0, t1, forma]  silencio ate t0, sobe ate o volume normal em t1 (fade-in);
      saida:   [t0, t1, forma]  volume normal ate t0, desce ate o silencio em t1 (fade-out), silencio depois.
    """
    t = np.asarray(t, dtype=np.float64)
    g = np.ones(t.shape, np.float64)
    if entrada:
        t0, t1, f = float(entrada[0]), float(entrada[1]), entrada[2]
        g = g * _forma(f, 1.0 - (t - t0) / max(t1 - t0, 1e-6))
    if saida:
        t0, t1, f = float(saida[0]), float(saida[1]), saida[2]
        g = g * _forma(f, (t - t0) / max(t1 - t0, 1e-6))
    return g


class CurvaGanho:
    """
    Aplica ganho_fades() a blocos de amostras na linha do tempo do filme. Usada pela montagem do FLAC e pela previa
    (o mesmo ganho nas duas). __call__(pos, n) -> ganhos float32 (n,) ou None quando o bloco inteiro fica no volume
    normal (nada a fazer). `inicio`: amostra do filme que corresponde a pos = 0 (a previa comeca no meio).
    """

    def __init__(self, entrada, saida, sr, inicio=0):
        self.entrada = list(entrada) if entrada else None
        self.saida = list(saida) if saida else None
        self.sr = float(sr)
        self.inicio = int(inicio)
        self._livre0 = float(self.entrada[1]) if self.entrada else -np.inf
        self._livre1 = float(self.saida[0]) if self.saida else np.inf

    def __bool__(self):
        return bool(self.entrada or self.saida)

    def __call__(self, pos, n):
        if n <= 0 or not self:
            return None
        a = (self.inicio + pos) / self.sr
        b = (self.inicio + pos + n - 1) / self.sr
        if a >= self._livre0 and b <= self._livre1:
            return None
        t = (self.inicio + pos + np.arange(n, dtype=np.float64)) / self.sr
        return ganho_fades(t, self.entrada, self.saida).astype(np.float32)


def descrever_fade(f, fmt):
    """'0:06.0 a 0:07.5 (linear)' (fmt formata segundos)."""
    if not f:
        return ""
    return "%s - %s (%s)" % (fmt(f[0]), fmt(f[1]), NOMES_FORMAS.get(f[2], f[2]))


# ----------------------------------------------------------------- medir as pontas no clipe
def _banda(x, sr, f0=80.0, f1=1000.0):
    """
    Passa-faixa de fase zero (~80 a 1000 Hz) com bordas suaves (gaussianas). Um corte "de tijolo" na frequencia faria
    ecos antes de cada batida (o som de uma batida apareceria dezenas de ms antes dela) e um corte seco do clipe
    pareceria um fade curto.
    """
    n = len(x)
    if n == 0:
        return np.zeros(0, np.float32)
    X = np.fft.rfft(np.asarray(x, dtype=np.float64), n)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    X *= (1.0 - np.exp(-(f / f0) ** 2)) * np.exp(-(f / f1) ** 2)
    return np.fft.irfft(X, n).astype(np.float32)


def musica_na_linha_do_clipe(mus, pedacos, atempo, n, sr=SR_ANALISE, deriva=None):
    """
    A musica (tempo original) posta na linha do tempo do clipe pelos pedacos [[ini_filme, fim_filme, ini_dub], ...]
    (ini_dub no tempo original; tempo_dub = ini_dub + (t - ini_filme) * atempo). Devolve (audio, onde_ha_musica).
      deriva: CurvaFita (ou None): a variacao da fita, somada ao tempo do clipe (t -> t + deriva(t)).
    """
    t = np.arange(n, dtype=np.float64) / sr
    if deriva is not None:
        t = t + deriva(t)
    u = np.full(n, np.nan)
    for fi, ff, di in pedacos:
        dentro = (t >= fi) & (t < ff)
        u[dentro] = di + (t[dentro] - fi) * float(atempo or 1.0)
    pos = u * sr
    ok = np.isfinite(pos) & (pos >= 0) & (pos < len(mus) - 1)
    y = np.zeros(n, np.float32)
    if ok.any():
        y[ok] = np.interp(pos[ok], np.arange(len(mus)), mus)
    return y, ok


def _ganhos(ref, m, ok_m, inis, L, K):
    """Ganho coerente, energia da musica e correlacao normalizada em cada quadro [i0, i0+L) (busca de +-K amostras)."""
    g = np.full(len(inis), np.nan)
    e = np.zeros(len(inis))
    c = np.zeros(len(inis))
    for j, i0 in enumerate(inis):
        if i0 - K < 0 or i0 + L + K > len(m) or i0 + L > len(ref) or not ok_m[i0:i0 + L].all():
            continue
        r = ref[i0:i0 + L].astype(np.float64)
        M = np.lib.stride_tricks.sliding_window_view(m[i0 - K:i0 + L + K].astype(np.float64), L)
        dots = M @ r
        nm = np.einsum("ij,ij->i", M, M) + 1e-12
        ncc = dots / np.sqrt(nm * (float(r @ r) + 1e-12))
        k = int(np.argmax(ncc))
        g[j], e[j], c[j] = dots[k] / nm[k], nm[k] / L, ncc[k]
    return g, e, c


def _mediana_movel(x, k):
    if len(x) == 0:
        return x
    pad = np.concatenate([np.full(k, np.nan), x, np.full(k, np.nan)])
    jan = np.lib.stride_tricks.sliding_window_view(pad, 2 * k + 1)
    out = np.full(len(x), np.nan)
    ok = np.isfinite(jan).any(axis=1)
    if ok.any():
        out[ok] = np.nanmedian(jan[ok], axis=1)
    return out


def _media_movel_nan(x, k):
    """Media movel de 2k+1 quadros que ignora os NaN (quadros sem medida)."""
    x = np.asarray(x, dtype=np.float64)
    if len(x) == 0:
        return x
    v = np.isfinite(x)
    ker = np.ones(2 * k + 1)
    soma = np.convolve(np.where(v, x, 0.0), ker, "same")
    cont = np.convolve(v.astype(np.float64), ker, "same")
    out = np.full(len(x), np.nan)
    ok = cont > 0
    out[ok] = soma[ok] / cont[ok]
    return out


def _presenca_firme(tt, pres, v, de_tras=False):
    """
    O primeiro quadro (o ultimo, de_tras) a partir do qual a musica FICA no clipe: presenca >= PRES_FIRME nele e em
    pelo menos 70% dos quadros medidos nos FIRME_S seguintes (anteriores). None se ela nunca fica.
    """
    val = v & np.isfinite(pres)
    bom = val & (pres >= PRES_FIRME)
    cb = np.concatenate([[0], np.cumsum(bom)])
    cv = np.concatenate([[0], np.cumsum(val)])
    idx = np.nonzero(bom)[0]
    for i in (idx[::-1] if de_tras else idx):
        if de_tras:
            a, b = int(np.searchsorted(tt, tt[i] - FIRME_S, "left")), int(i) + 1
        else:
            a, b = int(i), int(np.searchsorted(tt, tt[i] + FIRME_S, "right"))
        nv = cv[b] - cv[a]
        if nv >= 5 and cb[b] - cb[a] >= 0.7 * nv:
            return int(i)
    return None


def _outro_som_na_ponta(tt, pres, pres_bruta, rel, v, ponta_s, de_tras=False, energia=None):
    """
    1.6.7: a musica so ENTRA no clipe (so SAI, de_tras) depois (antes) de um trecho em que o clipe NAO tem a musica,
    embora a master toque ali: outro som (batidas, vinheta) ou silencio. ponta_s: onde a master comeca (acaba) no
    clipe. Devolve o tempo em que a musica passa a ficar no clipe (o ultimo em que fica), ou None: ela ja esta la
    desde a ponta (ou so foi abaixada, como sob uma fala, ou esta encoberta por um som mais alto, ou some aos poucos
    no chiado), e o ajuste normal dos fades decide.
      rel: volume coerente de cada quadro / o tipico;  energia: quanto a musica, no volume tipico dela, teria de som
      na banda em relacao ao que o clipe tem no quadro, dividido pelo mesmo numero onde ela esta firme (dB).
    """
    i = _presenca_firme(tt, pres, v, de_tras)
    if i is None:
        return None
    t = float(tt[i])
    if de_tras:
        fora, espaco = v & (tt > t + 0.2) & (tt <= ponta_s), ponta_s - t
    else:
        fora, espaco = v & (tt >= ponta_s) & (tt < t - 0.2), t - ponta_s
    if espaco < AUSENTE_MIN_S or fora.sum() < 5:
        return None
    pb, rb = pres_bruta[fora], rel[fora]
    pb, rb = pb[np.isfinite(pb)], rb[np.isfinite(rb)]
    if len(pb) < 5 or len(rb) < 5 or float(np.mean(pb)) > PRES_AUSENTE or float(np.median(rb)) > REL_AUSENTE:
        return None
    if energia is not None:
        eb = energia[fora]
        eb = eb[np.isfinite(eb)]
        if len(eb) < 5 or float(np.median(eb)) < ENERGIA_AUSENTE_DB:
            return None
    return t


def _sincronia_provada(ref, mu, ok, sr, a_ini, a_fim, cancelar=None):
    """
    1.6.7: a musica colocada (mu, na linha do tempo do clipe) esta no lugar certo? Em ate PROVA_JANELAS janelas de
    PROVA_JANELA_S espalhadas entre a_ini e a_fim (amostras), a correlacao de fase (_atraso_gcc, a mesma da fita) tem
    de achar a musica a menos de PROVA_TOL_S do lugar, com o pico claro (FITA_Q_MIN), em pelo menos metade delas.
    Com a sincronia provada assim, uma semelhanca tipica baixa e so o som gasto do clipe (TV, VHS), e nao a musica
    fora do lugar.
    """
    W = int(round(PROVA_JANELA_S * sr))
    if a_fim - a_ini < 2 * W:
        return False
    k = int(min(PROVA_JANELAS, max(2, (a_fim - a_ini) // W)))
    boas = total = 0
    for i0 in np.linspace(a_ini, a_fim - W, k).astype(int):
        if cancelar is not None and cancelar.is_set():
            return False
        if not ok[i0:i0 + W].all():
            continue
        a, b = ref[i0:i0 + W], mu[i0:i0 + W]
        if float(np.std(a)) < 1e-4 or float(np.std(b)) < 1e-4:
            continue
        total += 1
        x, p1, p2 = _atraso_gcc(a, b, sr, 0.05)
        if abs(x) <= PROVA_TOL_S and p1 >= FITA_Q_MIN * max(p2, 1e-12):
            boas += 1
    return total >= 4 and boas >= 0.5 * total


def _fade_ancorado(tt, rel, v, t_ancora, saida=False):
    """
    1.6.7: o fade-in que COMECA onde a musica passa a existir no clipe (t_ancora, depois de outro som), ou o fade-out
    que TERMINA onde ela deixa de existir (saida=True). So o comprimento e a forma sao ajustados (o ponto vem da
    presenca, que o outro som nao engana), e o volume de referencia e o de LOGO depois do fade (2 s): numa
    transmissao de TV o controle automatico de volume ainda sobe a musica por alguns segundos depois de um corte, e
    isso nao e um fade. Devolve (t0, t1, forma, erro) ou None.
    """
    if saida:                                      # o mesmo, com o tempo ao contrario
        r = _fade_ancorado(-tt[::-1], rel[::-1], v[::-1], -t_ancora)
        return (-r[1], -r[0], r[2], r[3]) if r else None
    ok = v & np.isfinite(rel)
    melhor = None
    duracoes = np.concatenate([np.arange(0.05, 1.0, 0.05), np.arange(1.0, 10.01, 0.25)])
    for t0 in np.arange(t_ancora - 0.3, t_ancora + 0.301, 0.05):
        for dur in duracoes:
            t1 = t0 + dur
            depois = ok & (tt >= t1) & (tt < t1 + 2.0)
            jan = ok & (tt >= t0 - 0.1) & (tt < t1 + 2.0)
            if depois.sum() < 8 or jan.sum() < 10:
                continue
            nivel = min(max(float(np.median(rel[depois])), 0.5), 2.0)
            y = rel[jan] / nivel
            s = (tt[jan] - t0) / dur
            for nome in FORMAS:
                err = float(np.mean((y - _forma(nome, 1.0 - s)) ** 2))       # o fade-in, como em ganho_fades
                if melhor is None or err < melhor[3]:
                    melhor = (float(t0), float(t1), nome, err)
    return melhor


def _sobe_devagar(tt, rel, v, t_ancora, saida=False):
    """
    1.6.7: onde a musica passa a existir no clipe (t_ancora, depois de outro som), ela ja vem no volume dela (um corte)
    ou ainda esta baixa (um fade-in, que a presenca so percebe quando ela ja se ouve)? Olha o volume coerente dos
    0,3 s logo depois do ponto, em relacao ao volume tipico da musica no clipe (rel = 1): num corte ele ja esta
    cheio; num fade, bem abaixo. Nao compara com os segundos seguintes: o controle automatico de volume da TV ainda
    sobe a musica por alguns segundos depois de um corte, e isso parecia um fade longo. saida=True: os 0,3 s antes
    do ponto em que ela deixa de existir (um fade-out termina baixo; um corte, cheio).
    """
    ok = v & np.isfinite(rel)
    perto = ok & ((tt > t_ancora - 0.3) & (tt <= t_ancora) if saida else (tt >= t_ancora) & (tt < t_ancora + 0.3))
    if perto.sum() < 3:
        return False
    return float(np.median(rel[perto])) <= 0.5


DEGRAU_MIN_DB = 5.0                # o degrau de um corte so vale com a musica pelo menos isto acima do chao do clipe


def _energias_db(x, sr, N, H, i0, i1):
    """Energia (dB) de quadros de N amostras, passo H, de x[i0:i1]; tempos de inicio de cada quadro (s)."""
    seg = np.ascontiguousarray(x[i0:i1], dtype=np.float64)
    nq = (len(seg) - N) // H + 1
    if nq < 1:
        return np.zeros(0), np.zeros(0)
    q = np.lib.stride_tricks.as_strided(seg, shape=(nq, N), strides=(seg.strides[0] * H, seg.strides[0]))
    return 10.0 * np.log10(np.mean(q * q, axis=1) + 1e-12), (i0 + np.arange(nq) * H) / float(sr)


def _degrau_de_energia(x, sr, t_aprox, subida=True, m=None, antes_s=0.4, depois_s=0.3):
    """
    1.6.7: o ponto exato de um CORTE seco de edicao, pelo proprio som do clipe (x, mono, sr) e pela musica colocada
    na mesma linha do tempo (m). Quadros de 5 ms (passo de 1 ms) e um modelo do som do clipe: sem a musica ele e o
    chao dele (o chiado; outros sons pesam pouco, porque o erro de cada quadro e limitado a 10 dB); com a musica, e a
    musica x o ganho do clipe, somada a esse chao. O corte e o ponto, entre t_aprox - antes_s e t_aprox + depois_s
    (t_aprox: onde a presenca disse que a musica comeca), que melhor explica a energia do clipe nos 0,3 s de cada
    lado. Assim nem uma nota da musica morrendo logo antes do corte, nem uma pausa logo depois, nem o chiado forte de
    um VHS puxam o ponto: um degrau simples de energia, ou da razao clipe/musica, caia dezenas de ms fora (e a medida
    coerente, que oscila com o wow, chegava 0,25 s atrasada). saida (subida=False): a musica SAI ali.
    Devolve (t, contraste_db: quanto a musica fica acima do chao do clipe) ou None.
    """
    if m is None:
        return None
    if not subida:
        antes_s, depois_s = depois_s, antes_s
    N5, H1 = max(2, int(0.005 * sr)), max(1, int(0.001 * sr))
    i0 = max(0, int((t_aprox - 0.9) * sr))
    i1 = min(len(x), len(m), int((t_aprox + 0.9) * sr))
    ec, tf = _energias_db(x, sr, N5, H1, i0, i1)
    em, _t = _energias_db(m, sr, N5, H1, i0, i1)
    k = min(len(ec), len(em))
    if k < 900:
        return None
    ec, em, tf = ec[:k], em[:k], tf[:k]
    sinal = 1 if subida else -1
    lado = (tf - t_aprox) * sinal                               # < 0: o lado sem a musica
    quieto = (lado >= -0.9) & (lado <= -0.25)
    forte = (lado >= 0.25) & (lado <= 0.9) & (em >= float(np.median(em)) - 10.0)
    if quieto.sum() < 100 or forte.sum() < 100:
        return None
    chao = float(np.median(ec[quieto]))
    ganho = float(np.median(ec[forte] - em[forte]))
    contraste = float(np.median(ec[forte])) - chao
    com = 10.0 * np.log10(10.0 ** ((em + ganho) / 10.0) + 10.0 ** (chao / 10.0))
    e_sem = np.minimum((ec - chao) ** 2, 100.0)
    e_com = np.minimum((ec - com) ** 2, 100.0)
    cs = np.concatenate([[0.0], np.cumsum(e_sem)])
    cc = np.concatenate([[0.0], np.cumsum(e_com)])
    W3 = int(round(0.3 / 0.001))
    melhor = None
    for j in np.nonzero((tf >= t_aprox - antes_s) & (tf <= t_aprox + depois_s))[0]:
        a, b = max(0, j - W3), min(k, j + W3)
        if j - a < 50 or b - j < 50:
            continue
        if subida:
            custo = (cs[j] - cs[a]) / (j - a) + (cc[b] - cc[j]) / (b - j)
        else:
            custo = (cc[j] - cc[a]) / (j - a) + (cs[b] - cs[j]) / (b - j)
        if melhor is None or custo < melhor[0]:
            melhor = (custo, j)
    if melhor is None:
        return None
    return float(tf[melhor[1]]) + 0.5 * N5 / float(sr), contraste     # o centro do 1o quadro do outro lado


def _ponto_do_corte(ref, mu, refb, m, ok, sr, g0, t_pres, entrada):
    """
    1.6.7: o corte seco onde a musica entra no clipe (sai, entrada=False) depois (antes) de outro som. t_pres: onde a
    presenca disse que ela passa a existir (+-0,2 s). 1o: o degrau de energia (_degrau_de_energia), no som inteiro e
    na banda de 80 a 1000 Hz (num VHS chiado a musica fica bem mais acima do chao ali), o de maior contraste; 2o,
    se o degrau nao for claro: a medida coerente com quadros de 20 ms; se nenhuma das duas cair perto da presenca,
    fica a propria presenca (melhor 50 ms de rampa no lugar quase certo que um ponto errado por meio segundo).
    Devolve [t0, t1, "lin"].
    """
    medidas = [d for d in (_degrau_de_energia(ref, sr, t_pres, subida=entrada, m=mu),
                           _degrau_de_energia(refb, sr, t_pres, subida=entrada, m=m)) if d is not None]
    dg = max(medidas, key=lambda d: d[1]) if medidas else None
    if dg is not None and dg[1] >= DEGRAU_MIN_DB and abs(dg[0] - t_pres) <= 0.35:
        return [round(dg[0] - 0.005, 4), round(dg[0] + 0.005, 4), "lin"]
    f = _refinar_curto(refb, m, ok, sr, g0, t_pres - 0.15, t_pres + 0.15, not entrada)
    if f and f[1] - f[0] <= 0.12 and abs(0.5 * (f[0] + f[1]) - t_pres) <= 0.2:
        return f
    return [round(t_pres - 0.025, 4), round(t_pres + 0.025, 4), "lin"]


ABAIXADA_MIN_S = 2.0               # 1.6.7: a musica "abaixada" no comeco do clipe por pelo menos isto...
ABAIXADA_NIVEL = (0.1, 0.7)        # ... num nivel entre -20 e -3 dB do normal (abaixo disso e silencio: um fade)...
ABAIXADA_SOBE_DB = 4.0             # ... e quase sem subir ate voltar (num fade-in o volume sobe o tempo todo)


def _musica_abaixada(tt, rel, v, ini_s):
    """
    1.6.7: no comeco do clipe a musica esta ABAIXADA (sob uma fala, como numa cena de filme) e depois volta ao
    volume dela? Isso nao e um fade-in: a master deve tocar abaixada ali (as Camadas fazem isso, seguindo a curva do
    clipe), e nao entrar de mansinho por segundos. Pela 1.6.6 a rampa ajustada ia de -2,9 a 16,6 s num clipe com a
    musica 12 dB abaixo por 8 s. Devolve (t_volta, nivel_db) ou None (silencio, fade de verdade, ou ja no volume).
    """
    ok = v & np.isfinite(rel)
    cheio = ok & (rel >= CHEIO)
    idx = np.nonzero(cheio)[0]
    t_cheio = None
    for i in idx:                                  # o primeiro quadro a partir do qual ela FICA no volume (70% de 3 s)
        j = ok & (tt >= tt[i]) & (tt < tt[i] + FIRME_S)
        if j.sum() >= 5 and np.mean(rel[j] >= CHEIO) >= 0.7:
            t_cheio = float(tt[i])
            break
    if t_cheio is None or t_cheio - ini_s < ABAIXADA_MIN_S:
        return None
    reg = ok & (tt >= ini_s) & (tt < t_cheio - 0.3)
    if reg.sum() < 20:
        return None
    x = rel[reg]
    nivel = float(np.median(x))
    if not ABAIXADA_NIVEL[0] <= nivel <= ABAIXADA_NIVEL[1]:
        return None
    terco = max(1, len(x) // 3)
    l1, l3 = float(np.median(x[:terco])), float(np.median(x[-terco:]))
    if 20.0 * np.log10(max(l3, 1e-6) / max(l1, 1e-6)) > ABAIXADA_SOBE_DB:
        return None
    return t_cheio, 20.0 * np.log10(nivel)


def _ajustar_saida(tt, rel, v):
    """
    Fade-out que melhor explica rel (ja normalizado) nos tempos tt (v = quadros validos). Devolve (t0, t1, forma, erro)
    ou None (a musica nao some no clipe).
    """
    cheios = np.where(v & (rel >= CHEIO))[0]
    if not len(cheios):
        return None
    ult = cheios[-1]
    depois = np.where(v[ult:] & (rel[ult:] <= SUMIU))[0]
    if len(depois):
        t_some = tt[ult + depois[0]]
    else:                                          # a musica (ou o clipe) acaba no meio do fade
        resto = np.where(v[ult + 1:])[0]
        if not len(resto) or rel[ult + 1 + resto[-1]] > 0.35:
            return None
        t_some = tt[ult + 1 + resto[-1]]
    perto = (tt >= t_some - 45.0) & (tt <= t_some + 5.0)      # so a regiao do fade entra no ajuste (mais rapido)
    tt, rel, v = tt[perto], rel[perto], v[perto]
    melhor = None
    duracoes = np.concatenate([np.arange(0.05, 1.0, 0.05), np.arange(1.0, 30.01, 0.25)])
    for t1 in np.arange(t_some - 1.0, t_some + 3.01, 0.05):
        for dur in duracoes:
            t0 = t1 - dur
            # o volume de referencia e o de LOGO antes do fade (2,5 s): numa transmissao de TV o compressor faz o
            # volume do clipe mudar de uma parte da musica para outra, e uma janela longa confundiria isso com o fade
            jan = v & (tt >= t0 - 1.5) & (tt <= min(t1 + 1.0, t_some + 1.0))
            if jan.sum() < 6:
                continue
            antes = v & (tt >= t0 - 2.5) & (tt < t0 - 0.05)
            nivel = float(np.median(rel[antes])) if antes.sum() >= 5 else 1.0
            nivel = min(max(nivel, 0.5), 2.0)
            s = (tt[jan] - t0) / dur
            y = rel[jan] / nivel
            for nome in FORMAS:
                err = float(np.mean((y - _forma(nome, s)) ** 2))
                if melhor is None or err < melhor[3]:
                    melhor = (float(t0), float(t1), nome, err)
    return melhor


def _refinar_curto(refb, m, ok, sr, g0, t0, t1, saida):
    """
    Fade curto ou corte seco: mede de novo com quadros de 20 ms (passo de 5 ms) e ajusta uma rampa (linear) por minimos
    quadrados, com passos de 5 ms. Um corte seco vira uma rampa de ~20 ms centrada no ponto do corte (o quadro que
    cruza o corte tem so parte da musica). None se nao der para medir.
    """
    L, H, K = int(0.02 * sr), int(0.005 * sr), max(1, int(0.001 * sr))
    i_a, i_b = int((t0 - 0.4) * sr), int((t1 + 0.4) * sr)
    inis = np.arange(max(K, i_a), max(K, i_b), H)
    g, e, _ = _ganhos(refb, m, ok, inis, L, K)
    tt = (inis + L / 2.0) / sr
    v = np.isfinite(g)
    if v.sum() < 8:
        return None
    rel = np.where(v, g / g0, np.nan)
    if not saida:                                  # fade-in: o mesmo, com o tempo ao contrario
        tt, rel, v = -tt[::-1], rel[::-1], v[::-1]
    tt, rel = tt[v], rel[v]
    meio = len(tt) // 3                            # o volume "inteiro" e o do comeco da janela (antes do fade)
    nivel = min(max(float(np.median(rel[:max(1, meio)])), 0.5), 2.0)
    y = rel / nivel
    melhor = None
    for b in np.arange(tt[0] + 0.05, tt[-1] - 0.02, 0.005):
        for dur in (0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.17, 0.25, 0.35, 0.5, 0.65):
            err = float(np.mean((y - _forma("lin", (tt - (b - dur)) / dur)) ** 2))
            if melhor is None or err < melhor[0]:
                melhor = (err, b - dur, b)
    if melhor is None:
        return None
    f = [melhor[1], melhor[2]]
    if not saida:
        f = [-f[1], -f[0]]
    return [round(float(f[0]), 4), round(float(f[1]), 4), "lin"]


def _musica_presente(refb, m, ok, sr, t0, t1, g0):
    """
    O clipe TEM a musica entre t0 e t1 (s)? Olha o DESENHO do volume (envelope em quadros de 50 ms, banda de 80 a
    1000 Hz) do clipe e da musica colocada: se o clipe esta no volume que a musica poria ali (g0 = ganho tipico) e
    os dois desenhos sobem e descem juntos (correlacao, com folga de +-150 ms), a musica esta la.
    E uma segunda opiniao para os fades, que NAO depende de a sincronia estar certa no milissegundo: a medida
    principal (ganho coerente) cai a zero se a musica estiver 10 ms fora do lugar, e isso parecia um fade.
    Devolve True (esta), False (nao esta: silencio, ou outro som, como um locutor) ou None (menos de 1 s: nao da
    para dizer).
    """
    H = int(0.05 * sr)
    i0, i1 = max(0, int(t0 * sr)), min(len(refb), len(m), int(t1 * sr))
    n = (i1 - i0) // H
    if n < 20:
        return None
    corte = slice(i0, i0 + n * H)
    com = ok[corte].reshape(n, H).all(axis=1)
    er = np.sqrt(np.mean(refb[corte].astype(np.float64).reshape(n, H) ** 2, axis=1))
    em = np.sqrt(np.mean(m[corte].astype(np.float64).reshape(n, H) ** 2, axis=1))
    com &= em > 1e-3 * (float(np.median(em[com])) if com.any() else 0.0)
    if com.sum() < 20 or g0 <= 0:
        return None
    nivel = float(np.sqrt(np.mean(er[com] ** 2) / (np.mean(em[com] ** 2) + 1e-18))) / g0
    melhor = -1.0
    for k in range(-3, 4):                                     # +-150 ms
        a = er[max(0, k):n + min(0, k)]
        b = em[max(0, -k):n + min(0, -k)]
        v = com[max(0, k):n + min(0, k)] & com[max(0, -k):n + min(0, -k)]
        if v.sum() < 16:
            continue
        a, b = a[v] - a[v].mean(), b[v] - b[v].mean()
        den = float(np.sqrt((a @ a) * (b @ b)))
        if den > 0:
            melhor = max(melhor, float(a @ b) / den)
    return nivel >= 0.6 and melhor >= 0.6


def _fade_confirmado(f, refb, m, ok, sr, g0, inicio_musica, fim_musica, saida):
    """
    Um fade medido so vale se, na parte em que ele diz que a musica ja sumiu (ou ainda nao apareceu), o clipe NAO
    tiver a musica: confere da metade da rampa ate a ponta da musica no clipe (_musica_presente).
    """
    meio = 0.5 * (f[0] + f[1])
    a, b = (meio, fim_musica) if saida else (inicio_musica, meio)
    return _musica_presente(refb, m, ok, sr, a, b, g0) is not True


def medir_pontas(ref, mus, pedacos, atempo=1.0, sr=SR_ANALISE, fim_s=None, cancelar=None, deriva=None,
                 ncc_min=NCC_MIN):
    """
    Mede o fade-in e o fade-out (ou cortes secos) que o CLIPE faz na musica.
      ref:     audio do clipe (mono, sr; int16 ou float), linha do tempo do clipe a partir de 0;
      mus:     audio da musica (mono, sr), tempo original;
      pedacos: como a musica entra no clipe (EternalDub_core.pedacos_efetivos), atempo: velocidade;
      fim_s:   fim do video (a musica nunca passa dali);  deriva: CurvaFita da fita (ou None);
      ncc_min: semelhanca tipica minima para medir (1.6.7: NCC_MIN_PROVADA quando a sincronia ja foi provada pela
               forma de onda; o som de um VHS gasto nao chega a NCC_MIN e as pontas nem eram medidas).
    Devolve dict: entrada ([t0, t1, forma] ou None), saida (idem), ok (deu para medir), motivo (se nao deu),
    ncc (semelhanca tipica clipe x musica, 0 a 1), ganho (volume tipico do clipe em relacao a musica),
    recusadas (['entrada', 'saida']: fades medidos e descartados porque o clipe tem a musica ali; 1.6),
    musica_entra / musica_sai (1.6.7: onde a musica passa a existir no clipe, depois de OUTRO som que a master nao
    tem, ou onde ela deixa de existir antes de outro som; None quando ela ja esta la desde a ponta).
    """
    ref = np.asarray(ref)
    mus = np.asarray(mus)
    if ref.dtype.kind in "iu":
        ref = ref.astype(np.float32) / 32768.0
    if mus.dtype.kind in "iu":
        mus = mus.astype(np.float32) / 32768.0
    n = len(ref)
    if fim_s:
        n = min(n, int(fim_s * sr))
    vazio = {"entrada": None, "saida": None, "ok": False, "motivo": "", "ncc": 0.0, "ganho": 0.0}
    if n < 2 * sr or len(mus) < 2 * sr:
        vazio["motivo"] = "curto"
        return vazio
    refb = _banda(ref[:n], sr)
    m, ok = musica_na_linha_do_clipe(_banda(mus, sr), pedacos, atempo, n, sr, deriva)
    if ok.sum() < 2 * sr:
        vazio["motivo"] = "sem_musica"
        return vazio
    L, H, K = int(0.1 * sr), int(0.05 * sr), max(1, int(0.002 * sr))
    onde = np.where(ok)[0]
    a_ini, a_fim = int(onde[0]), int(onde[-1])
    # quadros finos (50 ms) nas bordas, um por segundo no meio (so para o volume tipico)
    finos = np.concatenate([np.arange(a_ini, min(a_fim, a_ini + int(BORDA_S * sr)), H),
                            np.arange(max(a_ini, a_fim - int(BORDA_S * sr)), a_fim, H)])
    meio = np.arange(a_ini, a_fim, sr)
    inis = np.unique(np.concatenate([finos, meio]))
    if cancelar is not None and cancelar.is_set():
        return vazio
    g, e, c = _ganhos(refb, m, ok, inis, L, K)
    tt = (inis + L / 2.0) / sr
    com_som = np.isfinite(g) & (e > 0)
    if com_som.sum() < 10:
        vazio["motivo"] = "sem_musica"
        return vazio
    v = com_som & (e > 1e-3 * np.median(e[com_som]))           # quadros em que a musica tem som (-30 dB)
    if v.sum() < 10:
        vazio["motivo"] = "sem_musica"
        return vazio
    forte = v & (e >= np.median(e[v]))
    g0 = float(np.median(g[forte]))
    ncc = float(np.median(c[forte]))
    vazio.update(ncc=ncc, ganho=g0)
    provada = False
    if ncc_min > NCC_MIN_PROVADA and NCC_MIN_PROVADA <= ncc < ncc_min:     # 1.6.7: som gasto ou sincronia errada?
        mu, _ok = musica_na_linha_do_clipe(mus, pedacos, atempo, n, sr, deriva)
        provada = _sincronia_provada(ref[:n], mu, ok, sr, a_ini, a_fim, cancelar)
        if provada:
            ncc_min = NCC_MIN_PROVADA
    vazio["sinc_provada"] = provada
    if g0 <= 0 or ncc < ncc_min:
        vazio["motivo"] = "nao_bate"                            # sincronia errada, ou a musica nao e a do clipe
        return vazio
    rel = np.where(v, g / g0, np.nan)
    corpo = v & (tt > tt[0] + 20.0) & (tt < tt[-1] - 20.0)
    if corpo.sum() >= 10 and np.mean((rel[corpo] >= 0.4) & (rel[corpo] <= 2.5)) < 0.6:
        vazio["motivo"] = "nao_bate"
        return vazio
    # so os quadros finos (passo de 50 ms) entram no ajuste das curvas
    fino = np.isin(inis, finos)
    tt_f, v_f = tt[fino], v[fino]
    rel_b = np.where(v_f, rel[fino], np.nan)
    rel_f = _mediana_movel(rel_b, 2)
    pres_b = np.where(v_f, c[fino] / ncc, np.nan)
    pres = _media_movel_nan(pres_b, PRES_SUAVE)
    # quanto de som a musica teria em cada quadro (no volume tipico dela) perto do que o clipe tem, em dB, relativo a
    # onde ela esta firme: acima de 0 o clipe ali e mais baixo do que ela seria (se faltar presenca, ela nao esta
    # ali); abaixo de 0, outro som mais alto a encobriria (e a presenca baixa nao prova nada)
    soma = np.concatenate([[0.0], np.cumsum(refb.astype(np.float64) ** 2)])
    i_f = inis[fino]
    e_clipe = (soma[np.minimum(i_f + L, len(refb))] - soma[np.minimum(i_f, len(refb))]) / L
    energia = np.where(v_f & (e_clipe > 0), g0 * g0 * e[fino] / np.maximum(e_clipe, 1e-20), np.nan)
    firme = np.isfinite(energia) & np.isfinite(pres_b) & (pres_b >= PRES_FIRME)
    energia = 10.0 * np.log10(energia / float(np.median(energia[firme]))) if firme.sum() >= 10 else None
    # 1.6.7: outro som antes de a musica entrar (ou depois de ela sair)? Entao o fade e ajustado so com os quadros a
    # partir dali: o outro som nao e "um pouco da musica" (sem fade que caiba, e um corte seco ali)
    t_entra = _outro_som_na_ponta(tt_f, pres, pres_b, rel_b, v_f, a_ini / sr, energia=energia)
    t_sai = _outro_som_na_ponta(tt_f, pres, pres_b, rel_b, v_f, a_fim / sr, de_tras=True, energia=energia)
    if t_entra is not None and t_sai is not None and t_sai <= t_entra:
        t_entra = t_sai = None
    ok_f = v_f & np.isfinite(rel_f)
    corte_sai = corte_entra = None                              # cortes secos depois/antes de outro som
    resultado_abaixada = None
    mu = None
    if t_sai is not None or t_entra is not None:               # (a musica sem filtro: o filtro de banda espalha o
        mu, _ok = musica_na_linha_do_clipe(mus, pedacos, atempo, n, sr, deriva)   # corte alguns ms para tras)
    if t_sai is not None:
        saida = _fade_ancorado(tt_f, rel_f, ok_f, t_sai, saida=True) \
            if _sobe_devagar(tt_f, rel_b, ok_f, t_sai, saida=True) else None
        if saida is None:
            corte_sai = _ponto_do_corte(ref[:n], mu, refb, m, ok, sr, g0, t_sai, False)
            saida = (corte_sai[0], corte_sai[1], "lin", 0.0)
    else:
        saida = _ajustar_saida(tt_f, rel_f, ok_f)
    if t_entra is not None:
        entrada = _fade_ancorado(tt_f, rel_f, ok_f, t_entra) if _sobe_devagar(tt_f, rel_b, ok_f, t_entra) else None
        if entrada is None:
            corte_entra = _ponto_do_corte(ref[:n], mu, refb, m, ok, sr, g0, t_entra, True)
            entrada = (corte_entra[0], corte_entra[1], "lin", 0.0)
    else:
        r_in = _ajustar_saida(-tt_f[::-1], rel_f[::-1], ok_f[::-1])
        entrada = (-r_in[1], -r_in[0], r_in[2], r_in[3]) if r_in else None
        abaixada = _musica_abaixada(tt_f, rel_f, ok_f, a_ini / sr) if entrada else None
        if abaixada:                                           # 1.6.7: nao e fade: fica para as Camadas
            entrada = None
            resultado_abaixada = [round(a_ini / sr, 3), round(abaixada[0], 3), round(abaixada[1], 1)]
    resultado = {"entrada": None, "saida": None, "ok": True, "motivo": "", "ncc": ncc, "ganho": g0,
                 "recusadas": [], "musica_entra": t_entra, "musica_sai": t_sai, "sinc_provada": provada,
                 "abaixada": resultado_abaixada}
    if saida:
        f = [round(saida[0], 3), round(saida[1], 3), saida[2]]
        if corte_sai:
            f = corte_sai
        elif f[1] - f[0] < CORTE_MAX:
            f = _refinar_curto(refb, m, ok, sr, g0, f[0], f[1], True) or f
        if not _fade_confirmado(f, refb, m, ok, sr, g0, a_ini / sr, a_fim / sr, True):
            resultado["recusadas"].append("saida")              # 1.6: o clipe TEM a musica onde o fade diz que nao
            f = None
        resultado["saida"] = f
    if entrada:
        f = [round(entrada[0], 3), round(entrada[1], 3), entrada[2]]
        if corte_entra:
            f = corte_entra
        elif f[1] - f[0] < CORTE_MAX:
            f = _refinar_curto(refb, m, ok, sr, g0, f[0], f[1], False) or f
        if f[0] <= a_ini / sr + 0.02 and f[1] - f[0] <= 0.03:
            f = None                                            # so o comeco da propria musica: nada a fazer
        elif not _fade_confirmado(f, refb, m, ok, sr, g0, a_ini / sr, a_fim / sr, False):
            resultado["recusadas"].append("entrada")
            f = None
        resultado["entrada"] = f
    if resultado["saida"] and resultado["saida"][0] >= n / float(sr) - 0.02:
        resultado["saida"] = None                               # 1.6.7: depois do fim do video: nao muda nada
    if resultado["entrada"] and resultado["saida"] and resultado["entrada"][1] > resultado["saida"][0]:
        resultado["entrada"] = None                             # nao se cruzam: fica so o fade-out (o mais comum)
    return resultado


# ================================================================= FITA: a velocidade de um VHS varia ao longo da musica
FITA_JANELA_S = 4.0       # cada medida compara 4 s do clipe com a musica
FITA_PASSO_S = 1.0        # uma medida por segundo
FITA_BUSCA_S = 0.2        # 1a passada: procura ate +-200 ms em volta da sincronia detectada
FITA_FINO_S = 0.015       # 2a passada: +-15 ms em volta da curva da 1a (nao se perde em musica muito repetitiva)
FITA_GRADE_S = 1.0        # a curva tem um ponto por segundo
FITA_SUAVE = 3.0          # suavidade da curva: segue variacoes mais lentas que ~10 s (as mais rapidas sao minimas)
FITA_MINIMO_S = 0.002     # a curva so e usada se variar mais que 2 ms (senao a fita estava estavel)
FITA_RESTO_MAX_S = 0.006  # medidas espalhadas mais que isto em volta da curva: o clipe nao tem a musica (ou e outra)
FITA_BANDA = (150.0, 3500.0)
FITA_Q_MIN = 1.3          # pico / segundo pico da correlacao de fase: abaixo disto a janela NAO tem a musica (fala,
#                           vinheta, defeito da fita) e a "medida" e so ruido: nao entra na curva (1.6)
FITA_VIZINHA_S = 2.5      # duas janelas sao "vizinhas" a ate 2,5 s uma da outra
FITA_TOL_LARGA = (0.004, 0.008)   # passada larga: vizinhas com a musica medem quase o mesmo desvio: ate 4 ms + 8 ms
#                                   por segundo entre elas (a fita e um resto de velocidade mudam devagar)
FITA_TOL_FINA = (0.003, 0.002)    # passada fina, ja em volta da curva: 3 ms + 2 ms por segundo
FITA_SEGUE_S = 3.0        # fora do trecho medido a curva continua em linha reta por 3 s; dali em diante fica parada


def _atraso_gcc(a, b, sr, busca_s, centro_s=0.0, banda=FITA_BANDA):
    """
    Quanto `b` esta atrasado em relacao a `a` (s): b(t) ~ a(t - atraso). Correlacao cruzada com PHAT (so a fase de
    cada frequencia conta, entao o pico e estreito mesmo quando os dois sons tem equalizacao e dinamica diferentes),
    na banda `banda`, procurando em centro_s +- busca_s, com refinamento parabolico (fracao de amostra).
    Devolve (atraso_s, pico, segundo_pico): o pico mais alto e o mais alto fora de +-3 ms dele.
    """
    n = len(a)
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    w = np.hanning(n)
    A = np.fft.rfft(a * w, nfft)
    B = np.fft.rfft(b * w, nfft)
    f = np.fft.rfftfreq(nfft, 1.0 / sr)
    X = B * np.conj(A)
    X /= np.abs(X) + 1e-12
    X *= (f >= banda[0]) & (f <= banda[1])
    r = np.fft.irfft(X, nfft)
    c = int(round(centro_s * sr))
    L = max(1, int(round(busca_s * sr)))
    k = np.arange(c - L, c + L + 1)
    v = r[k % nfft]
    i = int(np.argmax(v))
    frac = 0.0
    if 0 < i < len(v) - 1:
        y0, y1, y2 = v[i - 1], v[i], v[i + 1]
        den = y0 - 2.0 * y1 + y2
        if den < 0:
            frac = float(np.clip(0.5 * (y0 - y2) / den, -0.5, 0.5))
    m = max(1, int(round(0.003 * sr)))
    resto = np.concatenate([v[:max(0, i - m)], v[i + m + 1:]])
    return (int(k[i]) + frac) / sr, float(v[i]), float(resto.max()) if len(resto) else 0.0


def _resolver_pentadiagonal(d0, d1, d2, b):
    """Resolve M z = b (M simetrica, positiva, com 5 diagonais: d0 principal, d1 e d2 acima dela). LDL^T, O(n)."""
    n = len(d0)
    D = np.zeros(n)
    l1 = np.zeros(n)
    l2 = np.zeros(n)
    for i in range(n):
        v = d0[i]
        if i >= 1:
            v -= l1[i - 1] ** 2 * D[i - 1]
        if i >= 2:
            v -= l2[i - 2] ** 2 * D[i - 2]
        D[i] = v
        if i + 1 < n:
            u = d1[i] - (l2[i - 1] * l1[i - 1] * D[i - 1] if i >= 1 else 0.0)
            l1[i] = u / v
        if i + 2 < n:
            l2[i] = d2[i] / v
    y = np.array(b, dtype=np.float64)
    for i in range(n):
        if i >= 1:
            y[i] -= l1[i - 1] * y[i - 1]
        if i >= 2:
            y[i] -= l2[i - 2] * y[i - 2]
    z = y / D
    for i in range(n - 1, -1, -1):
        if i + 1 < n:
            z[i] -= l1[i] * z[i + 1]
        if i + 2 < n:
            z[i] -= l2[i] * z[i + 2]
    return z


def medidas_que_contam(t, L, Q, tol=FITA_TOL_LARGA, grupo=None, candidatas=None):
    """
    Em quais janelas o clipe TEM a musica: as unicas medidas que podem entrar na curva da fita, na velocidade e na
    conferencia final. O criterio e a COERENCIA entre vizinhas, nao so a nitidez do pico:
      * duas janelas "concordam" se estao a ate FITA_VIZINHA_S uma da outra (e no mesmo `grupo` = trilha) e medem
        quase o mesmo desvio: ate tol[0] + tol[1] por segundo entre elas;
      * uma janela conta se concorda com uma janela ANTES e com uma DEPOIS dela (esta no meio de uma sequencia);
      * uma janela de PONTA (so tem vizinhas de um lado) conta se o pico dela e claro (Q = pico / segundo pico
        >= FITA_Q_MIN) e ela concorda com uma janela que conta;
      * a sequencia toda so vale se tiver pelo menos 2 janelas de pico claro;
      * a CAUDA: as janelas entre a ultima que conta e a ponta da trilha (onde a propria master comeca ou acaba)
        contam, mesmo fracas, se TODAS elas concordam com alguma que ja conta. E o fim (e o comeco) da musica: as
        ultimas janelas so tem musica em parte, o pico delas e fraco, e sem elas a curva chegava na ultima nota em
        linha reta (10 ms fora numa fita que muda depressa). Se uma so falha, a cauda inteira fica de fora: e o caso
        de uma fala antes da musica, em que a janela colada na musica concorda por acaso, mas as de antes nao.
    Por que: numa janela SEM a musica (uma fala antes de ela comecar, vinheta, defeito da fita) o "pico" e ruido e o
    desvio medido cai em qualquer lugar da faixa procurada, enquanto as janelas com a musica concordam entre si,
    porque a fita muda devagar. So o teste do Q nao basta: o ruido passa nele por acaso em 3% das janelas (13% na
    passada fina, que procura numa faixa estreita). E so a coerencia de UM lado tambem nao: a ultima janela de fala
    antes de a musica entrar concorda por acaso com a primeira janela da musica vezes demais.
    Na 1.5 toda janela tinha pelo menos 0,02 de peso. Onde so havia janelas sem musica, uma medida de ruido puxava a
    ponta da curva em mais de 10 ms: um clipe DIGITAL ganhava uma "curva de fita" que nao existe, a musica deixava
    de ser copia exata e os primeiros segundos saiam alguns ms fora do lugar.
    candidatas: (bool) so estas janelas podem contar (na passada fina: as que contaram na larga).
    """
    t, L, Q = (np.asarray(v, dtype=np.float64) for v in (t, L, Q))
    n = len(t)
    forte = Q >= FITA_Q_MIN
    pode = np.ones(n, bool) if candidatas is None else np.asarray(candidatas, dtype=bool)
    ordem = [int(i) for i in np.argsort(t, kind="stable") if pode[i]]
    antes, depois = [[] for _ in range(n)], [[] for _ in range(n)]
    for pos, i in enumerate(ordem):
        for j in ordem[pos + 1:]:
            dt = t[j] - t[i]
            if dt > FITA_VIZINHA_S:
                break
            if dt > 0 and (grupo is None or grupo[i] == grupo[j]) and abs(L[j] - L[i]) <= tol[0] + tol[1] * dt:
                depois[i].append(j)
                antes[j].append(i)
    meio = np.array([bool(antes[i]) and bool(depois[i]) for i in range(n)], dtype=bool)
    conta = meio.copy()
    for i in ordem:                                             # as pontas: pico claro + uma vizinha do meio
        if forte[i] and not meio[i] and any(meio[j] for j in antes[i] + depois[i]):
            conta[i] = True
    visto = np.zeros(n, bool)                                   # cada sequencia precisa de 2 janelas de pico claro
    for i in ordem:
        if visto[i] or not conta[i]:
            continue
        seq, pilha = [i], [i]
        visto[i] = True
        while pilha:
            a = pilha.pop()
            for b in antes[a] + depois[a]:
                if conta[b] and not visto[b]:
                    visto[b] = True
                    seq.append(b)
                    pilha.append(b)
        if int(forte[seq].sum()) < 2:
            conta[seq] = False
    # as caudas, trilha por trilha: do ultimo (primeiro) que conta ate a ponta, so se a cauda inteira concorda
    trilha = np.zeros(n, np.int64) if grupo is None else np.asarray(grupo)
    for g in sorted({int(trilha[i]) for i in ordem}):
        da_trilha = [i for i in ordem if trilha[i] == g]
        onde = [k for k, i in enumerate(da_trilha) if conta[i]]
        if not onde:
            continue
        for cauda, apoio in ((da_trilha[onde[-1] + 1:], antes), (da_trilha[:onde[0]][::-1], depois)):
            aceitas = []
            for i in cauda:
                if any(conta[j] or j in aceitas for j in apoio[i]):
                    aceitas.append(i)
                else:
                    aceitas = []
                    break
            if aceitas:
                conta[aceitas] = True
    return conta


def pesos_da_fita(Q, conta=None):
    """
    O peso de cada medida da fita: 0 se ela nao conta (`conta`, de medidas_que_contam; sem ele, o teste do pico
    claro); senao cresce com a qualidade Q, ate 1 (uma medida fraca que conta fica com pelo menos 0,02).
    """
    Q = np.asarray(Q, dtype=np.float64)
    vale = (Q >= FITA_Q_MIN) if conta is None else np.asarray(conta, dtype=bool)
    return np.where(vale, np.clip(Q - 1.0, 0.02, 1.0), 0.0)


def segurar_fora_das_medidas(g, z, t, conta, segue_s=FITA_SEGUE_S):
    """
    Fora do trecho MEDIDO (antes da primeira e depois da ultima medida que conta) a curva continua em linha reta por
    `segue_s` (as pontas da musica: as janelas de 4 s nao chegam ate a primeira e a ultima nota) e dali em diante
    fica parada. Sem medidas a fita "continua como estava"; seguir em linha reta para sempre inventaria dezenas de
    ms de curva durante uma fala longa antes da musica. g, z: a grade e a curva;  t: tempo das medidas;  conta:
    quais valem (bool).
    """
    usadas = np.asarray(t)[np.asarray(conta, dtype=bool)]
    if not len(usadas) or len(g) < 2:
        return z
    z = np.array(z, dtype=np.float64)
    a, b = float(usadas.min()) - segue_s, float(usadas.max()) + segue_s
    va, vb = float(np.interp(a, g, z)), float(np.interp(b, g, z))
    z[g < a], z[g > b] = va, vb
    return z


def curva_no_trecho_medido(g, z, t, conta):
    """Os valores da curva (grade g, valores z) entre a primeira e a ultima medida que conta (todos, se nao ha)."""
    usadas = np.asarray(t)[np.asarray(conta, dtype=bool)]
    if not len(usadas):
        return np.asarray(z, dtype=np.float64)
    dentro = (g >= usadas.min() - 1e-9) & (g <= usadas.max() + 1e-9)
    if not dentro.any():
        return np.array([float(np.interp(usadas.mean(), g, z))])
    return np.asarray(z, dtype=np.float64)[dentro]


def suavizar_curva(t, y, peso, passo=FITA_GRADE_S, suave=FITA_SUAVE, iteracoes=6, ini=None, fim=None):
    """
    Curva lisa por medidas (t, y) com pesos: suavizador de Whittaker numa grade de `passo` s (minimiza o erro
    ponderado + suave * soma das segundas diferencas ao quadrado), com pesos robustos (Tukey): uma medida errada
    (fala por cima, musica repetitiva) nao puxa a curva. ini/fim: a grade cobre pelo menos [ini, fim] (fora das
    medidas a curva continua em linha reta; veja segurar_fora_das_medidas). Uma medida com peso 0 nao conta (e o
    peso robusto dela sai 0). Devolve (grade, curva, residuos, pesos_robustos).
    """
    t = np.asarray(t, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    peso = np.asarray(peso, dtype=np.float64)
    if not (peso > 0).any():                                    # nenhuma medida conta: curva nula
        g = np.array([float(t.min()) if len(t) else 0.0])
        return g, np.zeros(1), y.copy(), np.zeros(len(y))
    a = min(t.min(), ini) if ini is not None else t.min()
    b = max(t.max(), fim) if fim is not None else t.max()
    g = np.arange(np.floor(a / passo) * passo, b + passo, passo)
    m = len(g)
    if m < 3:
        z = np.full(max(m, 1), float(np.median(y)))
        return g[:len(z)] if len(g) else np.array([float(t.min())]), z, y - z[0], np.ones(len(y))
    i = np.clip(((t - g[0]) / passo).astype(np.int64), 0, m - 2)
    f = (t - g[i]) / passo
    rob = np.ones(len(t))
    # segundas diferencas: D^T D (5 diagonais; cada linha de D e [1, -2, 1])
    lin = np.arange(m - 2)
    c0, c1, c2 = (np.bincount(lin + k, minlength=m).astype(np.float64) for k in range(3))
    p0 = c0 + 4.0 * c1 + c2
    p1 = -2.0 * (c0 + c1)
    p2 = c0
    z = np.zeros(m)
    for _ in range(iteracoes):
        w = peso * rob
        d0 = suave * p0 + np.bincount(i, w * (1 - f) ** 2, m) + np.bincount(i + 1, w * f ** 2, m)
        d1 = suave * p1 + np.bincount(i, w * (1 - f) * f, m)
        d2 = suave * p2
        b = np.bincount(i, w * (1 - f) * y, m) + np.bincount(i + 1, w * f * y, m)
        z = _resolver_pentadiagonal(d0, d1, d2, b + 1e-12)
        r = y - (z[i] * (1 - f) + z[i + 1] * f)
        # cada medida e julgada pelo ruido que se espera dela (peso baixo = medida fraca = mais folga): uma medida
        # fraca mas coerente (o fim do clipe, uma parte mais calma) continua contando, so os erros grosseiros saem
        rn = r * np.sqrt(np.maximum(peso, 1e-6))
        s = 1.4826 * float(np.median(np.abs(rn[peso > 0]))) + 2e-5
        u = rn / (4.685 * s)
        rob = np.where((np.abs(u) < 1.0) & (peso > 0), (1.0 - u ** 2) ** 2, 0.0)
    return g, z, r, rob


class CurvaFita:
    """
    A variacao da fita como funcao do tempo do clipe: deriva(t) (s), somada ao tempo do clipe antes de achar o
    ponto da musica (tempo_musica = (t + deriva(t) - atraso) * atempo). Guardada como {"t0", "passo", "d"} (os
    pontos da grade); entre os pontos, interpolacao cubica (Catmull-Rom): lisa, passa por todos os pontos.
    Antes do primeiro e depois do ultimo ponto vale o valor da ponta.
    """

    def __init__(self, dados):
        self.t0 = float(dados["t0"])
        self.passo = float(dados["passo"])
        self.d = np.asarray(dados["d"], dtype=np.float64)

    def __call__(self, t):
        t = np.asarray(t, dtype=np.float64)
        m = len(self.d)
        if m == 1:
            return np.full(t.shape, self.d[0])
        x = np.clip((t - self.t0) / self.passo, 0.0, m - 1.0)
        i = np.minimum(np.floor(x).astype(np.int64), m - 2)
        f = x - i
        p0, p1 = self.d[np.maximum(i - 1, 0)], self.d[i]
        p2, p3 = self.d[i + 1], self.d[np.minimum(i + 2, m - 1)]
        return 0.5 * (2.0 * p1 + (p2 - p0) * f + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * f ** 2 +
                      (3.0 * (p1 - p2) + p3 - p0) * f ** 3)

    def faixa(self):
        """(menor, maior) valor da curva (s)."""
        return float(self.d.min()), float(self.d.max())


def medir_fita(ref, mus, pedacos, atempo=1.0, sr=SR_ANALISE, fim_s=None, cancelar=None):
    """
    Mede como a velocidade da fita variou ao longo do clipe, com a sincronia atual (pedacos, atempo) como base.
      ref: audio do clipe (mono, sr), linha do tempo do clipe;  mus: audio da musica (mono, sr), tempo original.
    A musica e posta no lugar pela sincronia atual; a cada segundo, 4 s do clipe sao comparados com a musica
    (_atraso_gcc) e o desvio que sobra e medido com fracao de milissegundo. Janelas sem musica (falas, vinheta,
    silencio) nao contam. Duas passadas: a 1a procura +-200 ms; a 2a, +-15 ms em volta da curva da 1a.
    Devolve dict:
      curva:   {"t0", "passo", "d"} (CurvaFita; os valores ja sem o `ajuste_s`) ou None (fita estavel: varia menos
               de 2 ms, ou nao deu para medir);
      ajuste_s: o desvio tipico (mediana), que deve ir para o atraso (tempo_clipe: atraso_novo = atraso - ajuste_s);
      faixa_ms: (menor, maior) da curva antes de tirar o ajuste;  resto_ms: o que sobra depois de seguir a curva
               (90% das medidas ficam dentro disto);  n: medidas usadas;  ok, motivo ('curto', 'sem_musica',
               'nao_bate').
    """
    ref = np.asarray(ref)
    mus = np.asarray(mus)
    if ref.dtype.kind in "iu":
        ref = ref.astype(np.float32) / 32768.0
    if mus.dtype.kind in "iu":
        mus = mus.astype(np.float32) / 32768.0
    n = len(ref)
    if fim_s:
        n = min(n, int(fim_s * sr))
    vazio = {"curva": None, "ajuste_s": 0.0, "faixa_ms": (0.0, 0.0), "resto_ms": 0.0, "n": 0, "ok": False,
             "motivo": ""}
    W = int(round(FITA_JANELA_S * sr))
    if n < W + sr or len(mus) < W:
        vazio["motivo"] = "curto"
        return vazio
    m, ok = musica_na_linha_do_clipe(mus, pedacos, atempo, n, sr)
    # silencio dos dois lados: as janelas das pontas podem passar do comeco/fim do clipe (cobrindo 60% dele), entao a
    # curva comeca e termina perto das pontas da musica (em vez de 2 s para dentro)
    zeros = np.zeros(W, np.float32)
    ref = np.concatenate([zeros, ref[:n].astype(np.float32), zeros])
    m = np.concatenate([zeros, m, zeros])
    cumok = np.concatenate([[0], np.cumsum(np.concatenate([np.zeros(W, bool), ok, np.zeros(W, bool)]))])
    inis = []
    for i0 in range(W - int(0.4 * W), W + n - int(0.6 * W) + 1, int(round(FITA_PASSO_S * sr))):
        if cumok[i0 + W] - cumok[i0] < 0.6 * W:               # a musica tem de cobrir 60% da janela
            continue
        if float(np.std(ref[i0:i0 + W])) < 1e-4 or float(np.std(m[i0:i0 + W])) < 1e-4:
            continue
        inis.append(i0)
    if len(inis) < 8:
        vazio["motivo"] = "sem_musica"
        return vazio
    # o tempo de cada medida e o meio do pedaco da janela que tem a musica (nas pontas ela nao cobre a janela toda)
    cumt = np.concatenate([[0.0], np.cumsum(np.concatenate([np.zeros(W), ok, np.zeros(W)]) * np.arange(n + 2 * W))])
    tc = np.array([(cumt[i0 + W] - cumt[i0]) / max(1, cumok[i0 + W] - cumok[i0]) - W for i0 in inis]) / sr

    def passada(mm, busca):
        L, Q = np.zeros(len(inis)), np.zeros(len(inis))
        for k, i0 in enumerate(inis):
            if cancelar is not None and cancelar.is_set():
                return None, None
            # mm(t) ~ ref(t - x): a musica esta x atrasada -> o ponto certo da musica e t + x (deriva = x)
            x, p1, p2 = _atraso_gcc(ref[i0:i0 + W], mm[i0:i0 + W], sr, busca)
            L[k], Q[k] = x, p1 / max(p2, 1e-9)
        return L, Q
    onde = np.where(ok)[0]
    lim = (onde[0] / sr, onde[-1] / sr)                         # a curva cobre do comeco ao fim da musica no clipe
    L, Q = passada(m, FITA_BUSCA_S)
    if L is None:
        return vazio
    larga = medidas_que_contam(tc, L, Q)                        # as janelas em que o clipe tem a musica
    peso = pesos_da_fita(Q, larga)
    if (peso > 0).sum() < 8:                                    # quase nenhuma tem
        vazio["motivo"] = "sem_musica"
        return vazio
    g, z, r, rob = suavizar_curva(tc, L, peso, FITA_GRADE_S, FITA_SUAVE, ini=lim[0], fim=lim[1])
    if np.mean(rob[peso > 0] > 0.5) < 0.5:                      # a maioria das medidas nao concorda entre si
        vazio["motivo"] = "nao_bate"
        return vazio
    z = segurar_fora_das_medidas(g, z, tc, rob > 0.5)
    # Refinamento: dentro de uma janela de 4 s a propria fita ja muda alguns ms, e a medida puxa para os sons mais
    # fortes da janela. Entao a musica e posta de novo no clipe JA seguindo a curva, e o que sobra (quase constante
    # dentro de cada janela) e medido e somado a curva. Duas voltas bastam.
    for _ in range(2):
        curva = CurvaFita({"t0": g[0], "passo": FITA_GRADE_S, "d": z})
        mm, _ok = musica_na_linha_do_clipe(mus, pedacos, atempo, n, sr, curva)
        L, Q = passada(np.concatenate([zeros, mm, zeros]), FITA_FINO_S)
        if L is None:
            return vazio
        # (so entre as janelas que ja contavam na passada larga: a fina procura numa faixa estreita, onde o ruido
        # passa por musica com muito mais facilidade)
        peso = pesos_da_fita(Q, medidas_que_contam(tc, L, Q, FITA_TOL_FINA, candidatas=larga))
        if (peso > 0).sum() < 8:
            vazio["motivo"] = "sem_musica"
            return vazio
        g2, z2, r, rob = suavizar_curva(tc, L, peso, FITA_GRADE_S, FITA_SUAVE, ini=lim[0], fim=lim[1])
        z = segurar_fora_das_medidas(g, z + z2, tc, rob > 0.5)  # (a mesma grade: os mesmos tempos das janelas)
    boas = rob > 0.5                                            # (so as janelas que tem a musica e concordam)
    resto = float(np.percentile(np.abs(r[boas]), 90)) if boas.any() else 0.0
    if resto > FITA_RESTO_MAX_S or np.mean(rob[peso > 0] > 0.5) < 0.5:
        vazio.update(motivo="nao_bate", resto_ms=1000.0 * resto)
        return vazio
    # "a fita variou?" e respondido so pelo trecho MEDIDO: a continuacao em linha reta alem da primeira e da ultima
    # medida aumenta o ruido da ponta, e nao pode ser ela a transformar um clipe digital em "fita"
    zm = curva_no_trecho_medido(g, z, tc, boas)
    ajuste = round(float(np.median(zm)) * 1000.0) / 1000.0     # em ms inteiros: vai para o atraso
    res = {"curva": None, "ajuste_s": 0.0, "faixa_ms": (1000.0 * float(zm.min()), 1000.0 * float(zm.max())),
           "resto_ms": 1000.0 * resto, "n": int(boas.sum()), "ok": True, "motivo": ""}
    if float(zm.max() - zm.min()) >= FITA_MINIMO_S:
        res["curva"] = {"t0": round(float(g[0]), 3), "passo": float(FITA_GRADE_S),
                        "d": [round(float(v) - ajuste, 6) for v in z]}
        res["ajuste_s"] = ajuste
    return res


class ReamostradorFita:
    """
    Le a musica com velocidade variavel, como uma fita: a amostra de saida k vem da posicao pos[k] da entrada
    (em amostras, com fracao). Filtro: sinc com janela de Kaiser de `taps` coeficientes, numa tabela de 512 fases
    com interpolacao linear entre fases (erro de tempo e de fase desprezivel). Com velocidades perto de 1, 64
    coeficientes passam ate 20 kHz (a 44,1 kHz) sem mexer no som e as imagens ficam abaixo de -90 dB.
      ler:   ler(n) -> float32 (k, canais), lendo a entrada em ordem (k < n so quando ela acaba);
      corte: fracao da banda mantida (1 = ate a metade da taxa); use 1/velocidade se ela passar de ~1,001;
      fases, dtype: (1.6) tabela mais fina e contas em 64 bits, para o filtro longo do arquivo final de uma musica
             (EternalDub_master: 256 coeficientes, beta 14, 4096 fases: erro abaixo de -130 dB ate 21 kHz).
    Antes do comeco e depois do fim da entrada ha silencio. As posicoes pedidas nunca voltam no tempo.
    """
    FASES = 512

    def __init__(self, ler, canais, taps=64, beta=8.6, corte=1.0, fases=None, dtype=np.float32):
        self.ler = ler
        self.C = int(canais)
        self.taps = int(taps)
        self.dtype = dtype
        if fases:
            self.FASES = int(fases)
        self.h = self.taps // 2
        x = (np.arange(self.FASES + 1)[:, None] / self.FASES) + (self.h - 1 - np.arange(self.taps))[None, :]
        jan = np.i0(beta * np.sqrt(np.clip(1.0 - (x / self.h) ** 2, 0.0, 1.0))) / np.i0(beta)
        k = corte * np.sinc(corte * x) * jan
        k /= k.sum(axis=1, keepdims=True)                      # ganho 1 em qualquer fase
        self.tab = k.astype(dtype)
        self.dtab = np.diff(self.tab, axis=0)
        self.buf = np.zeros((0, self.C), np.float32)           # amostras [base, base + len(buf)) da entrada
        self.base = 0
        self.lidos = 0                                         # amostras ja lidas da entrada
        self.fim = False

    def _janela(self, lo, hi):
        """Amostras [lo, hi) da entrada (zeros fora dela), lendo o que faltar."""
        lo_r = max(lo, 0)
        if lo_r > self.base:                                   # o que ficou para tras nao volta mais
            k = min(lo_r - self.base, len(self.buf))
            self.buf = self.buf[k:]
            self.base += k
        while self.lidos < hi and not self.fim:
            pedido = max(hi - self.lidos, 16384)
            bloco = self.ler(pedido)
            if len(bloco) < pedido:
                self.fim = True
            if not len(bloco):
                break
            ini = self.lidos
            self.lidos += len(bloco)
            if self.lidos <= lo_r:                             # (pulando ate onde a leitura comeca a valer)
                self.buf = self.buf[:0]
                self.base = self.lidos
                continue
            if ini < lo_r:
                bloco = bloco[lo_r - ini:]
                ini = lo_r
            if not len(self.buf):
                self.base = ini
            self.buf = np.concatenate([self.buf, np.asarray(bloco, dtype=np.float32).reshape(-1, self.C)])
        jan = np.zeros((hi - lo, self.C), np.float32)
        a, b = max(lo, self.base), min(hi, self.base + len(self.buf))
        if b > a:
            jan[a - lo:b - lo] = self.buf[a - self.base:b - self.base]
        return jan

    def acabou(self, pos):
        """A entrada ja acabou e a posicao `pos` (amostras) passou do fim dela (so silencio daqui em diante)."""
        return self.fim and pos > self.lidos + self.h

    def gerar(self, pos):
        """Amostras de saida (`dtype` (len(pos), canais)) nas posicoes `pos` (amostras da entrada, crescentes)."""
        pos = np.asarray(pos, dtype=np.float64)
        out = np.zeros((len(pos), self.C), self.dtype)
        ar = np.arange(self.taps)
        bloco = 4096 if self.taps <= 64 else 2048
        for c0 in range(0, len(pos), bloco):
            p = pos[c0:c0 + bloco]
            fl = np.floor(p)
            j0 = fl.astype(np.int64) - self.h + 1
            lo, hi = int(j0[0]), int(j0[-1]) + self.taps
            jan = self._janela(lo, hi)
            fase = (p - fl) * self.FASES
            f0 = np.minimum(fase.astype(np.int64), self.FASES - 1)
            a = (fase - f0).astype(self.dtype)
            coef = self.tab[f0] + a[:, None] * self.dtab[f0]
            out[c0:c0 + len(p)] = np.einsum("mt,mtc->mc", coef, jan[(j0 - lo)[:, None] + ar[None, :]])
        return out
