# SPDX-License-Identifier: MIT
"""
1.6.3: CAMADAS. Falas e sons do clipe que a master nao tem, por cima da master (EternalDub_camadas, a montagem em
EternalDub_master e a pergunta na janela).

O caso relatado: "Johnny Love" (Metro), uma cena do filme Rock Estrela. Antes de cantar, a atriz fala por uns 7 s
por cima da introducao (e o mixador do filme abaixou a musica uns 12 dB para isso). O FLAC do CD nao tem a fala: com
a master no lugar do som do clipe, a fala sumia. Aqui:
  * a fala e achada (e so ela: musica abaixada, EQ diferente, chiado e um clipe igual a master nao viram "fala");
  * a fala e separada do som do clipe (sem a musica e o chiado dele) e posta por cima da master, com a master
    abaixada pela curva medida no clipe; fora dos trechos escolhidos o arquivo continua copia exata da master;
  * a soma nunca passa do volume maximo (so a fala desce);
  * as escolhas valem de novo quando a sincronia muda (os trechos sao achados de novo e herdam a escolha);
  * pela janela: gerar pergunta uma vez, o arquivo sai com a camada, e gerar de novo nao pergunta outra vez.
"""
import json
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import sinais
import EternalDub_camadas as cam
import EternalDub_core as core
import EternalDub_master as master

from test_videoclipe import Caso, TEM_FFMPEG, TEM_QT, SR_M, SR_C

if TEM_QT:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox


def abaixar(n, sr, t0, t1, db, rampa=1.0):
    """Ganho de uma musica abaixada `db` de t0 a t1 (rampas de `rampa` s), como o fader de um mixador."""
    t = np.arange(n) / sr
    k = np.clip(np.minimum((t - (t0 - rampa)) / rampa, ((t1 + rampa) - t) / rampa), 0.0, 1.0)
    return 10.0 ** (db / 20.0 * k)


def onde_ha_fala(fala, sr):
    """(primeiro, ultimo) instante em que a fala tem som."""
    k = np.nonzero(np.abs(fala) > 1e-3)[0]
    return k[0] / float(sr), k[-1] / float(sr)


def clipe_com_fala(mus, sr, fala_em=(10.0, 16.0), abaixa=(7.5, 18.5, -12.0), eq=6000.0, ganho=0.6, ruido_db=-55.0,
                   com_fala=True, semente=1):
    """O som de um clipe: a musica com outro EQ e outro volume, abaixada num trecho, a fala por cima e chiado."""
    m = mus.mean(1).astype(np.float64) if mus.ndim > 1 else mus.astype(np.float64)
    n = len(m)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    y = np.fft.irfft(np.fft.rfft(m) / np.sqrt(1 + (f / eq) ** 4) * ganho, n)
    if abaixa:
        y *= abaixar(n, sr, *abaixa)
    fala = np.zeros(n)
    if com_fala:
        x = sinais.fala_sintetica(fala_em[1] - fala_em[0], sr, semente=semente + 4)
        i0 = int(fala_em[0] * sr)
        fala[i0:i0 + len(x)] = 0.5 * x[:n - i0]
    return y + fala + 10 ** (ruido_db / 20) * np.random.RandomState(semente).randn(n), fala


