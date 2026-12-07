# SPDX-License-Identifier: MIT
"""Sinais sinteticos para os testes (nada de arquivos de midia no repositorio)."""
import os
import subprocess
import wave

import numpy as np

SR = 48000

# 1.6: o fluxo e o idioma de um audio sao escolhidos pela pessoa no assistente de entrada; os testes entregam a
# escolha pronta a Janela._adicionar_arquivos(..., escolha=...), sem abrir a janela do assistente.
ESCOLHA_DUB = {"fluxo": "dublagem", "idioma": "por"}
ESCOLHA_MUS = {"fluxo": "musica", "idioma": "por", "pontas": "auto", "idioma_no_clipe": True}


def tons(dur, sr=SR, base=220.0, passo=37.0, bloco=0.5, ruido=0.004, semente=1):
    """
    Um tom diferente a cada `bloco` s (frequencia = base + passo * numero_do_bloco): qualquer deslocamento ou
    corte errado, por menor que seja, muda a forma de onda. Devolve float32 mono.
    """
    t = np.arange(int(round(dur * sr))) / sr
    f = base + passo * np.floor(t / bloco)
    fase = 2 * np.pi * np.cumsum(f) / sr
    x = 0.5 * np.sin(fase) * (0.6 + 0.4 * np.sin(2 * np.pi * 3.1 * t))
    return (x + np.random.RandomState(semente).randn(len(t)) * ruido).astype(np.float32)


def gravar_wav(caminho, x, sr=SR):
    with wave.open(caminho, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def codificar(entrada, saida, *opcoes):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", entrada, *opcoes, saida], check=True,
                   stdin=subprocess.DEVNULL)


# Quadros FLAC de 4608 amostras (96 ms a 48 kHz): o MKV guarda o tempo em ms, entao cada quadro cai num tempo exato.
# O FFmpeg 8 passou a usar 4096 (85,33 ms, arredondado no MKV); sem isto os testes amostra a amostra da previa
# dependeriam da versao do FFmpeg. (O arredondamento em si e testado a parte, em test_ordem.py.)
FLAC_EXATO = ["-c:a", "flac", "-frame_size", "4608"]


def dublagem_flac(pasta, nome, x, sr=SR):
    wav = os.path.join(pasta, nome + ".wav")
    gravar_wav(wav, x, sr)
    saida = os.path.join(pasta, nome + ".mka")
    codificar(wav, saida, *FLAC_EXATO)
    return saida


def filme_com_video(pasta, nome, x, sr=SR, flac=None, anexo=None):
    """
    MKV com um video minusculo e o audio x (o audio dentro de um arquivo com video, como num remux).
      flac: opcoes do FLAC (padrao FLAC_EXATO);  anexo: (arquivo, mimetype) anexado ao MKV, como uma fonte ou capa.
    """
    wav = os.path.join(pasta, nome + ".wav")
    gravar_wav(wav, x, sr)
    saida = os.path.join(pasta, nome + ".mkv")
    dur = len(x) / sr
    extra = ["-attach", anexo[0], "-metadata:s:t:0", "mimetype=%s" % anexo[1]] if anexo else []
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x48:r=24:d=%.3f" % dur,
                    "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "mpeg4", "-q:v", "8", *(flac or FLAC_EXATO),
                    *extra, "-shortest", saida], check=True, stdin=subprocess.DEVNULL)
    return saida


