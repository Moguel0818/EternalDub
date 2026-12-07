# SPDX-License-Identifier: MIT
"""
1.6.1: TRECHOS CURTOS DO CLIPE COM A MUSICA DESLOCADA (EternalDub_alinhamento, etapa 4b) e a CORRECAO PELA
CONFERENCIA (EternalDub_core.micro_desvios_da_musica / aplicar_micro, e a janela).

O caso relatado: "You, You" (Malaria!). Por uns 7 s, perto de uma repeticao de 4 compassos, o som do clipe ficava
37 ms fora do resto (quadros perdidos/repetidos na captura ou uma emenda da fita). As janelas de 4 s da 1.6 nao viam
um trecho tao curto; a conferencia final via e acusava, mas a janela de erro nao dizia o que fazer. Aqui:
  * um trecho de 1,5 a 6 s deslocado de 25 a 40 ms vira dois micro-cortes, no lugar e no tamanho certos, e a musica
    montada assim passa na conferencia final;
  * o mesmo junto de um corte de edicao de verdade (como no clipe relatado);
  * nada disso aparece onde nao existe (fita variando, musica em loop: os testes de test_alinhamento continuam
    exigindo zero cortes);
  * com uma sincronia antiga (sem os micro-cortes), a conferencia acha a musica fora, a causa e achada e provada, a
    correcao vai para a musica e o arquivo gerado de novo passa; pela janela, com um clique.
"""
import os
import shutil
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import sinais
import EternalDub_alinhamento as al
import EternalDub_core as core
import EternalDub_musica as musica

from test_videoclipe import Caso, TEM_FFMPEG, TEM_QT, SR_M, SR_C

if TEM_QT:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox


def deslocar(mus, ini, fim, d):
    """A musica com o trecho [ini, fim) (s) tocado d s ADIANTADO (d > 0: o clipe pula d em ini e repete d em fim)."""
    a, b, k = int(ini * SR_M), int(fim * SR_M), int(round(d * SR_M))
    return np.concatenate([mus[:a], mus[a + k:b + k], mus[b:]])


def clipe8(mus, inicio, dur, **kw):
    return sinais.para_8k(sinais.som_de_clipe(mus, SR_M, inicio, dur, sr=SR_C, **kw), SR_C)


def colocar(b8, pedacos, atempo, n, a8=None):
    """
    A master (8 kHz) na linha do tempo do clipe pelos pedacos, como o arquivo final a teria. Com o som do clipe
    (a8), segue tambem a curva da fita medida nele (al.medir_fita), como a janela faz depois de alinhar.
    """
    atr, inis, fins = al._trilhas_dos_pedacos(pedacos, atempo)
    curva = None
    if a8 is not None:
        f = al.medir_fita(a8, b8, pedacos, atempo)
        if f["curva"]:
            c = dict(f["curva"])
            c["d"] = [v + f["ajuste_s"] for v in c["d"]]
            curva = musica.CurvaFita(c)
    return al._colocar(b8, atr, inis, fins, n, 8000, atempo, curva)[0]