class TestAchar(unittest.TestCase):
    """procurar(): o que o clipe tem e a master nao (no audio leve de analise, 8 kHz)."""

    @classmethod
    def setUpClass(cls):
        cls.sr = 22050
        cls.mus = sinais.musica(40.0, cls.sr, semente=21)
        cls.m8 = sinais.para_8k(cls.mus, cls.sr)

    def procurar(self, clip):
        return cam.procurar(sinais.para_8k(clip, self.sr), self.m8, 8000)

    def test_acha_a_fala_e_o_trecho_em_que_a_musica_foi_abaixada(self):
        clip, fala = clipe_com_fala(self.mus, self.sr)
        r = self.procurar(clip)
        self.assertEqual(len(r["trechos"]), 1, r["trechos"])
        t = r["trechos"][0]
        a, b = onde_ha_fala(fala, self.sr)
        self.assertTrue(a - 0.8 <= t["ini"] <= a - 0.1 and b + 0.1 <= t["fim"] <= b + 0.8, (a, b, t))  # nada cortado
        self.assertTrue(t["ini_r"] <= 8.0 and t["fim_r"] >= 18.0, t)                  # a regiao: a musica abaixada
        self.assertLess(t["abaixa_db"], -9.0)
        self.assertTrue(t["claro"])
        self.assertIsNotNone(t["curva"])
        meio = cam.curva_em(t["curva"], [13.0])[0]
        self.assertTrue(-14.0 < meio < -10.0, meio)                                    # o fader medido no meio
        self.assertEqual(cam.curva_em(t["curva"], [30.0])[0], 0.0)                     # fora da regiao: nada
        self.assertAlmostEqual(r["ganho_db"], -20 * np.log10(0.6), delta=1.5)         # o volume da musica no clipe

    def test_musica_abaixada_sem_fala_nao_e_fala(self):
        # (a primeira versao achava "fala" nas beiradas de um trecho abaixado: o modelo nao acompanhava o fader)
        clip, _ = clipe_com_fala(self.mus, self.sr, com_fala=False)
        self.assertEqual(self.procurar(clip)["trechos"], [])

    def test_clipe_com_outro_eq_e_chiado_nao_tem_nada(self):
        clip, _ = clipe_com_fala(self.mus, self.sr, abaixa=None, eq=3500.0, ganho=0.3, ruido_db=-40.0,
                                 com_fala=False)
        self.assertEqual(self.procurar(clip)["trechos"], [])

    def test_clipe_igual_a_master(self):
        self.assertEqual(cam.procurar(self.m8, self.m8, 8000)["trechos"], [])

    def test_fala_antes_de_a_musica_comecar(self):
        # o clipe abre com uma fala e a musica so entra em 6 s (antes disso a master esta em silencio)
        n = len(self.mus)
        mus = self.mus.copy()
        mus[:int(6.0 * self.sr)] = 0.0
        clip, fala = clipe_com_fala(mus, self.sr, fala_em=(1.0, 5.0), abaixa=None)
        r = cam.procurar(sinais.para_8k(clip, self.sr), sinais.para_8k(mus, self.sr), 8000)
        self.assertEqual(len(r["trechos"]), 1, r["trechos"])
        t = r["trechos"][0]
        # 1.6.4: antes de a master entrar, o clipe vai inteiro desde o comeco ate ela entrar
        self.assertEqual(t["ini"], 0.0)
        self.assertAlmostEqual(t["inteiro_s"], 6.0, delta=0.01)
        self.assertGreaterEqual(t["fim"], 6.0)
        self.assertIsNone(t["curva"])                     # a master nao toca ali: nao ha o que abaixar
        self.assertLess(n, 10 ** 9)

    def test_audio_curto_nao_quebra(self):
        self.assertEqual(cam.procurar(np.zeros(100), np.zeros(100), 8000)["trechos"], [])