def decodificar(caminho, pos=0, sr=SR):
    """Audio inteiro da faixa `pos`, mono float32 em `sr` (o que o FFmpeg entrega, sem nenhum corte)."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:%d" % pos,
                        "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       stdout=subprocess.PIPE, check=True, stdin=subprocess.DEVNULL)
    return np.frombuffer(p.stdout, dtype="<f4")


# ---------------------------------------------------------------- videoclipes (1.4)
def musica(dur, sr=44100, bpm=112.0, semente=7):
    """
    Uma "musica" sintetica (bumbo, caixa, chimbal, baixo, acordes e melodia), estereo float32. Repete compassos e
    acordes como uma musica de verdade, o que torna a medicao trecho a trecho mais dificil (picos vizinhos altos).
    """
    rs = np.random.RandomState(semente)
    n = int(round(dur * sr))
    x = np.zeros(n, np.float64)
    batida = 60.0 / bpm
    prog = [0, 5, 7, 3, 0, 8, 10, 7]

    def nota(f, t0, d, forma, amp, ataque, soltura):
        i0, i1 = int(t0 * sr), min(n, int((t0 + d + soltura) * sr))
        if i0 >= n or i1 <= i0:
            return
        tt = np.arange(i1 - i0) / sr
        env = np.minimum(1.0, tt / ataque) * np.where(tt < d, 1.0, np.exp(-(tt - d) / max(soltura / 4, 1e-3)))
        if forma == "saw":
            y = sum(np.sin(2 * np.pi * f * k * tt) / k for k in range(1, 8))
        else:
            y = np.sin(2 * np.pi * f * tt + 1.5 * np.sin(2 * np.pi * 2 * f * tt) + 0.8 * np.sin(2 * np.pi * 5.5 * tt))
        x[i0:i1] += amp * env * y

    k, tb = 0, 0.0
    while tb < dur:
        grau = prog[(k // 8) % len(prog)]
        f0 = 110.0 * 2 ** (grau / 12)
        secao = int(tb // 16) % 4
        b = k % 4
        i0 = int(tb * sr)
        if b in (0, 2):                                    # bumbo
            m = min(n - i0, int(0.25 * sr))
            tt = np.arange(m) / sr
            x[i0:i0 + m] += 0.6 * np.sin(2 * np.pi * (50 + 80 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 12)
        else:                                              # caixa
            m = min(n - i0, int(0.2 * sr))
            x[i0:i0 + m] += 0.3 * rs.randn(m) * np.exp(-np.arange(m) / sr * 18)
        for h in range(2):                                 # chimbal
            j0 = int((tb + h * batida / 2) * sr)
            m = max(0, min(n - j0, int(0.05 * sr)))
            if m:
                ru = np.diff(np.concatenate([[0], rs.randn(m)]))
                x[j0:j0 + m] += 0.08 * ru * np.exp(-np.arange(m) / sr * 80)
        nota(f0 / 2, tb, batida * 0.8, "saw", 0.12, 0.005, 0.05)                    # baixo
        if b == 0:                                                                  # acorde
            for semi in (0, 4 if grau not in (3, 8) else 3, 7):
                nota(f0 * 2 * 2 ** (semi / 12), tb, 4 * batida * 0.95, "saw", 0.035, 0.05, 0.3)
        if secao in (1, 2) and rs.rand() < 0.8:                                     # melodia
            escala = [0, 2, 3, 5, 7, 8, 10, 12]
            fm = 440.0 * 2 ** ((grau + escala[rs.randint(len(escala))]) / 12)
            nota(fm, tb + (batida / 2 if rs.rand() < 0.3 else 0), batida * (0.9 if rs.rand() < 0.7 else 1.8),
                 "fm", 0.07, 0.02, 0.1)
        k += 1
        tb += batida
    x = np.tanh(1.2 * x) * 0.7
    d = int(0.0007 * sr)
    return np.stack([x, np.concatenate([np.zeros(d), x[:-d]]) * 0.95], axis=1).astype(np.float32)


def som_de_clipe(mus, sr_mus, inicio, dur, sr=48000, velocidade=1.0, fade_in=None, fade_out=None, corte=None,
                 falas=0.0, ruido_db=-45.0, wow_ms=0.3, semente=3, deriva=None):
    """
    O som de um videoclipe gravado de fita: a musica `mus` comeca em `inicio` s do clipe (negativo = o clipe comeca no
    meio dela), tocada `velocidade` vezes mais rapido (o tom muda junto, como numa fita), em mono, sem agudos,
    comprimida, com chiado e wow; fade_in/fade_out = (t0, duracao) no tempo do clipe; corte = a musica some de uma vez;
    falas = segundos de "falas" (rajadas de ruido) antes da musica.   tempo_clipe = inicio + tempo_musica / velocidade
    deriva(t): a velocidade da fita variando devagar (s, como a curva da fita do EternalDub): no tempo t do clipe toca
    a musica em (t + deriva(t) - inicio) * velocidade.
    """
    rs = np.random.RandomState(semente)
    n = int(round(dur * sr))
    tc = np.arange(n) / sr
    wow = wow_ms / 1000.0 * (np.sin(2 * np.pi * 0.7 * tc) + 0.3 * np.sin(2 * np.pi * 6.1 * tc))
    pos = (tc - inicio + wow + (deriva(tc) if deriva is not None else 0.0)) * velocidade * sr_mus
    mono = mus.mean(axis=1).astype(np.float64)
    ok = (pos >= 0) & (pos < len(mono) - 1)
    y = np.zeros(n)
    y[ok] = np.interp(pos[ok], np.arange(len(mono)), mono)
    f = np.fft.rfftfreq(n, 1 / sr)
    y = np.fft.irfft(np.fft.rfft(y) / np.sqrt(1 + (f / 8000.0) ** 6) * (f / 90.0) ** 2 / (1 + (f / 90.0) ** 2), n)
    y = np.tanh(1.6 * y) / 1.6 * 1.1
    g = np.ones(n)
    if fade_in:
        g *= np.clip((tc - fade_in[0]) / fade_in[1], 0, 1)
    if fade_out:
        g *= np.clip(1 - (tc - fade_out[0]) / fade_out[1], 0, 1)
    if corte is not None:
        g[tc >= corte] = 0.0
    y *= g
    for t0 in np.arange(0.3, falas - 0.4, 0.55):
        i0, m = int(t0 * sr), int(0.35 * sr)
        r = rs.randn(m)
        fr = np.fft.rfftfreq(m, 1 / sr)
        r = np.fft.irfft(np.fft.rfft(r) * np.exp(-((fr - 700) / 400) ** 2), m)
        y[i0:i0 + m] += 0.25 * r / (np.abs(r).max() + 1e-9) * np.hanning(m)
    y += 10 ** (ruido_db / 20) * rs.randn(n)
    return y.astype(np.float32)


def loop_repetitivo(dur, sr=44100, bpm=150.0, semente=11, intro_compassos=8, vocal=True):
    """
    Musica em LOOP (1.6): o MESMO compasso (bumbo, caixa, chimbal, baixo sequenciado) repetido identico do comeco ao
    fim, como numa bateria eletronica, com uma camada esparsa por cima ("voz": notas em tempos irregulares) que so
    entra depois da introducao. E o caso dificil para a medicao trecho a trecho: um pedaco sem voz bate IGUAL um
    compasso antes ou depois. Estereo float32; o primeiro ataque cai exatamente na amostra 0.
    """
    rs = np.random.RandomState(semente)
    n = int(round(dur * sr))
    batida = 60.0 / bpm
    comp = 4 * batida
    m = int(round(comp * sr))
    loop = np.zeros(m)
    rl = np.random.RandomState(semente + 1)
    riff = [0, 0, 7, 0, 3, 0, 7, 10]
    for b in range(4):
        tb = b * batida
        i0 = int(round(tb * sr))
        if b % 2 == 0:                                     # bumbo
            k = min(m - i0, int(0.22 * sr))
            tt = np.arange(k) / sr
            loop[i0:i0 + k] += 0.8 * np.sin(2 * np.pi * (48 + 90 * np.exp(-tt * 35)) * tt) * np.exp(-tt * 14)
        else:                                              # caixa
            k = min(m - i0, int(0.16 * sr))
            tt = np.arange(k) / sr
            loop[i0:i0 + k] += 0.35 * rl.randn(k) * np.exp(-tt * 22) + \
                0.2 * np.sin(2 * np.pi * 190 * tt) * np.exp(-tt * 30)
        for h in range(2):                                 # chimbal e baixo em colcheias
            j0 = int(round((tb + h * batida / 2) * sr))
            k = min(m - j0, int(0.04 * sr))
            if k > 0:
                ru = np.diff(np.concatenate([[0], rl.randn(k)]))
                loop[j0:j0 + k] += 0.09 * ru * np.exp(-np.arange(k) / sr * 90)
            f = 55.0 * 2 ** (riff[(2 * b + h) % len(riff)] / 12)
            k = min(m - j0, int(batida / 2 * 0.9 * sr))
            tt = np.arange(k) / sr
            env = np.minimum(1, tt / 0.004) * np.exp(-tt * 6)
            loop[j0:j0 + k] += 0.22 * env * sum(np.sin(2 * np.pi * f * q * tt) / q for q in range(1, 6))
    x = np.tile(loop, int(np.ceil(n / m)) + 1)[:n].copy()
    if vocal:
        tv = intro_compassos * comp
        while tv < dur - 1.0:
            d = rs.uniform(0.15, 0.6)
            f = 330.0 * 2 ** (rs.randint(0, 10) / 12)
            i0 = int(tv * sr)
            k = min(n - i0, int(d * sr))
            tt = np.arange(k) / sr
            env = np.minimum(1, tt / 0.03) * np.minimum(1, (d - tt) / 0.05).clip(0, 1)
            x[i0:i0 + k] += 0.10 * env * np.sin(2 * np.pi * f * tt + 2.0 * np.sin(2 * np.pi * 1.5 * f * tt)
                                                + 0.6 * np.sin(2 * np.pi * 5.0 * tt))
            tv += d + rs.uniform(0.1, 1.8)
    x = np.tanh(1.1 * x) * 0.75
    d = int(0.0006 * sr)
    return np.stack([x, np.concatenate([np.zeros(d), x[:-d]]) * 0.96], axis=1).astype(np.float32)


def deriva_vhs(amp_ms=40.0, semente=1):
    """A velocidade de um VHS variando devagar: deriva(t) em s (tres ondas lentas somadas), para som_de_clipe()."""
    fases = np.random.RandomState(semente).uniform(0, 2 * np.pi, 3)

    def f(t):
        t = np.asarray(t, dtype=np.float64)
        return amp_ms / 1000.0 * (0.6 * np.sin(2 * np.pi * t / 97.0 + fases[0]) +
                                  0.3 * np.sin(2 * np.pi * t / 41.0 + fases[1]) +
                                  0.1 * np.sin(2 * np.pi * t / 17.0 + fases[2]))
    return f


def gravar_wav_estereo(caminho, x, sr):
    with wave.open(caminho, "wb") as w:
        w.setnchannels(x.shape[1] if x.ndim > 1 else 1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def para_8k(x, sr):
    """Mono 8 kHz float32 (como o audio leve de analise), por interpolacao (so para os testes de medicao)."""
    mono = x.mean(axis=1) if x.ndim > 1 else x
    n = int(len(mono) / sr * 8000)
    return np.interp(np.arange(n) / 8000.0 * sr, np.arange(len(mono)), mono).astype(np.float32)


# ---------------------------------------------------------------- MKV com faixas fora do lugar (1.4.1)
def _vint_tamanho(n):
    return bytes([0x01]) + int(n).to_bytes(7, "big")          # tamanho EBML sempre com 8 bytes (simples e valido)


def _el(id_, dados):
    return id_.to_bytes((id_.bit_length() + 7) // 8, "big") + _vint_tamanho(len(dados)) + dados


def _uint(id_, v):
    return _el(id_, int(v).to_bytes(max(1, (int(v).bit_length() + 7) // 8), "big"))


def _float(id_, v):
    import struct
    return _el(id_, struct.pack(">d", float(v)))


def _txt(id_, s):
    return _el(id_, s.encode("utf-8"))


def mkv_mal_intercalado(caminho, faixas, sr=8000, bloco_s=0.1, anexo=None, atrasada=1):
    """
    Escreve, byte a byte, um MKV com faixas de audio PCM em que a faixa `atrasada` (0, 1, ...) esta gravada INTEIRA
    depois das outras (blocos com tempos que voltam para o zero), como os arquivos do defeito dos anexos. O FFmpeg
    nunca grava assim de proposito, entao o arquivo e montado aqui, igual em qualquer versao do FFmpeg.
      faixas: [(audio_float32_mono, idioma, nome, padrao)];  anexo: (nome, mimetype, bytes).
    """
    trilhas = b""
    for k, (_x, idioma, nome, padrao) in enumerate(faixas, 1):
        trilhas += _el(0xAE, _uint(0xD7, k) + _uint(0x73C5, 1000 + k) + _uint(0x83, 2) + _uint(0x9C, 0) +
                       _uint(0x88, 1 if padrao else 0) + _txt(0x22B59C, idioma) + _txt(0x536E, nome) +
                       _txt(0x86, "A_PCM/INT/LIT") +
                       _el(0xE1, _float(0xB5, sr) + _uint(0x9F, 1) + _uint(0x6264, 16)))
    dur = max(len(f[0]) for f in faixas) / sr
    info = _el(0x1549A966, _uint(0x2AD7B1, 1000000) + _txt(0x4D80, "teste") + _txt(0x5741, "teste") +
               _float(0x4489, dur * 1000.0))
    corpo = info + _el(0x1654AE6B, trilhas)
    if anexo:
        corpo += _el(0x1941A469, _el(0x61A7, _txt(0x466E, anexo[0]) + _txt(0x4660, anexo[1]) +
                                     _el(0x465C, anexo[2]) + _uint(0x46AE, 4242)))
    n_bloco = int(round(bloco_s * sr))

    def clusters(indices):
        saida = b""
        for c0 in range(0, int(np.ceil(dur)), 1):                   # um cluster por segundo
            blocos = b""
            for i0 in range(c0 * sr, min((c0 + 1) * sr, int(round(dur * sr))), n_bloco):
                for k in indices:
                    x = faixas[k][0]
                    if i0 >= len(x):
                        continue
                    pcm = (np.clip(x[i0:i0 + n_bloco], -1, 1) * 32767).astype("<i2").tobytes()
                    rel = int(round((i0 - c0 * sr) * 1000.0 / sr))
                    blocos += _el(0xA3, bytes([0x80 | (k + 1)]) + rel.to_bytes(2, "big", signed=True) + b"\x80" +
                                  pcm)
            if blocos:
                saida += _el(0x1F43B675, _uint(0xE7, c0 * 1000) + blocos)
        return saida

    corpo += clusters([k for k in range(len(faixas)) if k != atrasada])     # atrasada=None: tudo lado a lado
    if atrasada is not None:
        corpo += clusters([atrasada])
    cabecalho = _el(0x1A45DFA3, _uint(0x4286, 1) + _uint(0x42F7, 1) + _uint(0x42F2, 4) + _uint(0x42F3, 8) +
                    _txt(0x4282, "matroska") + _uint(0x4287, 4) + _uint(0x4285, 2))
    with open(caminho, "wb") as f:
        f.write(cabecalho + _el(0x18538067, corpo))
    return caminho


# ---------------------------------------------------------------- camadas (1.6.3)
def fala_sintetica(dur, sr=44100, semente=5, f0=(120.0, 210.0)):
    """
    Uma "fala" sintetica (1.6.3): voz com tom que sobe e desce (pulsos glotais -> harmonicos), vogais diferentes a
    cada silaba (tres formantes), silabas de 120 a 300 ms e pausas entre palavras. Mono float64, pico ~0,5.
    """
    rs = np.random.RandomState(semente)
    n = int(round(dur * sr))
    t = np.arange(n) / sr
    tom = f0[0] + (f0[1] - f0[0]) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.6 * t + rs.uniform(0, 6)))
    tom *= 1.0 + 0.04 * np.sin(2 * np.pi * 5.5 * t)
    fase = 2 * np.pi * np.cumsum(tom) / sr
    vogais = [(730, 1090, 2440), (270, 2290, 3010), (300, 870, 2240), (530, 1840, 2480), (570, 840, 2410)]
    env = np.zeros(n)
    F = np.zeros((n, 3))
    tt = 0.05
    while tt < dur - 0.1:
        d = rs.uniform(0.12, 0.3)
        i0, i1 = int(tt * sr), min(n, int((tt + d) * sr))
        k = i1 - i0
        env[i0:i1] = np.sin(np.pi * np.arange(k) / k) ** 0.6
        F[i0:i1] = vogais[rs.randint(len(vogais))]
        tt += d + (rs.uniform(0.25, 0.6) if rs.rand() < 0.3 else rs.uniform(0.02, 0.08))
    y = np.zeros(n)
    for h in range(1, 30):
        fh = h * tom
        a = sum(np.exp(-0.5 * ((fh - F[:, j]) / (60.0 + 40.0 * j)) ** 2) / (1 + j) for j in range(3)) + 0.02
        a = np.where(fh < 0.45 * sr, a / h ** 0.3, 0.0)
        y += a * np.sin(h * fase)
    y *= env
    return 0.5 * y / (np.abs(y).max() + 1e-12)
