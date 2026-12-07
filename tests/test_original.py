# SPDX-License-Identifier: MIT
"""
1.6.8: o AUDIO ORIGINAL onde a dublagem nao tem o trecho do filme (censura, corte diferente) e a deteccao de cortes
grandes (longe do atraso principal).

Filme sintetico de 150 s (um tom diferente a cada 0,5 s: qualquer deslocamento muda a forma de onda) e uma "dublagem"
que e o mesmo som com 40 s cortados no meio (de 60 s a 100 s do filme), 6 dB mais baixa. O caso real que motivou
isto: um episodio com 48,6 s cortados na dublagem; a 1.6.7 so procurava +-20 s em volta do atraso principal e a
dublagem ficava 30 a 48 s adiantada dali em diante.
"""
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import EternalDub_core as core      # noqa: E402
import EternalDub_audio as previa   # noqa: E402
import detectar_atraso as da        # noqa: E402
import sinais                       # noqa: E402

SR = sinais.SR
CORTE_INI, CORTE_FIM = 60.0, 100.0          # o pedaco do filme que a dublagem nao tem
GANHO_DUB = 0.5                             # a dublagem e 6 dB mais baixa


def som_variado(dur, semente, bloco=0.25):
    """Dois tons e um volume sorteados a cada `bloco` s (200 a 3000 Hz): nenhum trecho parece com outro."""
    rs = np.random.RandomState(semente)
    n = int(round(dur * SR))
    k = np.minimum((np.arange(n) / SR / bloco).astype(int), int(np.ceil(dur / bloco)) - 1)
    nb = int(np.ceil(dur / bloco))
    f1, f2, amp = rs.uniform(200, 3000, nb)[k], rs.uniform(200, 3000, nb)[k], rs.uniform(0.2, 1.0, nb)[k]
    x = amp * (0.3 * np.sin(2 * np.pi * np.cumsum(f1) / SR) + 0.2 * np.sin(2 * np.pi * np.cumsum(f2) / SR))
    return (x + 0.004 * rs.randn(n)).astype(np.float32)


class TestBandas(unittest.TestCase):
    def test_bandas_juntam_o_que_se_toca(self):
        b = da.bandas_do_mapa(0.2, 20.0, [{"atraso": 1.6}, {"atraso": 48.7}, {"atraso": 47.8}])
        self.assertEqual(len(b), 2)
        self.assertAlmostEqual(b[0][0], -19.8)
        self.assertAlmostEqual(b[0][1], 20.2)
        self.assertAlmostEqual(b[1][0], 47.8 - da.MAPA_BANDA)
        self.assertAlmostEqual(b[1][1], 48.7 + da.MAPA_BANDA)

    def test_alcance_do_censo(self):
        self.assertEqual(da.alcance_do_censo(1354.8, 1303.1), da.CENSO_ALCANCE_MIN)
        self.assertAlmostEqual(da.alcance_do_censo(7200.0, 6600.0), 720.0)
        self.assertEqual(da.alcance_do_censo(7200.0, 3000.0), da.CENSO_ALCANCE_MAX)

    def test_buracos_do_plano(self):
        P = [[100, 300, 0], [500, 600, 200]]
        self.assertEqual(core._buracos_do_plano(P, 800), [(0, 100), (300, 500), (600, 800)])
        # a dublagem acaba antes do fim do ultimo pedaco: o buraco comeca onde ela acaba
        self.assertEqual(core._buracos_do_plano(P, 800, fim_entrada=250), [(0, 100), (300, 500), (550, 800)])