class TestSepararEMisturar(unittest.TestCase):
    """separar() tira a musica e o chiado do clipe; misturar() poe a fala por cima da master."""

    @classmethod
    def setUpClass(cls):
        cls.sr = 22050
        cls.mus = sinais.musica(30.0, cls.sr, semente=22).astype(np.float64)
        clip, cls.fala = clipe_com_fala(cls.mus, cls.sr, fala_em=(10.0, 16.0), abaixa=(8.0, 18.0, -10.0))
        cls.clip = clip[:, None]
        r = cam.procurar(sinais.para_8k(clip, cls.sr), sinais.para_8k(cls.mus, cls.sr), 8000)
        cls.trecho, cls.ganho_db = r["trechos"][0], r["ganho_db"]
        cls.S, cls.rel = cam.separar(cls.clip, cls.mus, cls.sr, 0.0, cls.trecho["curva"],
                                     [(cls.trecho["ini"], cls.trecho["fim"])])

    def test_a_fala_sai_sem_a_musica(self):
        sr, S = self.sr, self.S[:, 0]
        a, b = int(10.0 * sr), int(16.0 * sr)
        c = np.corrcoef(S[a:b], self.fala[a:b])[0, 1]
        self.assertGreater(c, 0.9, c)
        # onde so ha musica, quase nada passa (o que passa fica 25 dB abaixo do som do clipe)
        a, b = int(20.0 * sr), int(28.0 * sr)
        resto = 10 * np.log10(np.mean(S[a:b] ** 2) / np.mean(self.clip[a:b, 0] ** 2))
        self.assertLess(resto, -25.0, resto)
        self.assertGreater(self.rel["bandas_medidas"], 10)

    def test_mistura_so_na_regiao_e_com_a_master_abaixada(self):
        sr = self.sr
        r0, r1, gm, soma, info = cam.misturar(self.mus, self.S, sr, 0.0, self.trecho, True, self.ganho_db)
        self.assertEqual((r0, r1), (int(round(self.trecho["ini_r"] * sr)), int(round(self.trecho["fim_r"] * sr))))
        k = int(13.0 * sr) - r0
        self.assertTrue(-12.0 < 20 * np.log10(gm[k]) < -8.0, 20 * np.log10(gm[k]))   # a curva medida
        self.assertAlmostEqual(gm[0], 1.0, places=2)                                  # a regiao comeca suave
        self.assertAlmostEqual(gm[-1], 1.0, places=2)
        # a fala entra so no trecho dela (com a folga), na escala da master
        fora = int(self.trecho["ini"] * sr) - r0 - 1
        self.assertEqual(np.abs(soma[:max(0, fora)]).max() if fora > 0 else 0.0, 0.0)
        self.assertAlmostEqual(info["ganho_db"], self.ganho_db, places=2)
        sem = cam.misturar(self.mus, self.S, sr, 0.0, self.trecho, False, self.ganho_db)
        self.assertTrue(np.all(sem[2] == 1.0))                                        # sem abaixar: master inteira

    def test_soma_nunca_passa_do_maximo(self):
        sr = self.sr
        alta = np.clip(self.mus / np.abs(self.mus).max(), -1, 1)                       # master no limite
        r0, r1, gm, soma, info = cam.misturar(alta, self.S * 4.0, sr, 0.0, self.trecho, False, 12.0)
        mix = alta[r0:r1] * gm[:, None] + soma
        self.assertLessEqual(np.max(np.abs(mix) - np.maximum(cam.PICO_MAX, np.abs(alta[r0:r1]))), 1e-9)
        self.assertGreater(info["reduzido_db"], 0.5)                                   # a fala desceu primeiro,
        self.assertLessEqual(info["reduzido_db"], cam.FALA_DESCE_MAX_DB + 1e-9)         # no maximo 6 dB,
        self.assertLess(info["regiao_db"], 0.0)                                        # e o resto, a regiao inteira
        # uma fala que cabe nao mexe em nada
        r0, r1, gm, soma, info = cam.misturar(alta * 0.5, self.S, sr, 0.0, self.trecho, False, 0.0)
        self.assertTrue(np.all(gm == 1.0))
        self.assertEqual((info["reduzido_db"], info["regiao_db"]), (0.0, 0.0))

    def test_comeco_do_arquivo_sem_subida(self):
        t = dict(self.trecho, ini_r=0.0, ini=0.0)
        r0, _r1, gm, _s, _i = cam.misturar(self.mus, self.S, self.sr, 0.0, t, True, 0.0, inicio_livre=True)
        self.assertEqual(r0, 0)
        self.assertAlmostEqual(gm[0], 10 ** (cam.curva_em(t["curva"], [0.0])[0] / 20), places=6)

    def test_janela_longa_em_pedacos(self):
        # 150 s de "fala" sem master: em pedacos de 60 s com cruzamento, o mesmo que de uma vez
        sr = 8000
        x = sinais.fala_sintetica(150.0, sr, semente=9)[:, None] + 1e-4 * np.random.RandomState(2).randn(150 * sr, 1)
        S, rel = cam.separar_longo(x, np.zeros_like(x), sr, 0.0)
        self.assertEqual(rel["pedacos"], 3)
        self.assertGreater(np.corrcoef(S[:, 0], x[:, 0])[0, 1], 0.99)
        S2, _ = cam.separar(x, np.zeros_like(x), sr, 0.0)
        self.assertLess(np.abs(S - S2).max(), 0.02)

    def test_reamostrar(self):
        sr = 44100
        x = np.sin(2 * np.pi * 1000 * np.arange(sr) / sr)
        y = cam.reamostrar(x, sr, 48000)
        self.assertEqual(len(y), 48000)
        t = np.arange(48000) / 48000
        erro = np.abs(y[2000:-2000] - np.sin(2 * np.pi * 1000 * t[2000:-2000])).max()
        self.assertLess(erro, 1e-3)


