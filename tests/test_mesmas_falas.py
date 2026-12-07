# SPDX-License-Identifier: MIT
"""
1.6.7: a sugestao do BusterD (1.6.6) "mesmo idioma, mesmas falas, musica trocada". A deteccao usa de 100 a 3800 Hz,
entao as falas contam: uma dublagem com as MESMAS falas do filme e outra musica por cima (mais alta que as vozes,
outro andamento, som de VHS), atrasada e 0,1% mais lenta, tem de ser achada pela analise rapida. Sem opcao nova.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sinais                       # noqa: E402

try:
    import EternalDub_core as core
    TEM_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
except Exception:                   # pragma: no cover
    TEM_FFMPEG = False

SR = 16000
DUR = 480.0                         # 8 min: a analise rapida le trechos espalhados (acima de 4 min)
ATRASO, VEL = 1.234, 0.999          # a dublagem toca 1,234 s depois e 0,1% mais lenta


def _rms(x):
    return float(np.sqrt(np.mean(x ** 2)))


def _dialogo(dur, rs):
    """Duas vozes sinteticas se alternando, com pausas (umas 60% do tempo com fala)."""
    n = int(dur * SR)
    a = sinais.fala_sintetica(dur, sr=SR, semente=5, f0=(110.0, 180.0))
    b = sinais.fala_sintetica(dur, sr=SR, semente=8, f0=(190.0, 280.0))
    y, t, quem = np.zeros(n), 0.0, 0
    while t < dur - 1:
        d = rs.uniform(2.0, 6.0)
        i0, i1 = int(t * SR), min(n, int((t + d) * SR))
        y[i0:i1] += (a if quem == 0 else b)[i0:i1]
        quem ^= 1
        t += d + rs.uniform(0.5, 3.0)
    return y


def _flac(caminho, x):
    wav = caminho[:-5] + ".wav"
    sinais.gravar_wav(wav, np.clip(x, -1, 1), SR)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", "flac", caminho], check=True,
                   stdin=subprocess.DEVNULL)
    os.remove(wav)
    return caminho


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestMesmasFalasMusicaTrocada(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_mesmas_falas_")
        rs = np.random.RandomState(1)
        v = _dialogo(DUR, rs)
        cls.voz = _rms(v[np.abs(v) > 1e-4])
        m = sinais.musica(DUR, sr=SR, semente=3).mean(axis=1)
        filme = v + m / _rms(m) * cls.voz * 10 ** (-10 / 20.0)          # a musica do filme 10 dB abaixo das vozes
        filme *= 0.3 / np.abs(filme).max()
        audio = _flac(os.path.join(p, "filme_audio.flac"), filme)
        cls.filme = os.path.join(p, "filme.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=black:s=64x48:r=24:d=%.3f" % DUR, "-i", audio, "-map", "0:v", "-map", "1:a",
                        "-c:v", "mpeg4", "-q:v", "8", "-c:a", "copy", "-shortest", cls.filme], check=True,
                       stdin=subprocess.DEVNULL)
        n = int((DUR + 3) * SR)
        tc = np.arange(n) / SR
        pos = (tc - ATRASO) * VEL
        ok = (pos >= 0) & (pos < DUR - 0.01)
        cls.v_dub = np.zeros(n)
        cls.v_dub[ok] = np.interp(pos[ok] * SR, np.arange(len(v)), v)
        cls.outra = sinais.musica(DUR + 5, sr=SR, bpm=97.0, semente=17).mean(axis=1)[int(0.37 * SR):][:n]
        cls.rs = rs

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def dublagem(self, db):
        """As mesmas falas, com a outra musica `db` dB acima das vozes, sem agudos e com chiado (VHS)."""
        n = len(self.v_dub)
        d = self.v_dub + self.outra / _rms(self.outra) * self.voz * 10 ** (db / 20.0)
        f = np.fft.rfftfreq(n, 1 / SR)
        d = np.fft.irfft(np.fft.rfft(d) / np.sqrt(1 + (f / 5000.0) ** 6), n)
        d += _rms(d) * 10 ** (-35 / 20.0) * self.rs.randn(n)
        d *= 0.3 / np.abs(d).max()
        return _flac(os.path.join(self.pasta, "dub_%d.flac" % db), d)

    def test_analise_rapida_acha_pelas_falas(self):
        for db in (6, 12):
            with self.subTest(musica_acima_das_vozes_db=db):
                r = core.detectar(self.filme, 0, self.dublagem(db), 0, fluxo_da_faixa="dublagem")
                self.assertIn(r["status"], ("OK", "VELOCIDADE", "DERIVA"), r)
                self.assertLessEqual(abs(r["atraso_ms"] + ATRASO * 1000), 2, r)
                self.assertAlmostEqual(r["atempo"], 1 / VEL, delta=0.0002)


if __name__ == "__main__":
    unittest.main()