class TestTrechoCurtoDeslocado(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.mus = sinais.musica(100.0, SR_M, semente=8)
        cls.b = sinais.para_8k(cls.mus, SR_M)

    def conferir(self, ed, ini, fim, d, inicio=2.0, **kw):
        a = clipe8(ed, inicio, 98.0, ruido_db=-38.0, **kw)
        res = al.alinhar(a, self.b)
        micro = [c for c in res["cortes"] if c["tipo"] == "micro"]
        self.assertEqual(len(micro), 2, res["cortes"])
        self.assertEqual(len(res["cortes"]), 2, res["cortes"])
        c1, c2 = micro
        # no lugar (o clipe comeca a musica em `inicio`) e no tamanho: pula d no comeco e volta d no fim
        self.assertLess(abs(c1["t"] - (inicio + ini)), 0.05, c1)
        self.assertLess(abs(c2["t"] - (inicio + fim)), 0.05, c2)
        self.assertLess(abs(c1["salto_s"] - d), 0.002, c1)
        self.assertLess(abs(c2["salto_s"] + d), 0.002, c2)
        self.assertEqual(len(res["pedacos"]), 3)
        self.assertEqual(len(res["micro"]), 1)
        # a musica montada assim passa na conferencia final (e montada SEM os micro-cortes, nao)
        m = colocar(self.b, res["pedacos"], res["atempo"], len(a), a if kw.get("deriva") else None)
        conf = al.conferir_sincronia(a, m)
        self.assertTrue(conf["ok"])
        self.assertEqual(conf["fora"], [], conf["fora"])
        return res

    def test_tres_segundos_37_ms_adiantados(self):
        self.conferir(deslocar(self.mus, 50.0, 53.0, 0.037), 50.0, 53.0, 0.037)

    def test_um_segundo_e_meio_25_ms_atrasados_numa_fita(self):
        d = -0.025                                           # o clipe repete 25 ms no comeco e pula 25 ms no fim
        self.conferir(deslocar(self.mus, 40.0, 41.5, d), 40.0, 41.5, d, deriva=sinais.deriva_vhs(20.0, 5))

    def test_seis_segundos_40_ms(self):
        res = self.conferir(deslocar(self.mus, 61.0, 67.0, 0.040), 61.0, 67.0, 0.040)
        self.assertLess(abs(res["micro"][0]["d_ms"] + 40.0), 0.5)    # a master toca 40 ms ANTES ali (d < 0)

    def test_junto_de_um_corte_de_edicao(self):
        """O clipe relatado: o trecho deslocado acaba numa repeticao de verdade (a master volta 20 s)."""
        k = 0.037
        ed = np.concatenate([self.mus[:int(50 * SR_M)], self.mus[int((50 + k) * SR_M):int((52 + k) * SR_M)],
                             self.mus[int(32.0 * SR_M):]])
        a = clipe8(ed, 2.0, 120.0, ruido_db=-38.0)
        res = al.alinhar(a, self.b)
        tipos = [(c["tipo"], round(c["salto_s"], 3)) for c in res["cortes"]]
        self.assertEqual(len(tipos), 2, tipos)
        self.assertEqual(tipos[0], ("micro", 0.037))
        self.assertEqual(tipos[1][0], "corte")
        self.assertLess(abs(res["cortes"][1]["salto_s"] + (20.0 + k)), 0.003, res["cortes"][1])
        self.assertLess(abs(res["cortes"][1]["t"] - 54.0), 0.05)
        m = colocar(self.b, res["pedacos"], res["atempo"], len(a))
        self.assertEqual(al.conferir_sincronia(a, m)["fora"], [])

    def test_sem_trecho_deslocado_nada_muda(self):
        a = clipe8(self.mus, 2.0, 98.0, ruido_db=-38.0, deriva=sinais.deriva_vhs(30.0, 9))
        res = al.alinhar(a, self.b)
        self.assertEqual((res["cortes"], res["micro"]), ([], []))
        self.assertEqual(len(res["pedacos"]), 1)


class TestPedacosComMicro(unittest.TestCase):
    def test_um_pedaco_vira_tres(self):
        x = {"trilha": 0, "ini": 40.0, "fim": 45.0, "d": 0.037}
        p = al.pedacos_com_micro([[0.0, 100.0, 0.0]], 1.0, [x])
        self.assertEqual([[round(v, 6) for v in q] for q in p], [[0.0, 40.0, 0.0], [40.0, 45.0, 39.963],
                                                               [45.0, 100.0, 45.0]])

    def test_trecho_na_ponta_de_um_pedaco(self):
        """Um trecho que acaba junto com o pedaco (num corte) muda o fim dele; o corte fica onde estava."""
        ped = [[0.0, 52.0, 0.0], [52.0, 90.0, 32.0]]
        x = {"trilha": 0, "ini": 50.0, "fim": 52.0, "d": -0.037}
        p = al.pedacos_com_micro(ped, 1.0, [x])
        self.assertEqual([[round(v, 6) for v in q] for q in p], [[0.0, 50.0, 0.0], [50.0, 52.0, 50.037],
                                                               [52.0, 90.0, 32.0]])

    def test_com_velocidade(self):
        x = {"trilha": 0, "ini": 10.0, "fim": 12.0, "d": 0.02}
        p = al.pedacos_com_micro([[1.0, 30.0, 0.0]], 0.5, [x])        # tempo_master = (t - 1) * 0.5
        self.assertAlmostEqual(p[1][2], (10.0 - 1.02) * 0.5, places=9)
        self.assertAlmostEqual(p[2][2], (12.0 - 1.0) * 0.5, places=9)


def sem_micro(*_a, **_k):
    """Como a 1.6: o alinhamento sem a etapa dos trechos curtos deslocados."""
    return [], []


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestCorrecaoPelaConferencia(Caso):
    """Uma sincronia feita sem os micro-cortes (um projeto da 1.6): a conferencia acusa, a causa e a correcao."""
    INICIO, INI, FIM, D = 2.0, 22.0, 27.0, 0.037

    @classmethod
    def setUpClass(cls):
        mus = sinais.musica(50.0, SR_M, semente=12)
        som = sinais.som_de_clipe(deslocar(mus, cls.INI, cls.FIM, cls.D), SR_M, cls.INICIO, 54.0, sr=SR_C,
                                  ruido_db=-45.0, wow_ms=0.0)
        cls.preparar(mus, som, 54.0)

    def sincronia_antiga(self):
        orig = al.micro_desvios
        al.micro_desvios = sem_micro
        try:
            r = core.detectar(self.clipe, 0, self.flac, 0, fluxo_da_faixa="musica")
        finally:
            al.micro_desvios = orig
        d = self.musica()
        self.sincronizar(d, r)
        return d

    def test_acusa_acha_a_causa_e_corrige(self):
        d = self.sincronia_antiga()
        self.assertIsNone(d.trechos)                                  # um pedaco so (nenhum corte de edicao)
        saida, pos, ref, _idi, _reg = self.gerar(d, "antiga.mkv")
        c = core.conferir_musica(saida, pos, ref, self.ferr)
        self.assertTrue(c["fora"], c)                                 # a 1.6 acusava, sem dizer o que fazer
        # (o clipe esta ADIANTADO ali: a master, atrasada 37 ms em relacao a ele; so dentro do trecho)
        self.assertTrue(all(abs(ms - 37.0) < 1.5 and self.INI < t < self.INICIO + self.FIM for t, ms in c["fora"]),
                        c["fora"])
        prop = core.micro_desvios_da_musica(self.film, 0, d)
        self.assertEqual(len(prop["achados"]), 1)
        x = prop["achados"][0]
        self.assertLess(abs(x["ini"] - (self.INICIO + self.INI)), 0.05)
        self.assertLess(abs(x["fim"] - (self.INICIO + self.FIM)), 0.05)
        self.assertLess(abs(x["d"] + self.D), 0.0015)
        self.assertEqual([c_["tipo"] for c_ in prop["cortes"]], ["micro", "micro"])
        self.assertEqual(len(prop["trechos"]), 3)
        # uma correcao medida com outra sincronia nao entra
        outra = core.Dublagem(**vars(d))
        outra.atraso_ms += 5
        self.assertFalse(core.aplicar_micro(outra, prop))
        self.assertTrue(core.aplicar_micro(d, prop))
        self.assertEqual(len(d.trechos), 3)
        self.assertEqual(len(d.relatorio["cortes"]), 2)
        core.aplicar_pontas(d, core.medir_pontas(self.film, 0, d))
        saida2, pos2, ref2, _i, _r = self.gerar(d, "corrigida.mkv")
        c2 = core.conferir_musica(saida2, pos2, ref2, self.ferr)
        self.assertTrue(c2["ok"])
        self.assertEqual(c2["fora"], [], c2["fora"])
        self.assertLess(max(abs(c2["min_ms"]), abs(c2["max_ms"])), 1.0, c2)
        # sem o trecho deslocado, a correcao nao acha nada (nao inventa micro-cortes)
        self.assertEqual(core.micro_desvios_da_musica(self.film, 0, d)["trechos"], None)


@unittest.skipUnless(TEM_FFMPEG and TEM_QT, "precisa do FFmpeg e do PySide6")
class TestJanelaCorrigePelaConferencia(Caso):
    """Pela janela: gerar -> a conferencia acha a musica fora -> a causa e a correcao -> um clique -> arquivo certo."""
    INICIO, INI, FIM, D = 2.0, 22.0, 27.0, 0.037

    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        mus = sinais.musica(50.0, SR_M, semente=12)
        som = sinais.som_de_clipe(deslocar(mus, cls.INI, cls.FIM, cls.D), SR_M, cls.INICIO, 54.0, sr=SR_C,
                                  ruido_db=-45.0, wow_ms=0.0)
        cls.preparar(mus, som, 54.0)
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(cls.pasta, "config"))

    def setUp(self):
        self.avisos, self.erros, self.perguntas = [], [], []
        self._orig = (QMessageBox.information, QFileDialog.getSaveFileName, al.micro_desvios)
        QMessageBox.information = staticmethod(lambda *a, **k: self.avisos.append(a[2] if len(a) > 2 else ""))
        self.j = self.gui.Janela()
        self.j.erro = lambda titulo, detalhe, **_kw: self.erros.append((titulo, detalhe, _kw))
        self.j._confirmar = lambda texto: True
        self.j._perguntar_cortes = lambda r, linhas: "aplicar"
        self.resposta = True
        self.j._perguntar_correcao = lambda linhas, saida, resumo: (self.perguntas.append(linhas), self.resposta)[1]
        self.j.show()
        self.j._carregar_filme(self.clipe)
        self.esperar(lambda: self.j.film is not None)

    def tearDown(self):
        QMessageBox.information, QFileDialog.getSaveFileName, al.micro_desvios = self._orig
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

    def detectar_como_a_16(self):
        """A sincronia de um projeto da 1.6 (sem a etapa dos trechos curtos)."""
        j = self.j
        al.micro_desvios = sem_micro
        j._adicionar_arquivos([self.flac], escolha={"fluxo": "musica", "idioma": "ger", "pontas": "auto",
                                                    "idioma_no_clipe": True})
        d = j.dubs[0]
        j.acao_detectar()
        self.assertTrue(self.esperar(lambda: not j._ocupado() and (d.pontas_sinc or d.status)), "nao detectou")
        self.assertTrue(self.esperar(lambda: not j._ocupado()), "as medidas nao terminaram")
        al.micro_desvios = self._orig[2]
        return d

    def gerar(self, nome):
        j = self.j
        saida = os.path.join(self.pasta, nome)
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        j.acao_gerar(False)
        self.assertTrue(self.esperar(lambda: not j._ocupado() and not j._fila), "a geracao nao terminou")
        return saida

    def test_um_clique_corrige_e_gera_de_novo(self):
        d = self.detectar_como_a_16()
        self.assertIsNone(d.trechos)
        saida = self.gerar("janela_micro.mkv")
        self.assertEqual(len(self.perguntas), 1)                     # a causa e a correcao foram mostradas
        self.assertTrue(any("37" in linha for linha in self.perguntas[0]), self.perguntas)
        self.assertEqual(self.erros, [])                             # corrigido: nenhuma janela de erro
        self.assertEqual(len(d.trechos), 3)                           # a correcao foi para a musica da lista
        registro = self.j.txt_log.toPlainText()
        self.assertIn("Gerando de novo, no mesmo arquivo, com a correção", registro)
        self.assertIn("Correção conferida no arquivo gerado de novo", registro)
        self.assertTrue(any("Arquivo final gerado" in a for a in self.avisos), self.avisos)
        c = core.conferir_musica(saida, 0, 1, self.ferr)
        self.assertEqual(c["fora"], [], c)

    def test_recusar_a_correcao_nao_abre_janela_de_erro(self):
        self.resposta = False
        d = self.detectar_como_a_16()
        self.gerar("janela_micro_recusada.mkv")
        self.assertEqual(len(self.perguntas), 1)
        self.assertEqual(self.erros, [])                             # a pessoa ja viu o problema e a solucao
        self.assertIsNone(d.trechos)
        self.assertIn("Correção não aplicada", self.j.txt_log.toPlainText())