class TestAntesDaMusica(unittest.TestCase):
    """
    1.6.4: antes de a master entrar, o som do clipe vai INTEIRO (sem separar nada). Caso relatado: um clipe da Legiao
    Urbana com sons antes de a musica comecar; a 1.6.3 passava esse comeco pela separacao e ele soava "isolado".
    """
    ENTRADA = 6.5

    @classmethod
    def setUpClass(cls):
        cls.sr = sr = 22050
        mus = sinais.musica(30.0, sr, semente=21).mean(1)
        n = len(mus)
        k = int(cls.ENTRADA * sr)
        cls.m = np.zeros(n)
        cls.m[k:] = mus[:n - k]
        rs = np.random.RandomState(1)
        t = np.arange(n) / sr                 # sons do ambiente (variam: gente, passos), nao um chiado parado
        cls.ambiente = 0.03 * np.convolve(rs.randn(n), np.ones(30) / 30, "same") * (np.arange(n) < k) * \
            (0.15 + np.abs(np.sin(2 * np.pi * 0.7 * t)) ** 3)
        x = sinais.fala_sintetica(3.0, sr)
        cls.fala = np.zeros(n)
        cls.fala[int(2 * sr):int(2 * sr) + len(x)] = 0.4 * x
        cls.base = 0.6 * cls.m + 1e-3 * rs.randn(n)

    def montar(self, clip):
        sr = self.sr
        r = cam.procurar(sinais.para_8k(clip, sr), sinais.para_8k(self.m, sr), 8000)
        self.assertEqual(len(r["trechos"]), 1, r["trechos"])
        t = r["trechos"][0]
        S, _ = cam.separar(clip[:, None], self.m[:, None], sr, 0.0, t.get("curva"), [(t["ini"], t["fim"])])
        r0, r1, gm, soma, info = cam.misturar(self.m[:, None], S, sr, 0.0, t, True, r["ganho_db"], inicio_livre=True,
                                              filme=clip[:, None])
        out = self.m[:, None].copy()
        out[r0:r1] = out[r0:r1] * gm[:, None] + soma
        return t, info, out[:, 0]

    def test_fala_antes_da_musica_vai_inteira_com_o_ambiente(self):
        clip = self.base + self.fala + self.ambiente
        t, info, out = self.montar(clip)
        self.assertEqual(t["ini"], 0.0)
        self.assertAlmostEqual(t["inteiro_s"], self.ENTRADA, places=2)
        self.assertGreaterEqual(t["fim"], self.ENTRADA)
        a = int((self.ENTRADA - cam.INTEIRO_CRUZA_S) * self.sr)
        g = 10 ** (info["ganho_db"] / 20)
        self.assertEqual(np.abs(out[:a] - clip[:a] * g).max(), 0.0)     # o clipe, so com o ganho da cena
        self.assertGreater(info["inteiro_s"], self.ENTRADA - 0.05)

    def test_so_ambiente_antes_da_musica_vira_candidato(self):
        clip = self.base + self.ambiente
        t, info, out = self.montar(clip)
        self.assertEqual(t["ini"], 0.0)                                  # (achado como som, ou so como "comeco")
        self.assertAlmostEqual(t["inteiro_s"], self.ENTRADA, places=2)
        self.assertTrue(t["claro"])
        a = int((self.ENTRADA - cam.INTEIRO_CRUZA_S) * self.sr)
        self.assertEqual(np.abs(out[:a] - clip[:a] * 10 ** (info["ganho_db"] / 20)).max(), 0.0)
        # depois da entrada: so a master (o trecho acaba logo depois dela)
        b = int((t["fim_r"] + 0.01) * self.sr)
        self.assertTrue(np.array_equal(out[b:], self.m[b:]))

    def test_sem_som_antes_nada(self):
        r = cam.procurar(sinais.para_8k(0.6 * self.m, self.sr), sinais.para_8k(self.m, self.sr), 8000)
        self.assertEqual(r["trechos"], [])

    def test_so_a_voz_antes_da_musica(self):
        # 1.6.5: escolhendo "so a voz", o comeco passa pela separacao (sai a fala, sai o ambiente)
        # (um fundo constante, como chiado de fita ou zumbido: e isso que o "so a voz" tira)
        sr = self.sr
        n = len(self.m)
        fundo = 0.01 * np.random.RandomState(7).randn(n) * (np.arange(n) < int(self.ENTRADA * sr))
        clip = self.base + self.fala + fundo
        r = cam.procurar(sinais.para_8k(clip, sr), sinais.para_8k(self.m, sr), 8000)
        t = dict(r["trechos"][0], modo="voz")
        S, _ = cam.separar(clip[:, None], self.m[:, None], sr, 0.0, None, [(t["ini"], t["fim"])])
        r0, r1, gm, soma, info = cam.misturar(self.m[:, None], S, sr, 0.0, t, True, r["ganho_db"], inicio_livre=True,
                                              filme=clip[:, None])
        out = (self.m[:, None].copy()[r0:r1] * gm[:, None] + soma)[:, 0]
        g = 10 ** (info["ganho_db"] / 20)
        a, b = int(2.0 * sr), int(5.0 * sr)
        self.assertEqual((info["modo"], info["inteiro_s"]), ("voz", 0.0))
        self.assertAlmostEqual(info["antes_s"], self.ENTRADA, places=1)
        self.assertGreater(np.corrcoef(out[a:b], self.fala[a:b] * g)[0, 1], 0.9)      # a fala ficou
        self.assertFalse(np.allclose(out[:a], clip[:a] * g))                          # o ambiente nao vai inteiro
        k = int(0.5 * sr)
        self.assertLess(np.mean(out[k:a] ** 2), 0.25 * np.mean((clip[k:a] * g) ** 2))  # (sem fala ali: quase nada)

    def test_pesos_inteiro(self):
        sr = 1000
        m = np.ones(3000)
        m[:1000] = 0.0                       # silencio no comeco
        m[2000:2100] = 0.0                   # silencio curto demais
        w = cam.pesos_inteiro(m, sr)
        self.assertTrue(np.all(w[:980] == 1.0))
        self.assertTrue(np.all(w[980:1000] < 1.0) and np.all(w[1000:] == 0.0))  # desce ANTES de a master entrar


