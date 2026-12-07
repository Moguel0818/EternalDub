# SPDX-License-Identifier: MIT
"""
1.6.8: as emendas grandes conferidas pela IMAGEM (EternalDub_video). Um filme sintetico (24 quadros/s, uma "cena"
diferente a cada 2 s, que anda devagar) e a fonte da dublagem: 30 quadros/s, com tarjas pretas, um pouco mais clara,
e 10 s cortados (de 25 s a 35 s do filme), no video e no som. Pelo som, o mapa ja acha o corte; aqui o ponto vem da
imagem, no quadro, mesmo partindo de um ponto errado por mais de 1 s.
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

import EternalDub_core as core      # noqa: E402
import EternalDub_video as video    # noqa: E402
import sinais                       # noqa: E402

SR = sinais.SR
CORTE = (25.0, 35.0)


def cena(k):
    rs = np.random.RandomState(100 + k)
    return np.kron(rs.randint(20, 235, (6, 8)).astype(np.float32), np.ones((8, 8), np.float32))


def conteudo(t):
    """A imagem do filme no tempo t (s)."""
    return np.roll(cena(int(t // 2.0)), int((t % 2.0) * 8), axis=1)


def gravar(caminho, quadros, fps, som):
    wav = caminho + ".wav"
    sinais.gravar_wav(wav, som)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "64x48",
                          "-r", str(fps), "-i", "pipe:0", "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "ffv1",
                          *sinais.FLAC_EXATO, "-shortest", caminho], stdin=subprocess.PIPE)
    for q in quadros:
        p.stdin.write(np.clip(q, 0, 255).astype(np.uint8).tobytes())
    p.stdin.close()
    assert p.wait() == 0


class TestDividir(unittest.TestCase):
    def test_sem_material_so_da_dublagem(self):
        sA = np.r_[np.full(40, 0.97), np.zeros(30)]
        sB = np.r_[np.zeros(40), np.full(30, 0.95)]
        self.assertEqual(video.dividir(sA, sB), (40, 40))

    def test_com_material_so_da_dublagem(self):
        sA = np.r_[np.full(40, 0.97), np.full(12, 0.1), np.zeros(30)]
        sB = np.r_[np.zeros(52), np.full(30, 0.95)]
        self.assertEqual(video.dividir(sA, sB), (40, 52))

    def test_miniatura_ignora_tarjas_e_brilho(self):
        q = conteudo(3.3)
        com_tarja = np.zeros((48, 64), np.float32)
        linhas, colunas = np.linspace(0, 47, 36).astype(int), np.linspace(0, 63, 48).astype(int)
        com_tarja[6:42, 8:56] = q[linhas][:, colunas] + 12                              # menor, com tarjas e +clara
        a, b = video.miniaturas(np.stack([q])), video.miniaturas(np.stack([com_tarja]))
        self.assertGreater(float((a * b).sum()), 0.9)


@unittest.skipUnless(shutil.which("ffmpeg"), "precisa do FFmpeg")
class TestEmendaPelaImagem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_video_")
        cls.ferr = core.achar_ferramentas()
        cls.ferr.aplicar()
        som = sinais.tons(60.0, base=320.0, passo=27.0, semente=9)
        cls.filme = os.path.join(p, "filme.mkv")
        gravar(cls.filme, [conteudo(i / 24.0) for i in range(60 * 24)], 24, som)
        corte = CORTE[1] - CORTE[0]

        def da_dublagem(u):                         # a fonte da dublagem: tarjas, mais clara, 10 s a menos
            c = u if u < CORTE[0] else u + corte
            q = np.zeros((48, 64), np.float32)
            linhas, colunas = np.linspace(0, 47, 40).astype(int), np.linspace(0, 63, 52).astype(int)
            q[4:44, 6:58] = conteudo(c)[linhas][:, colunas] + 10              # menor, com tarjas, mais clara
            return q
        cls.dub = os.path.join(p, "dub.mkv")
        som_dub = np.concatenate([som[:int(CORTE[0] * SR)], som[int(CORTE[1] * SR):]])
        gravar(cls.dub, [da_dublagem(j / 30.0) for j in range(50 * 30)], 30, som_dub)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def test_quadros_no_tempo_da_analise(self):
        t, q = video.ler_quadros(self.ferr.ffmpeg, self.filme, 0, 10.0, 1.0)
        self.assertGreaterEqual(len(t), 23)
        self.assertLess(abs(t[0] - 10.0), 1e-3)
        m = video.miniaturas(q[:1])
        self.assertGreater(float((m * video.miniaturas(conteudo(t[0])[None])).sum()), 0.99)

    def test_ponto_errado_e_corrigido_pela_imagem(self):
        errado = [[0.0, 26.3, 0.0], [36.3, 60.0, 26.3]]          # o som teria posto a emenda 1,3 s depois
        novos, rel = video.refinar_pedacos(self.ferr.ffmpeg, self.filme, self.dub, errado, 1.0)
        self.assertTrue(rel[0]["ok"], rel)
        self.assertLess(abs(novos[0][1] - CORTE[0]), 0.05, novos)          # no quadro (24 e 30 quadros/s)
        self.assertLess(abs(novos[1][0] - CORTE[1]), 0.05, novos)
        self.assertLess(abs((novos[1][0] - novos[1][2]) - (CORTE[1] - CORTE[0])), 1e-6)   # o atraso nao muda
        self.assertLess(rel[0]["y_s"], 0.1)

    def test_sem_prova_fica_como_estava(self):
        # um atraso errado do trecho de depois: nada combina na imagem
        errado = [[0.0, 26.3, 0.0], [31.3, 60.0, 26.3]]
        novos, rel = video.refinar_pedacos(self.ferr.ffmpeg, self.filme, self.dub, errado, 1.0)
        self.assertFalse(rel[0]["ok"])
        self.assertEqual(novos, errado)

    def test_mapa_usa_a_imagem(self):
        m = core.mapear(self.filme, 0, self.dub, 0, 1.0, 0, None)
        self.assertEqual(len(m["pedacos"]), 2, m["pedacos"])
        self.assertTrue(m["video"] and m["video"][0]["ok"], m["video"])
        self.assertLess(abs(m["pedacos"][0][1] - CORTE[0]), 0.05, m["pedacos"])
        self.assertLess(abs(m["pedacos"][1][0] - CORTE[1]), 0.05, m["pedacos"])


if __name__ == "__main__":
    unittest.main()
