# SPDX-License-Identifier: MIT
"""
1.6: ALINHAMENTO GUIADO POR REFERENCIA (EternalDub_alinhamento), so com numpy e sinais sinteticos.

O som do clipe (ruim) e so o guia; a master e o que vai para o arquivo. O que se confere aqui:
  * musica em LOOP (bateria eletronica, baixo sequenciado) num clipe de VHS NAO vira "cortes diferentes" (o defeito
    da 1.5 que deixava a musica fora de sincronia e com pedacos faltando);
  * corte de EDICAO de verdade (o clipe pula, repete ou pausa a musica): achado no lugar certo, com o tamanho certo,
    e so com prova dos dois lados;
  * DEFEITO de fita (mudez, estatica, drop-out, fala por cima): nunca vira corte; a master segue inteira;
  * quadros perdidos na captura (saltos de dezenas de ms) viram micro-cortes;
  * a velocidade medida como 1 e EXATAMENTE 1 (a master entra sem ser reamostrada);
  * a conferencia final (conferir_sincronia) acusa uma musica fora do lugar e nao acusa uma no lugar.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

import sinais
import EternalDub_alinhamento as al
import EternalDub_musica as musica

SR_M, SR_C = 44100, 48000


def clipe8(mus, inicio, dur, **kw):
    """O som de clipe de `mus` (sinais.som_de_clipe), ja como o audio leve de analise (mono, 8 kHz)."""
    return sinais.para_8k(sinais.som_de_clipe(mus, SR_M, inicio, dur, sr=SR_C, **kw), SR_C)


def trecho(mus, a, b):
    return mus[int(a * SR_M):int(b * SR_M)]


def tempo_no_clipe(t_musica, inicio, velocidade=1.0, deriva=None):
    """Em que tempo do clipe toca o instante `t_musica` da musica (o inverso de sinais.som_de_clipe)."""
    t = inicio + t_musica / velocidade
    for _ in range(6):
        t = inicio + t_musica / velocidade - (float(deriva(t)) if deriva is not None else 0.0)
    return t


class TestMusicaEmLoop(unittest.TestCase):
    """O caso relatado: musica repetitiva num clipe de fita. Nada de cortes; sincronia de fracao de milissegundo."""

    def conferir(self, mus, **kw):
        ini, vel, deriva = 2.5, kw.pop("velocidade", 1.0), kw.pop("deriva", None)
        dur = len(mus) / SR_M
        a = clipe8(mus, ini, dur + 6.0, velocidade=vel, deriva=deriva, ruido_db=-38.0, wow_ms=0.5, **kw)
        b = sinais.para_8k(mus, SR_M)
        res = al.alinhar(a, b)
        self.assertIn(res["status"], ("OK", "DERIVA", "VELOCIDADE"), res["status"])
        self.assertEqual(res["cortes"], [])
        self.assertEqual(len(res["pedacos"]), 1)
        self.assertTrue(res["forma_de_onda"])
        self.assertEqual(res["confianca"], "ALTA")
        self.assertGreater(res["cobertura"], 0.95)
        self.assertLess(res["resto_ms"], 1.5)
        # a master colocada pelo resultado (velocidade + curva da fita) fica no lugar do comeco ao fim
        fita = al.medir_fita(a, b, res["pedacos"], res["atempo"])
        self.assertTrue(fita["ok"], fita)
        atrasos, inis, fins = al._trilhas_dos_pedacos(res["pedacos"], res["atempo"])
        curva = musica.CurvaFita(fita["curva"]) if fita["curva"] else None
        m, _ = al._colocar(b, [x - fita["ajuste_s"] for x in atrasos], inis, fins, len(a), al.SR, res["atempo"],
                           curva)                             # (o desvio tipico da curva vai para o atraso)
        c = al.conferir_sincronia(a, m)
        self.assertTrue(c["ok"])
        self.assertEqual(c["fora"], [])
        self.assertLess(max(abs(c["min_ms"]), abs(c["max_ms"])), 2.5, c)
        return res

    def test_loop_com_fita_e_velocidade(self):
        for bpm, semente, intro in ((150.0, 2, 12), (132.0, 4, 14)):
            with self.subTest(bpm=bpm):
                mus = sinais.loop_repetitivo(110.0, SR_M, bpm=bpm, semente=semente, intro_compassos=intro)
                res = self.conferir(mus, velocidade=1.0008, deriva=sinais.deriva_vhs(40.0, 1))
                # (a reta e a curva dividem a deriva entre si: a velocidade sai com a tendencia da curva junto)
                self.assertLess(abs(res["r"] * res["extra_r"] * 1.0008 - 1.0), 6e-4)

    def test_loop_sem_voz_nenhuma(self):
        """So a bateria e o baixo, identicos do comeco ao fim: so as pontas dizem onde a musica esta."""
        mus = sinais.loop_repetitivo(90.0, SR_M, bpm=150.0, semente=5, vocal=False)
        res = self.conferir(mus, deriva=sinais.deriva_vhs(20.0, 8))
        self.assertLess(abs(res["atraso"] - 2.5), 0.03)


class TestCortesDeEdicao(unittest.TestCase):
    """O clipe e outra EDICAO da musica: a master e cortada onde o clipe foi cortado, e so ali."""

    @classmethod
    def setUpClass(cls):
        cls.mus = sinais.musica(120.0, SR_M, semente=3)
        cls.b = sinais.para_8k(cls.mus, SR_M)

    def test_o_clipe_pula_um_pedaco(self):
        ed = np.concatenate([trecho(self.mus, 0, 50), trecho(self.mus, 58, 120)])       # sem 50-58 s da master
        for nome, kw in (("digital", {}),
                         ("fita", dict(velocidade=1.0008, deriva=sinais.deriva_vhs(30.0, 2), ruido_db=-38.0))):
            with self.subTest(clipe=nome):
                res = al.alinhar(clipe8(ed, 3.0, 118.0, **kw), self.b)
                self.assertEqual(res["status"], "CORTES")
                self.assertEqual(len(res["cortes"]), 1, res["cortes"])
                c = res["cortes"][0]
                onde = tempo_no_clipe(50.0, 3.0, kw.get("velocidade", 1.0), kw.get("deriva"))
                self.assertEqual(c["tipo"], "corte")
                self.assertLess(abs(c["t"] - onde), 0.03, (c["t"], onde))
                self.assertLess(abs(c["salto_s"] - 8.0), 0.005, c["salto_s"])
                self.assertLess(c["silencio_s"], 0.01)
                self.assertGreater(min(c["ganho_antes"], c["ganho_depois"]), al.GANHO_MIN)   # prova dos dois lados
                self.assertEqual(len(res["pedacos"]), 2)
                p1, p2 = res["pedacos"]
                self.assertLess(abs(p1[1] - p2[0]), 1e-9)                    # emendados: sem buraco no clipe
                self.assertLess(abs(p1[2]), 0.02)                            # o primeiro comeca no comeco da master
                # o segundo pedaco comeca 8 s depois de onde o primeiro parou, na master
                parou = p1[2] + (p1[1] - p1[0]) * res["atempo"]
                self.assertLess(abs((p2[2] - parou) - 8.0), 0.03)
                if nome == "digital":                                        # sem fita: velocidade exatamente 1
                    self.assertEqual((res["r"], res["extra_r"], res["atempo"]), (1.0, 1.0, 1.0))

    def test_o_clipe_repete_um_pedaco(self):
        ed = np.concatenate([trecho(self.mus, 0, 50), trecho(self.mus, 30, 120)])       # volta 20 s e segue
        d = sinais.deriva_vhs(30.0, 3)
        res = al.alinhar(clipe8(ed, 3.0, 146.0, deriva=d, ruido_db=-38.0), self.b)
        self.assertEqual(len(res["cortes"]), 1, res["cortes"])
        c = res["cortes"][0]
        self.assertLess(abs(c["t"] - tempo_no_clipe(50.0, 3.0, 1.0, d)), 0.03)
        self.assertLess(abs(c["salto_s"] + 20.0), 0.005, c["salto_s"])        # negativo: a master volta
        self.assertEqual(c["tipo"], "corte")

    def test_dois_cortes(self):
        ed = np.concatenate([trecho(self.mus, 10, 40), trecho(self.mus, 55, 80), trecho(self.mus, 95, 120)])
        res = al.alinhar(clipe8(ed, 1.0, 84.0, velocidade=0.9992, deriva=sinais.deriva_vhs(25.0, 4)), self.b)
        self.assertEqual([round(c["salto_s"], 2) for c in res["cortes"]], [15.0, 15.0])
        self.assertEqual(len(res["pedacos"]), 3)
        # a musica entra no clipe em 1,0 s, ja nos 10 s da master. (O pedaco e esticado ate o comeco do video; o que
        # toca antes de 1,0 s e decidido depois, pela medida das pontas: aqui, o clipe corta a musica no comeco.)
        ini_clipe, _fim, ini_master = res["pedacos"][0]
        self.assertLess(abs(ini_master + (1.0 - ini_clipe) * res["atempo"] - 10.0), 0.03)

    def test_o_clipe_para_a_musica(self):
        """Uma cena falada no meio do clipe: a musica para 4 s e continua de onde parou (entra silencio, nada sai)."""
        y = sinais.som_de_clipe(self.mus, SR_M, 3.0, 130.0, sr=SR_C, ruido_db=-38.0)
        n0 = int(63.0 * SR_C)
        meio = 0.003 * np.random.RandomState(2).randn(4 * SR_C).astype(np.float32)
        res = al.alinhar(sinais.para_8k(np.concatenate([y[:n0], meio, y[n0:]]), SR_C), self.b)
        self.assertEqual(len(res["cortes"]), 1, res["cortes"])
        c = res["cortes"][0]
        self.assertEqual(c["tipo"], "pausa")
        self.assertLess(abs(c["t"] - 63.0), 0.05)
        self.assertLess(abs(c["silencio_s"] - 4.0), 0.02)
        self.assertLess(abs(c["salto_s"]), 0.005)                             # nenhuma amostra da master se perde
        p1, p2 = res["pedacos"]
        self.assertLess(abs((p2[0] - p1[1]) - 4.0), 0.02)

    def test_quadros_perdidos_na_captura(self):
        y = sinais.som_de_clipe(self.mus, SR_M, 3.0, 126.0, sr=SR_C, ruido_db=-38.0, deriva=sinais.deriva_vhs(20.0, 7))
        c1, c2 = int(50 * SR_C), int(90 * SR_C)
        y = np.concatenate([y[:c1], y[c1 + int(0.0667 * SR_C):c2], y[c2 + int(0.0334 * SR_C):]])
        res = al.alinhar(sinais.para_8k(y, SR_C), self.b)
        self.assertEqual([c["tipo"] for c in res["cortes"]], ["micro", "micro"])
        self.assertLess(abs(res["cortes"][0]["salto_s"] - 0.0667), 0.004)
        self.assertLess(abs(res["cortes"][1]["salto_s"] - 0.0334), 0.004)
        self.assertLess(abs(res["cortes"][0]["t"] - 50.0), 0.25)

    def test_corte_numa_musica_em_loop(self):
        """Tirar 8 compassos de um loop: o salto sai exato (o ponto pode cair em qualquer lugar entre duas "vozes")."""
        loop = sinais.loop_repetitivo(160.0, SR_M, bpm=132.0, semente=6, intro_compassos=12)
        comp = 240.0 / 132.0
        ed = np.concatenate([trecho(loop, 0, 40 * comp), trecho(loop, 48 * comp, 160)])
        res = al.alinhar(clipe8(ed, 2.0, 150.0, deriva=sinais.deriva_vhs(30.0, 10), velocidade=1.0005),
                         sinais.para_8k(loop, SR_M))
        self.assertEqual(len(res["cortes"]), 1, res["cortes"])
        self.assertLess(abs(res["cortes"][0]["salto_s"] - 8 * comp), 0.01)
        self.assertLess(abs(res["cortes"][0]["t"] - tempo_no_clipe(40 * comp, 2.0, 1.0005)), 2.0)


class TestDefeitosDeFita(unittest.TestCase):
    """Mudez, estatica, drop-out e fala por cima NAO sao cortes: a master segue inteira por baixo."""

    @classmethod
    def setUpClass(cls):
        cls.mus = sinais.musica(120.0, SR_M, semente=3)
        cls.b = sinais.para_8k(cls.mus, SR_M)

    def test_mudez_estatica_e_fala(self):
        y = sinais.som_de_clipe(self.mus, SR_M, 3.0, 126.0, sr=SR_C, deriva=sinais.deriva_vhs(30.0, 5), ruido_db=-38.0)
        rs = np.random.RandomState(1)
        y[int(30 * SR_C):int(31.5 * SR_C)] = 0.0                              # mudez de 1,5 s
        y[int(60 * SR_C):int(61.0 * SR_C)] = 0.3 * rs.randn(SR_C)             # estatica de 1 s
        for t0 in np.arange(90.0, 94.0, 0.55):                                # fala por cima, 4 s
            i0, m = int(t0 * SR_C), int(0.35 * SR_C)
            r = rs.randn(m)
            fr = np.fft.rfftfreq(m, 1 / SR_C)
            r = np.fft.irfft(np.fft.rfft(r) * np.exp(-((fr - 700) / 400) ** 2), m)
            y[i0:i0 + m] += 0.6 * r / np.abs(r).max() * np.hanning(m)
        res = al.alinhar(sinais.para_8k(y, SR_C), self.b)
        self.assertNotEqual(res["status"], "CORTES")
        self.assertEqual(res["cortes"], [])
        self.assertEqual(len(res["pedacos"]), 1)                              # a master inteira, sem emenda nenhuma
        self.assertLess(abs(res["atraso"] - 3.0), 0.03)
        tipos = {(round(d["ini"]), d["tipo"]) for d in res["defeitos"]}
        self.assertIn((30, "mudez"), tipos, res["defeitos"])
        self.assertIn((60, "ruido"), tipos, res["defeitos"])
        self.assertGreater(res["cobertura"], 0.9)

    def test_drop_out_longo_e_estalos(self):
        y = sinais.som_de_clipe(self.mus, SR_M, 3.0, 126.0, sr=SR_C, deriva=sinais.deriva_vhs(30.0, 6), ruido_db=-38.0)
        rs = np.random.RandomState(4)
        y[int(40 * SR_C):int(45 * SR_C)] = 0.02 * rs.randn(5 * SR_C)          # 5 s sem a musica
        for t0 in np.arange(70.0, 100.0, 3.1):                                # 10 estalos de 0,25 s
            y[int(t0 * SR_C):int((t0 + 0.25) * SR_C)] = 0.5 * rs.randn(int(0.25 * SR_C))
        res = al.alinhar(sinais.para_8k(y, SR_C), self.b)
        self.assertEqual(res["cortes"], [])
        self.assertEqual(len(res["pedacos"]), 1)
        longo = [d for d in res["defeitos"] if d["fim"] - d["ini"] > 4.0]
        self.assertEqual(len(longo), 1, res["defeitos"])
        self.assertLess(abs(longo[0]["ini"] - 40.0), 0.3)
        self.assertLess(abs(longo[0]["fim"] - 45.0), 0.3)

    def test_outra_musica_nao_bate(self):
        outra = sinais.musica(120.0, SR_M, bpm=97.0, semente=21)
        res = al.alinhar(clipe8(outra, 3.0, 126.0), self.b)
        self.assertEqual((res["status"], res["confianca"]), ("BAIXA_CONFIANCA", "BAIXA"))
        self.assertEqual(res["pedacos"], [])

    def test_polaridade_invertida(self):
        res = al.alinhar(-clipe8(self.mus, 3.0, 126.0, deriva=sinais.deriva_vhs(30.0, 9)), self.b)
        self.assertEqual(res["polaridade"], -1.0)
        self.assertEqual(res["cortes"], [])
        self.assertLess(abs(res["atraso"] - 3.0), 0.03)


class TestVelocidade(unittest.TestCase):
    def test_velocidade_um_e_exatamente_um(self):
        """
        Um clipe digital (sem fita): a velocidade tem de sair EXATAMENTE 1, para a master entrar sem ser reamostrada
        (copia de amostras). Este sinal faz a busca global partir do candidato errado (0,998): a medida pela forma
        de onda desfaz o engano e a velocidade volta para 1 redondo.
        """
        sr = al.SR
        rng = np.random.default_rng(7)
        n = 40 * sr
        env = np.repeat(rng.uniform(0.05, 1.0, 400), n // 400)                # "notas" de 100 ms, sem repeticao
        nota = np.repeat(rng.choice([220.0, 277.2, 329.6, 440.0, 554.4, 659.3], 400), n // 400)
        fase = 2 * np.pi * np.cumsum(nota) / sr
        mus = (env * (np.sin(fase) + 0.5 * np.sin(2.01 * fase)) + 0.02 * rng.standard_normal(n)).astype(np.float32)
        clipe = np.concatenate([np.zeros(int(1.25 * sr), np.float32), mus[5 * sr:]])
        clipe = clipe + 0.05 * rng.standard_normal(len(clipe)).astype(np.float32)
        res = al.alinhar(clipe, mus, sr)
        self.assertEqual(res["status"], "OK")
        self.assertEqual((res["r"], res["extra_r"], res["atempo"]), (1.0, 1.0, 1.0))
        self.assertEqual(res["escolhido"]["r"], 1.0)
        self.assertLess(abs(res["atraso"] + 3.75), 0.0005)                    # meio milissegundo
        self.assertEqual(al._velocidade_redonda(1.0 + 1e-6, 0.998, 200.0, 0.003), 1.0)      # 0,2 ms em 200 s: e 1
        self.assertEqual(al._velocidade_redonda(0.99801, 0.998, 200.0, 0.003), 0.998)       # o candidato
        self.assertIsNone(al._velocidade_redonda(1.0 + 1e-4, 1.0, 200.0, 0.003))            # 20 ms: e de verdade

    def test_velocidades_de_fita_e_de_quadros(self):
        mus = sinais.musica(60.0)
        b = sinais.para_8k(mus, SR_M)
        for vel, ini in ((0.999, 3.0), (1.001, -2.5), (25 / 24, 2.0)):
            with self.subTest(velocidade=vel):
                y = sinais.som_de_clipe(mus, SR_M, ini, 66.0, sr=8000, velocidade=vel)
                res = al.alinhar(y, b)
                self.assertIn(res["status"], ("VELOCIDADE", "DERIVA"))
                self.assertLess(abs(res["atraso"] - ini), 0.002)
                self.assertLess(abs(res["r"] * res["extra_r"] * vel - 1.0), 3e-5)
                self.assertAlmostEqual(res["atempo"], 1.0 / (res["r"] * res["extra_r"]), places=12)


class TestConferenciaFinal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mus = sinais.musica(60.0)
        cls.b = sinais.para_8k(cls.mus, SR_M)
        cls.a = sinais.som_de_clipe(cls.mus, SR_M, 2.0, 64.0, sr=8000)

    def no_lugar(self, atraso=2.0):
        return al._colocar_trilha(self.b, len(self.a), al.SR, atraso, 1.0)[0]

    def test_musica_no_lugar(self):
        c = al.conferir_sincronia(self.a, self.no_lugar())
        self.assertTrue(c["ok"])
        self.assertGreater(c["n"], 40)
        self.assertEqual(c["fora"], [])
        self.assertLess(abs(c["mediana_ms"]), 0.5)
        self.assertLess(max(abs(c["min_ms"]), abs(c["max_ms"])), 1.5)

    def test_musica_fora_do_lugar_e_acusada(self):
        m = self.no_lugar()
        k = int(30 * al.SR)
        m[k:] = self.no_lugar(2.012)[k:]                                      # 12 ms atrasada dos 30 s em diante
        c = al.conferir_sincronia(self.a, m)
        self.assertTrue(c["ok"])
        self.assertTrue(c["fora"])
        self.assertGreater(min(t for t, _ in c["fora"]), 27.0)                # so depois dos 30 s
        self.assertLess(abs(np.median([ms for _, ms in c["fora"]]) - 12.0), 1.5)

    def test_sem_a_musica_nao_mede(self):
        ruido = 0.1 * np.random.RandomState(3).randn(len(self.a)).astype(np.float32)
        c = al.conferir_sincronia(ruido, self.no_lugar())
        self.assertFalse(c["ok"])
        self.assertEqual(c["fora"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