class TestEscolhas(unittest.TestCase):
    def test_trechos_novos_herdam_a_escolha_dos_antigos(self):
        antigos = [{"ini": 2.5, "fim": 9.7, "manter": True, "decidido": True},
                   {"ini": 200.0, "fim": 203.0, "manter": False, "decidido": True}]
        novos = [{"ini": 2.6, "fim": 9.6, "claro": False}, {"ini": 200.5, "fim": 202.0, "claro": True},
                 {"ini": 50.0, "fim": 52.0, "claro": True}, {"ini": 80.0, "fim": 81.0, "claro": False}]
        core.herdar_escolhas(novos, antigos)
        self.assertEqual([(t["manter"], t["decidido"]) for t in novos],
                         [(True, True), (False, True), (True, False), (False, False)])

    def test_modo_escolhido_e_herdado(self):
        d = core.Dublagem(arquivo="m.flac", faixa=0, tipo="musica")
        res = {"sinc": "x", "faixa": 0, "trechos": [{"ini": 0.0, "fim": 6.6, "ini_r": 0.0, "fim_r": 6.6,
                                                      "inteiro_s": 6.5, "manter": True}], "novos": 1}
        core.aplicar_camadas(d, res, {0: True}, True, {0: "voz"})
        self.assertEqual(d.camadas["trechos"][0]["modo"], "voz")
        self.assertEqual(core.especificacao_camadas(core.Arquivo("c.mkv"), d)["trechos"][0]["modo"], "voz")
        novos = core.herdar_escolhas([{"ini": 0.0, "fim": 6.7, "claro": True}], d.camadas["trechos"])
        self.assertEqual(novos[0]["modo"], "voz")

    def test_sem_camadas_a_musica_e_so_a_master(self):
        d = core.Dublagem(arquivo="m.flac", faixa=0, tipo="musica")
        self.assertEqual(core.camadas_mantidas(d), [])
        self.assertIsNone(core.especificacao_camadas(core.Arquivo("clipe.mkv"), d))
        self.assertFalse(core.vai_virar_flac(d))
        core.aplicar_camadas(d, {"sinc": "x", "faixa": 0, "trechos": [{"ini": 1.0, "fim": 2.0, "ini_r": 1.0,
                                                                        "fim_r": 2.0, "manter": False}], "novos": 1},
                             {0: True}, abaixar=False)
        self.assertEqual(len(core.camadas_mantidas(d)), 1)
        self.assertTrue(core.vai_virar_flac(d))
        self.assertNotIn("novos", d.camadas)
        e = core.especificacao_camadas(core.Arquivo("clipe.mkv"), d)
        self.assertFalse(e["abaixar"])
        self.assertTrue(d.camadas["trechos"][0]["decidido"])
        d.tipo = "dublagem"                                   # uma dublagem nunca tem camadas
        self.assertEqual(core.camadas_mantidas(d), [])


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestMontagemComCamada(Caso):
    """Do clipe ao FLAC montado: a fala achada, separada e posta por cima; o resto copia exata da master."""
    INICIO, DUR = 1.5, 40.0

    @classmethod
    def setUpClass(cls):
        mus = sinais.musica(40.0, SR_M, semente=23)
        som = sinais.som_de_clipe(mus, SR_M, cls.INICIO, cls.DUR, sr=SR_C, ruido_db=-55.0, wow_ms=0.0)
        n = len(som)
        som = som * abaixar(n, SR_C, 9.0, 19.0, -12.0)
        cls.fala = np.zeros(n)
        x = sinais.fala_sintetica(6.0, SR_C, semente=8)
        cls.fala[int(11.0 * SR_C):int(11.0 * SR_C) + len(x)] = 0.4 * x
        cls.preparar(mus, (som + cls.fala).astype(np.float32), cls.DUR)

    def musica_sincronizada(self):
        """A musica no lugar certo (o clipe a toca em INICIO s, sem fita nem fades): copia exata fora das camadas."""
        return self.musica(atraso_ms=int(round(self.INICIO * 1000)), seguir_fita=False, seguir_pontas=False,
                           status="OK")

    def test_fala_por_cima_e_o_resto_identico(self):
        d = self.musica_sincronizada()
        res = core.falas_da_musica(self.film, 0, d)
        self.assertEqual(len(res["trechos"]), 1, res["trechos"])
        t = res["trechos"][0]
        a, b = onde_ha_fala(self.fala, SR_C)
        self.assertTrue(a - 0.8 <= t["ini"] <= a - 0.1 and b + 0.1 <= t["fim"] <= b + 0.8, (a, b, t))
        self.assertTrue(t["manter"] and not t["decidido"] and res["novos"] == 1)
        self.assertEqual(res["sinc"], core.assinatura_camadas(d, 0))
        core.aplicar_camadas(d, res, {0: True})
        self.assertTrue(core.camadas_valem(d, 0))
        self.assertFalse(core.camadas_valem(d, 1))            # outra faixa do clipe: achar de novo
        saida, _pos, _ref, _idiomas, registro = self.gerar(d, "camada.mkv")
        self.assertIn("camada de", registro)
        self.assertIn("não são mais cópia da master", registro)
        y = inteiros24(saida, 0)
        x = master_no_clipe(self.flac, self.INICIO, len(y))
        r0, r1 = int(round(t["ini_r"] * SR_M)), int(round(t["fim_r"] * SR_M))
        self.assertTrue(np.array_equal(y[:r0], x[:r0]))                      # antes da regiao: copia exata
        fim = len(y) - int(round(master.TRANSICAO_S * SR_M))               # (o video corta a musica: descida de 8 ms)
        self.assertTrue(np.array_equal(y[r1:fim], x[r1:fim]))                # depois: copia exata
        diferentes = np.any(y[r0:r1] != x[r0:r1], axis=1)
        self.assertGreater(diferentes.mean(), 0.9)
        # dentro: a fala (o que sobra da master abaixada) e a mesma fala do clipe
        a, b = int(11.2 * SR_M), int(16.8 * SR_M)
        ganho = 10 ** (cam.curva_em(t["curva"], np.arange(a, b) / SR_M) / 20)
        resto = (y[a:b] / 8388608.0 - x[a:b] / 8388608.0 * ganho[:, None]).mean(1)
        fala = np.interp(np.arange(a, b) / SR_M, np.arange(len(self.fala)) / SR_C, self.fala)
        self.assertGreater(np.corrcoef(resto, fala)[0, 1], 0.85)

    def test_previa_do_trecho(self):
        d = self.musica_sincronizada()
        core.aplicar_camadas(d, core.falas_da_musica(self.film, 0, d))
        t = d.camadas["trechos"][0]
        x, t0 = core.previa_camada(self.film, d, 0, self.ferr, "resultado")
        self.assertEqual(x.dtype, np.float32)
        self.assertAlmostEqual(t0, max(0.0, t["ini_r"] - 2.0), places=3)
        self.assertAlmostEqual(len(x) / 48000.0, t["fim_r"] + 2.0 - t0, delta=0.01)
        c, _ = core.previa_camada(self.film, d, 0, self.ferr, "clipe")
        self.assertEqual(len(c), len(x))
        self.assertLessEqual(float(np.abs(x).max()), 1.0)

    def test_projeto_guarda_as_camadas(self):
        d = self.musica_sincronizada()
        core.aplicar_camadas(d, core.falas_da_musica(self.film, 0, d), {0: True}, abaixar=False)
        caminho = os.path.join(self.pasta, "projeto.json")
        core.salvar_projeto(caminho, self.clipe, 0, [d])
        p = core.abrir_projeto(caminho)
        e = p["dublagens"][0]
        self.assertEqual(e.camadas, json.loads(json.dumps(d.camadas)))
        self.assertTrue(core.camadas_valem(e, 0))
        self.assertEqual(len(core.camadas_mantidas(e)), 1)