@unittest.skipUnless(TEM_QT, "precisa do PySide6")
class TestJanelaDeErroDizOQueFazer(unittest.TestCase):
    """Sem correcao possivel, a janela de erro mostra o que fazer (antes, so 'nao publique', e o resto escondido)."""

    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")

    def test_texto_visivel_com_o_que_fazer(self):
        j = self.gui.Janela()
        try:
            erros = []
            j.erro = lambda titulo, detalhe, **kw: erros.append((titulo, detalhe, kw))
            c = {"ok": True, "fora": [(138.4, -36.9), (140.4, -36.9)], "janelas": 274, "sem_musica": 4, "n": 270,
                 "min_ms": -36.9, "max_ms": 0.2, "mediana_ms": 0.0}
            sinc = [("Malaria! - You You", c, {"achados": [], "trechos": None, "cortes": [], "sinc": ""}, None)]
            j._problema_na_conferencia("/tmp/x.mkv", [], sinc, ["linha grave"], "resumo")
            self.assertEqual(len(erros), 1)
            titulo, detalhe, kw = erros[0]
            self.assertIn("confira antes de publicar", titulo)
            self.assertIn("O que fazer", kw["visivel"])              # visivel, nao escondido nos detalhes
            self.assertIn("Emendas", kw["visivel"])
            self.assertIn("não achei nada que desse para provar", kw["visivel"])
            self.assertEqual(kw["abrir"], "/tmp/x.mkv")
            self.assertIn("Conferência completa", detalhe)
        finally:
            j.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