@unittest.skipUnless(shutil.which("ffmpeg"), "precisa do FFmpeg")
class TestCorteDeCensura(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_original_")
        cls.ferr = core.achar_ferramentas()
        cls.ferr.aplicar()
        cls.som = som_variado(150.0, 5)
        cls.filme_arq = sinais.filme_com_video(p, "filme", cls.som)
        cls.film = core.sondar_arquivo(cls.filme_arq)
        x = np.concatenate([cls.som[:int(CORTE_INI * SR)], cls.som[int(CORTE_FIM * SR):]]) * GANHO_DUB
        cls.dub_arq = sinais.dublagem_flac(p, "dub", x)
        cls.mapa = core.mapear(cls.filme_arq, 0, cls.dub_arq, 0, 1.0, 0, None, video=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def dub(self, **kw):
        return core.Dublagem(arquivo=self.dub_arq, faixa=0, nome="Dublagem", idioma="por", atempo=self.mapa["atempo"],
                             trechos=[list(x) for x in self.mapa["pedacos"]], **kw)

    def test_deteccao_completa_ve_o_corte_longe(self):
        r = core.detectar(self.filme_arq, 0, self.dub_arq, 0, completo=True)
        self.assertEqual(r["status"], "CORTES", r)
        atrasos = sorted(g["atraso_ms"] for g in r["grupos"])
        self.assertLess(abs(atrasos[0]), 30, atrasos)
        self.assertLess(abs(atrasos[-1] - 40000), 30, atrasos)

    def test_mapa_acha_o_corte_sem_os_trechos_da_deteccao(self):
        ped = self.mapa["pedacos"]
        self.assertEqual(len(ped), 2, ped)
        (a0, a1, ad), (b0, b1, bd) = ped
        # a emenda no lugar certo: pelo som, as caracteristicas de 20 ms se misturam perto do corte (algumas centenas
        # de ms); o quadro exato vem da imagem (test_video_emendas)
        self.assertLess(abs(a1 - CORTE_INI), 0.4, ped)
        self.assertLess(abs(b0 - CORTE_FIM), 0.4, ped)
        self.assertLess(abs((b0 - a1) - (CORTE_FIM - CORTE_INI)), 0.01, ped)    # o buraco e o tamanho do corte
        self.assertLess(abs((a0 - ad) - 0.0), 0.005, ped)                       # atrasos 0 e +40 s
        self.assertLess(abs((b0 - bd) - (CORTE_FIM - CORTE_INI)), 0.005, ped)

    def test_buracos(self):
        b = core.buracos(self.dub(), self.film, core.limite_da_faixa(self.dub(), self.film))
        grandes = [x for x in b if x[1] - x[0] > 1.0]
        self.assertEqual(len(grandes), 1, b)
        self.assertLess(abs(grandes[0][0] - CORTE_INI), 0.4)
        self.assertLess(abs(grandes[0][1] - CORTE_FIM), 0.4)
        self.assertEqual(grandes[0], (self.mapa["pedacos"][0][1], self.mapa["pedacos"][1][0]))

    def test_volume_medido(self):
        g, n = core.medir_ganho_original(self.filme_arq, 0, self.dub())
        self.assertGreater(n, 50)
        self.assertLess(abs(g - 20 * np.log10(GANHO_DUB)), 0.3, g)

    def montar(self, d, nome):
        tmp = tempfile.mkdtemp(dir=self.pasta)
        msgs = []
        f = core._preparar_dublagens([d], self.film, tmp, self.ferr, msgs.append, ref_pos=0)[0]
        destino = os.path.join(self.pasta, nome)
        shutil.copy(f["src"], destino)
        return sinais.decodificar(destino), f.get("relatorio"), msgs

    def test_buraco_recebe_o_original_no_lugar_exato(self):
        y, rel, msgs = self.montar(self.dub(original_igualar=False), "com_original.mka")
        y0, _, _ = self.montar(self.dub(preservar_original=False), "com_silencio.mka")
        a, b = self.mapa["pedacos"][0][1], self.mapa["pedacos"][1][0]
        i0, i1 = int(round(a * SR)), int(round(b * SR))
        F = int(round(0.008 * SR))
        # no buraco: as amostras do filme, iguais (sem igualar o volume), na mesma posicao
        filme = sinais.decodificar(self.filme_arq)
        self.assertTrue(np.array_equal(y[i0 + F:i1 - F], filme[i0 + F:i1 - F]))
        self.assertFalse(y0[i0 + F:i1 - F].any())                               # (sem a opcao: silencio)
        # fora do buraco e das rampas: a dublagem, amostra por amostra como sem a opcao
        self.assertTrue(np.array_equal(y[:i0 - F], y0[:i0 - F]))
        n = min(len(y), len(y0))
        self.assertTrue(np.array_equal(y[i1 + F:n - F], y0[i1 + F:n - F]))   # (o fim: a rampa do ultimo pedaco)
        self.assertIn("original", rel)
        self.assertTrue(any("áudio original" in m for m in msgs), msgs)

    def test_volume_igualado(self):
        y, rel, _ = self.montar(self.dub(), "igualado.mka")
        a, b = self.mapa["pedacos"][0][1], self.mapa["pedacos"][1][0]
        i0, i1 = int(round(a * SR)) + 400, int(round(b * SR)) - 400
        g = 10 ** (rel["original"]["ganho_db"] / 20.0)
        self.assertLess(abs(rel["original"]["ganho_db"] + 6.02), 0.3)
        filme = sinais.decodificar(self.filme_arq)
        self.assertLess(float(np.abs(y[i0:i1] - filme[i0:i1] * g).max()), 1.5 / 32768)

    def test_previa_toca_o_original_no_buraco(self):
        d = self.dub(original_igualar=False)
        blocos = []
        p = previa.Previa(self.ferr, "dub", 55.0, 70.0, dub=d,
                          original={"caminho": self.filme_arq, "pos": 0, "ganho_db": 0.0})
        p.executar(blocos.append)
        y = np.concatenate(blocos)
        self.assertEqual(len(y), 15 * SR)
        k0, k1 = int((61.0 - 55.0) * SR), int((69.0 - 55.0) * SR)
        filme = sinais.decodificar(self.filme_arq)
        self.assertTrue(np.array_equal(y[k0:k1], filme[61 * SR:69 * SR]))
        k0, k1 = int((55.5 - 55.0) * SR), int((59.0 - 55.0) * SR)              # antes da emenda: a dublagem
        self.assertLess(float(np.abs(y[k0:k1] - GANHO_DUB * filme[int(55.5 * SR):int(59.0 * SR)]).max()), 1e-4)


@unittest.skipUnless(shutil.which("ffmpeg"), "precisa do FFmpeg")
class TestPicoDoOriginal(unittest.TestCase):
    """Igualar o volume nunca faz o original distorcer: o buraco alto leva so o ganho que cabe."""

    def test_buraco_alto_leva_menos_ganho(self):
        pasta = tempfile.mkdtemp(prefix="eternaldub_pico_")
        try:
            ferr = core.achar_ferramentas()
            ferr.aplicar()
            som = som_variado(90.0, 8) * 0.5                                         # pico ~0,25
            som[int(40 * SR):int(55 * SR)] *= 3.4                                     # o trecho cortado: pico ~0,85
            filme = sinais.filme_com_video(pasta, "filme", som)
            x = np.concatenate([som[:40 * SR], som[55 * SR:]]) * 2.0                   # dublagem 6 dB mais alta
            dub = sinais.dublagem_flac(pasta, "dub", x)
            film = core.sondar_arquivo(filme)
            d = core.Dublagem(arquivo=dub, faixa=0, trechos=[[0.0, 40.0, 0.0], [55.0, 90.0, 40.0]])
            tmp = tempfile.mkdtemp(dir=pasta)
            f = core._preparar_dublagens([d], film, tmp, ferr, lambda m: None, ref_pos=0)[0]
            rel = f["relatorio"]["original"]
            self.assertGreater(rel["ganho_db"], 5.0)
            self.assertEqual(len(rel["reduzidos"]), 1, rel)
            y = sinais.decodificar(f["src"])
            self.assertLessEqual(float(np.abs(y[40 * SR:55 * SR]).max()), core.ORIGINAL_PICO_MAX + 1e-3)
            self.assertGreater(float(np.abs(y[40 * SR:55 * SR]).max()), 0.9)
        finally:
            shutil.rmtree(pasta, ignore_errors=True)


class TestFaixaDoOriginal(unittest.TestCase):
    def test_automatico_pula_comentario_e_portugues(self):
        A = core.Arquivo(caminho="x.mkv", faixas=[
            core.Faixa(idx=1, tipo="audio", codec="ac3", idioma="por", pos=0),
            core.Faixa(idx=2, tipo="audio", codec="flac", idioma="eng", pos=1),
            core.Faixa(idx=3, tipo="audio", codec="ac3", idioma="eng", titulo="Commentary", pos=2)])
        self.assertEqual(core.faixa_do_original(A, 0), 1)                 # a referencia e portugues: a inglesa
        self.assertEqual(core.faixa_do_original(A, 2), 1)                 # a referencia e comentario
        self.assertEqual(core.faixa_do_original(A, 1), 1)
        d = core.Dublagem(arquivo="d.mka", faixa=0, original_faixa=2)
        self.assertEqual(core.faixa_do_original(A, 1, d), 2)              # a escolhida pela pessoa


class TestProjeto(unittest.TestCase):
    def test_opcoes_do_original_vao_no_projeto(self):
        pasta = tempfile.mkdtemp(prefix="eternaldub_proj_")
        try:
            caminho = os.path.join(pasta, "p.json")
            d = core.Dublagem(arquivo="d.mka", faixa=0, preservar_original=False, original_faixa=1,
                              original_igualar=False, original_ganho_db=-4.4, original_sinc="x")
            core.salvar_projeto(caminho, "f.mkv", 0, [d])
            e = core.abrir_projeto(caminho)["dublagens"][0]
            self.assertEqual((e.preservar_original, e.original_faixa, e.original_igualar, e.original_ganho_db),
                             (False, 1, False, -4.4))
            self.assertEqual(core.abrir_projeto(caminho)["versao"], core.PROJETO_VERSAO)
            # projeto antigo (sem os campos): o padrao novo, o original nos buracos
            import json
            j = json.load(open(caminho, encoding="utf-8"))
            for k in ("preservar_original", "original_faixa", "original_igualar", "original_ganho_db",
                      "original_sinc"):
                del j["dublagens"][0][k]
            j["versao"] = 9
            with open(caminho, "w", encoding="utf-8") as f:
                json.dump(j, f)
            e = core.abrir_projeto(caminho)["dublagens"][0]
            self.assertTrue(e.preservar_original and e.original_igualar)
            self.assertEqual(e.original_faixa, -1)
        finally:
            shutil.rmtree(pasta, ignore_errors=True)


@unittest.skipUnless(shutil.which("ffmpeg"), "precisa do FFmpeg")
class TestExportarFaixaDoFilme(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_exp_filme_")
        cls.ferr = core.achar_ferramentas()
        cls.ferr.aplicar()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def test_faixa_do_filme_em_flac(self):
        som = sinais.tons(12.0, semente=3)
        filme = sinais.filme_com_video(self.pasta, "filme", som)
        film = core.sondar_arquivo(filme)
        d = core.faixa_do_filme_como_dublagem(film, 0)
        saida = os.path.join(self.pasta, "faixa0.flac")
        r = core.exportar_audio(film, d, saida, "flac", self.ferr)
        self.assertTrue(r["conferido"] and r["exata"])
        y = sinais.decodificar(saida)
        self.assertTrue(np.array_equal(y, sinais.decodificar(filme)))

    def test_lpcm_de_dvd_no_formato_original_vai_em_flac(self):
        som = sinais.tons(6.0, semente=4)
        wav = os.path.join(self.pasta, "lpcm.wav")
        sinais.gravar_wav(wav, som)
        vob = os.path.join(self.pasta, "filme.vob")
        sinais.codificar(wav, vob, "-ac", "2", "-c:a", "pcm_dvd", "-f", "vob")
        film = core.sondar_arquivo(vob)
        self.assertEqual(film.audios[0].codec, "pcm_dvd")
        d = core.faixa_do_filme_como_dublagem(film, 0)
        saida = os.path.join(self.pasta, "lpcm.mka")
        r = core.exportar_audio(film, d, saida, "original", self.ferr)
        self.assertTrue(r["conferido"] and r["lpcm_em_flac"])
        self.assertTrue(r["aviso"])
        self.assertEqual(core._sondar_faixa_audio(saida, 0, self.ferr)["codec"], "flac")
        self.assertTrue(np.array_equal(sinais.decodificar(saida), sinais.decodificar(vob)))


if __name__ == "__main__":
    unittest.main()