def inteiros24(caminho, pos):
    """A faixa `pos` em inteiros de 24 bits (uma faixa de 16 bits vem multiplicada por 256)."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:%d" % pos, "-c:a",
                        "pcm_s24le", "-f", "s24le", "-"], stdout=subprocess.PIPE, check=True, stdin=subprocess.DEVNULL)
    b = np.frombuffer(p.stdout, np.uint8).reshape(-1, 3).astype(np.int32)
    v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
    return np.where(v & 0x800000, v - 0x1000000, v).reshape(-1, 2)


def master_no_clipe(flac, inicio, n):
    """A master (16 bits) posta em `inicio` s do clipe, com n amostras (o que a copia exata entregaria)."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", flac, "-c:a", "pcm_s16le", "-f", "s16le", "-"],
                       stdout=subprocess.PIPE, check=True, stdin=subprocess.DEVNULL)
    x = np.frombuffer(p.stdout, "<i2").reshape(-1, 2).astype(np.int64)
    y = np.zeros((n, 2), np.int64)
    k = int(round(inicio * SR_M))
    m = min(n - k, len(x))
    y[k:k + m] = x[:m]
    return y * 256                                            # 16 -> 24 bits (como inteiros24 le uma faixa de 16)


@unittest.skipUnless(TEM_FFMPEG and TEM_QT, "precisa do FFmpeg e do PySide6")
class TestJanelaPergunta(Caso):
    """Pela janela: gerar -> a fala achada e perguntada uma vez -> o arquivo sai com a camada -> gerar de novo nao
    pergunta."""
    INICIO, DUR = 1.0, 30.0

    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        mus = sinais.musica(30.0, SR_M, semente=24)
        som = sinais.som_de_clipe(mus, SR_M, cls.INICIO, cls.DUR, sr=SR_C, ruido_db=-55.0, wow_ms=0.0)
        x = sinais.fala_sintetica(5.0, SR_C, semente=9)
        i0 = int(12.0 * SR_C)
        som[i0:i0 + len(x)] += (0.4 * x).astype(np.float32)
        cls.preparar(mus, som, cls.DUR)
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(cls.pasta, "config"))

    def setUp(self):
        self.avisos, self.erros, self.perguntas = [], [], []
        self._orig = (QMessageBox.information, QFileDialog.getSaveFileName)
        QMessageBox.information = staticmethod(lambda *a, **k: self.avisos.append(a[2] if len(a) > 2 else ""))
        self.j = self.gui.Janela()
        self.j.erro = lambda titulo, detalhe, **_kw: self.erros.append((titulo, detalhe, _kw))
        self.j._confirmar = lambda texto: True
        self.j._perguntar_cortes = lambda r, linhas: "aplicar"
        self.j._perguntar_correcao = lambda linhas, saida, resumo: False
        self.j._perguntar_camadas = lambda d, res: (self.perguntas.append(res), ({0: True}, True))[1]
        self.j.show()
        self.j._carregar_filme(self.clipe)
        self.esperar(lambda: self.j.film is not None)

    def tearDown(self):
        QMessageBox.information, QFileDialog.getSaveFileName = self._orig
        self.j.close()
        self.app.processEvents()

    def esperar(self, cond, limite=180.0):
        fim = time.monotonic() + limite
        while time.monotonic() < fim:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def gerar(self, nome):
        j = self.j
        saida = os.path.join(self.pasta, nome)
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        j.acao_gerar(False)
        self.assertTrue(self.esperar(lambda: not j._ocupado() and not j._fila), "a geracao nao terminou")
        return saida

    def test_pergunta_uma_vez_e_gera_com_a_camada(self):
        j = self.j
        j._adicionar_arquivos([self.flac], escolha={"fluxo": "musica", "idioma": "ger", "pontas": "auto",
                                                    "idioma_no_clipe": True})
        d = j.dubs[0]
        self.assertFalse(j.caixa_camadas.isHidden())
        self.assertIn("ainda não foi comparado", j.lbl_camadas.text())
        j.acao_detectar()
        self.assertTrue(self.esperar(lambda: not j._ocupado() and not j._fila and (d.pontas_sinc or d.status)))
        saida = self.gerar("com_camada.mkv")
        self.assertEqual(len(self.perguntas), 1)
        self.assertEqual(len(self.perguntas[0]["trechos"]), 1)
        self.assertEqual(len(core.camadas_mantidas(d)), 1)
        registro = j.txt_log.toPlainText()
        self.assertIn("Camadas de", registro)
        self.assertIn("camada de", registro)
        self.assertIn("Por cima da master", j.lbl_camadas.text())
        self.assertTrue(os.path.isfile(saida))
        self.assertEqual(self.erros, [])
        # de novo: as escolhas continuam valendo, nada e perguntado
        self.gerar("com_camada_2.mkv")
        self.assertEqual(len(self.perguntas), 1)

    def test_janela_da_pergunta(self):
        res = {"sinc": "x", "faixa": 0, "pol": 1.0, "ganho_db": 3.0, "abaixar": True, "novos": 2,
               "trechos": [{"ini": 2.0, "fim": 9.0, "ini_r": 0.0, "fim_r": 10.0, "forca": 0.6, "prova_s": 3.0,
                            "claro": True, "abaixa_db": -12.0, "curva": {"t0": 0.0, "passo": 0.05, "db": [-12.0] * 200},
                            "manter": True, "decidido": False},
                           {"ini": 20.0, "fim": 21.0, "ini_r": 20.0, "fim_r": 21.0, "forca": 0.3, "prova_s": 0.4,
                            "claro": False, "abaixa_db": 0.0, "curva": None, "manter": False, "decidido": False}]}
        d = core.Dublagem(arquivo=self.flac, faixa=0, nome="Banda", tipo="musica")
        dlg = self.gui.PerguntarCamadas(self.film, d, res, core.achar_ferramentas(), self.j)
        self.assertEqual(dlg.resultado(), ({0: True, 1: False}, True))
        self.assertFalse(dlg.chk_abaixar.isHidden())
        dlg.marcas[1].setChecked(True)
        dlg.chk_abaixar.setChecked(False)
        self.assertEqual(dlg.resultado(), ({0: True, 1: True}, False))
        self.assertEqual(dlg.modos_escolhidos(), {})                # nenhum trecho antes da musica
        res2 = dict(res, trechos=[dict(res["trechos"][1], ini=0.0, ini_r=0.0, inteiro_s=0.9)])
        dlg2 = self.gui.PerguntarCamadas(self.film, d, res2, core.achar_ferramentas(), self.j)
        self.assertEqual(dlg2.modos_escolhidos(), {0: "inteiro"})
        dlg2.modos[0].setCurrentIndex(1)
        self.assertEqual(dlg2.modos_escolhidos(), {0: "voz"})
        self.assertEqual(dlg2.d.camadas["trechos"][0]["modo"], "voz")        # a previa ouve o escolhido
        self.assertNotIn("modo", res2["trechos"][0])                          # (sem mexer no que foi achado)
        dlg._nenhum()
        self.assertEqual(dlg.resultado()[0], {0: False, 1: False})


if __name__ == "__main__":
    unittest.main()
