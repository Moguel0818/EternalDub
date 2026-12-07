# SPDX-License-Identifier: MIT
"""
1.6.2: PROPORCAO DA IMAGEM. Um clipe de TV/VHS (4:3) que chegou esticado em 16:9 volta ao 4:3 so pela marcacao do
MKV: nada e recodificado (os pacotes de video saem identicos), a conferencia le a proporcao de volta, e ela passa
para um MP4 feito depois. A capa embutida nao e mexida; o projeto guarda a escolha; a janela tem a caixinha.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import EternalDub_core as core

TEM_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
try:
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False


class TestNormalizar(unittest.TestCase):
    def test_formas_de_escrever(self):
        casos = {"4:3": "4:3", "4/3": "4:3", "4x3": "4:3", " 4 : 3 ": "4:3", "1.333": "4:3", "1,33": "4:3",
                 "16:9": "16:9", "1.7778": "16:9", "1,85:1": "1.85:1", "1.85": "1.85:1", "239:100": "2.39:1",
                 "2.35": "47:20", "5:4": "5:4"}
        for texto, esperado in casos.items():
            self.assertEqual(core.normalizar_proporcao(texto), esperado, texto)

    def test_invalidas(self):
        for texto in ("", None, "0:1", "N/A", "abc", "4:0", "10:1", "1:5", "-4:3"):
            self.assertEqual(core.normalizar_proporcao(texto), "", texto)

    def test_para_o_ffmpeg_so_inteiros(self):
        self.assertEqual([core.proporcao_ffmpeg(p) for p in ("4:3", "16:9", "1.85:1", "2.39:1", "", "x")],
                         ["4:3", "16:9", "37:20", "239:100", "", ""])
        self.assertAlmostEqual(core.valor_proporcao("4:3"), 4 / 3)

    def test_capa_nao_recebe_a_proporcao(self):
        film = core.Arquivo(caminho="/x/clipe.mkv", duracao=10.0, faixas=[
            core.Faixa(idx=0, tipo="video", codec="h264", pos=0, largura=1920, altura=1080, proporcao="16:9"),
            core.Faixa(idx=1, tipo="audio", codec="aac", canais=2, pos=0),
            core.Faixa(idx=2, tipo="video", codec="mjpeg", pos=1, disposicao={"attached_pic": 1})])
        org = core.Organizacao(manter={0, 1, 2}, proporcao="4:3")
        cmd = core.comando_ffmpeg(film, [], "/x/saida.mkv", False, core.achar_ferramentas(), tempfile.gettempdir(),
                                  lambda m: None, None, org, [])
        aspect = [(cmd[i], cmd[i + 1]) for i, a in enumerate(cmd) if a.startswith("-aspect")]
        self.assertEqual(aspect, [("-aspect:v:0", "4:3")])
        org.proporcao = ""
        cmd = core.comando_ffmpeg(film, [], "/x/saida.mkv", False, core.achar_ferramentas(), tempfile.gettempdir(),
                                  lambda m: None, None, org, [])
        self.assertFalse(any(a.startswith("-aspect") for a in cmd))

    def test_projeto_guarda(self):
        pasta = tempfile.mkdtemp()
        try:
            p = os.path.join(pasta, "x.eternaldub")
            core.salvar_projeto(p, "/x/clipe.mkv", 0, [], None, [], core.Organizacao(proporcao="4/3"))
            self.assertEqual(core.abrir_projeto(p)["proporcao"], "4:3")
            core.salvar_projeto(p, "/x/clipe.mkv", 0, [], None, [], core.Organizacao())
            self.assertEqual(core.abrir_projeto(p)["proporcao"], "")
        finally:
            shutil.rmtree(pasta, ignore_errors=True)


def gerar_clipe(caminho, codec):
    """Clipe 16:9 de 3 s (imagem 640x360, pixels quadrados), com som."""
    v = {"h264": ["-c:v", "libx264", "-x264-params", "sar=1/1", "-pix_fmt", "yuv420p"],
         "vp9": ["-c:v", "libvpx-vp9", "-b:v", "300k"]}[codec]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:d=3:r=25", "-f", "lavfi",
                    "-i", "sine=d=3"] + v + ["-c:a", "aac", "-shortest", caminho], check=True)


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestNoArquivo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_prop_")
        cls.ferr = core.achar_ferramentas()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def gerar(self, codec, proporcao):
        clipe = os.path.join(self.pasta, "clipe_%s.mkv" % codec)
        if not os.path.isfile(clipe):
            gerar_clipe(clipe, codec)
        film = core.sondar_arquivo(clipe)
        self.assertEqual(core.video_principal(film).proporcao, "16:9")
        saida = os.path.join(self.pasta, "saida_%s_%s.mkv" % (codec, proporcao.replace(":", "x") or "igual"))
        core.montar(film, [], saida, False, self.ferr, lambda m: None, lambda p: None,
                    org=core.Organizacao(proporcao=proporcao))
        return film, saida

    def test_4x3_sem_recodificar(self):
        for codec in ("h264", "vp9"):
            film, saida = self.gerar(codec, "4:3")
            c = core.conferir_proporcao(saida, "4:3")
            self.assertTrue(c["ok"], (codec, c))
            v = core.video_principal(core.sondar_arquivo(saida))
            self.assertEqual((v.largura, v.altura, v.proporcao), (640, 360, "4:3"))     # a imagem e a mesma
            integridade = core.verificar_integridade(film, saida, self.ferr, lambda m: None, lambda p: None)
            self.assertTrue(all(ok for _nome, ok in integridade), integridade)          # pacotes identicos

    def test_cinema_e_sem_escolha(self):
        _film, saida = self.gerar("h264", "1.85:1")
        self.assertTrue(core.conferir_proporcao(saida, "1.85:1")["ok"])
        _film, saida = self.gerar("h264", "")
        self.assertIsNone(core.conferir_proporcao(saida, ""))
        self.assertEqual(core.video_principal(core.sondar_arquivo(saida)).proporcao, "16:9")

    def test_passa_para_um_mp4_e_para_um_remux(self):
        _film, saida = self.gerar("h264", "4:3")
        mp4 = os.path.join(self.pasta, "site.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", saida, "-map", "0:v:0", "-c:v", "libx264", "-preset",
                        "ultrafast", mp4], check=True)
        self.assertEqual(core.video_principal(core.sondar_arquivo(mp4)).proporcao, "4:3")
        remux = os.path.join(self.pasta, "remux.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", saida, "-map", "0", "-c", "copy", remux], check=True)
        self.assertEqual(core.video_principal(core.sondar_arquivo(remux)).proporcao, "4:3")


@unittest.skipUnless(TEM_FFMPEG and TEM_QT, "precisa do FFmpeg e do PySide6")
class TestJanela(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_prop_gui_")
        cls.clipe = os.path.join(cls.pasta, "clipe.mkv")
        gerar_clipe(cls.clipe, "h264")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def setUp(self):
        self.j = self.gui.Janela()
        self.j.show()
        self.j._carregar_filme(self.clipe)
        fim = time.monotonic() + 30
        while self.j.film is None and time.monotonic() < fim:
            self.app.processEvents()
            time.sleep(0.02)
        self._orig = QInputDialog.getText

    def tearDown(self):
        QInputDialog.getText = self._orig
        self.j.close()
        self.app.processEvents()

    def test_caixinha(self):
        c = self.j.cmb_proporcao
        self.assertIn("16:9", c.itemText(0))                       # como no arquivo, com a proporcao dele
        self.assertEqual(c.itemData(0), "")
        self.j._ao_escolher_proporcao(c.findData("4:3"))
        self.assertEqual((self.j.proporcao, self.j._organizacao().proporcao), ("4:3", "4:3"))
        self.assertIn("Proporção da imagem no arquivo final: 4:3", self.j.txt_log.toPlainText())
        QInputDialog.getText = staticmethod(lambda *a, **k: ("2,35", True))      # "Outra..."
        self.j._ao_escolher_proporcao(c.findData("?"))
        self.assertEqual(self.j.proporcao, "47:20")
        self.assertEqual(c.currentData(), "47:20")
        avisos = []
        self.j.aviso = avisos.append
        QInputDialog.getText = staticmethod(lambda *a, **k: ("largo", True))
        self.j._ao_escolher_proporcao(c.findData("?"))
        self.assertEqual(self.j.proporcao, "47:20")                 # invalida: fica a de antes, com aviso
        self.assertTrue(avisos)
        self.j._ao_escolher_proporcao(0)
        self.assertEqual(self.j.proporcao, "")

    def test_gerar_confere_a_proporcao(self):
        j = self.j
        saida = os.path.join(self.pasta, "janela_4x3.mkv")
        avisos, erros = [], []
        orig = (QFileDialog.getSaveFileName, QMessageBox.information)
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        QMessageBox.information = staticmethod(lambda *a, **k: avisos.append(a[2] if len(a) > 2 else ""))
        j.erro = lambda titulo, detalhe, **kw: erros.append(titulo)
        j._confirmar = lambda texto: True                   # (faixas sem idioma: gerar assim mesmo)
        try:
            j._ao_escolher_proporcao(j.cmb_proporcao.findData("4:3"))
            j.acao_gerar(False)
            fim = time.monotonic() + 120
            while (j._ocupado() or j._fila) and time.monotonic() < fim:
                self.app.processEvents()
                time.sleep(0.02)
        finally:
            QFileDialog.getSaveFileName, QMessageBox.information = orig
        self.assertEqual(erros, [])
        self.assertIn("proporção da imagem gravada e conferida no arquivo: 4:3", j.txt_log.toPlainText())
        self.assertEqual(core.video_principal(core.sondar_arquivo(saida)).proporcao, "4:3")

    def test_filme_novo_volta_ao_original(self):
        self.j._ao_escolher_proporcao(self.j.cmb_proporcao.findData("4:3"))
        self.j._novo_filme_na_saida()
        self.assertEqual(self.j.proporcao, "")
        self.assertEqual(self.j.cmb_proporcao.currentIndex(), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
