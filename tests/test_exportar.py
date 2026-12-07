# SPDX-License-Identifier: MIT
"""
1.6.6: exportar so o audio sincronizado (FLAC, WAV ou o formato original), sem o video. A amostra 0 do arquivo e o
instante 0 do filme; o atraso vira silencio (ou corte) contado em amostras; tudo conferido amostra por amostra.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import EternalDub_core as core      # noqa: E402
import sinais                       # noqa: E402


def sondar(caminho):
    import json
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_name,sample_fmt,bits_per_raw_sample,bits_per_sample,start_time:stream_tags:"
                        "format_tags", "-of", "json", caminho], stdout=subprocess.PIPE, check=True,
                       stdin=subprocess.DEVNULL)
    return json.loads(p.stdout.decode("utf-8"))


class TestFormato(unittest.TestCase):
    def test_formato_pela_extensao(self):
        self.assertEqual(core.formato_do_caminho("a.FLAC"), "flac")
        self.assertEqual(core.formato_do_caminho("a.wav"), "wav")
        self.assertEqual(core.formato_do_caminho("a.mka"), "original")
        self.assertIsNone(core.formato_do_caminho("a.mp3"))

    def test_bits(self):
        self.assertEqual(core.bits_da_exportacao({"codec": "flac", "bits": 16}), 16)
        self.assertEqual(core.bits_da_exportacao({"codec": "flac", "bits": 24}), 24)
        self.assertEqual(core.bits_da_exportacao({"codec": "pcm_s16le", "bits": 16}), 16)
        self.assertEqual(core.bits_da_exportacao({"codec": "truehd", "bits": 24}), 24)
        self.assertEqual(core.bits_da_exportacao({"codec": "pcm_s32le", "bits": 32}), 32)
        for codec in ("ac3", "eac3", "dts", "aac", "mp3", "opus"):             # com perdas: 24 bits
            self.assertEqual(core.bits_da_exportacao({"codec": codec, "bits": 0}), 24, codec)


@unittest.skipUnless(shutil.which("ffmpeg"), "precisa do FFmpeg")
class TestExportar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_exportar_")
        cls.ferr = core.achar_ferramentas()
        cls.film = core.sondar_arquivo(sinais.filme_com_video(p, "filme", sinais.tons(20.0, semente=1)))
        cls.x = sinais.tons(18.0, base=600.0, semente=2)
        cls.dub = sinais.dublagem_flac(p, "dub", cls.x)
        cls.ac3 = os.path.join(p, "dub_ac3.mka")
        sinais.codificar(os.path.join(p, "dub.wav"), cls.ac3, "-c:a", "ac3", "-b:a", "192k")
        cls.src = sinais.decodificar(cls.dub)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def exportar(self, arq, atraso, formato, nome, **kw):
        d = core.Dublagem(arquivo=arq, faixa=0, nome="Dublagem PT-BR", idioma="pt-BR", atraso_ms=atraso, **kw)
        saida = os.path.join(self.pasta, nome)
        msgs = []
        r = core.exportar_audio(self.film, d, saida, formato, self.ferr, msgs.append)
        self.assertTrue(os.path.isfile(saida))
        return r, saida

    def test_flac_atraso_positivo_vira_silencio_exato(self):
        r, saida = self.exportar(self.dub, 700, "flac", "pos.flac")
        self.assertTrue(r["conferido"])
        self.assertEqual((r["bits"], r["amostras_atraso"]), (16, 33600))
        y = sinais.decodificar(saida)
        self.assertEqual(len(y), 33600 + len(self.src))
        self.assertEqual(np.abs(y[:33600]).max(), 0.0)
        np.testing.assert_array_equal(y[33600:], self.src)                     # identico, amostra por amostra
        info = sondar(saida)
        self.assertEqual(info["streams"][0]["codec_name"], "flac")
        tags = {k.lower(): v for k, v in info["format"].get("tags", {}).items()}
        self.assertEqual(tags.get("title"), "Dublagem PT-BR")

    def test_wav_atraso_negativo_corta_o_comeco(self):
        r, saida = self.exportar(self.dub, -300, "wav", "neg.wav")
        self.assertTrue(r["conferido"])
        self.assertEqual(r["amostras_atraso"], -14400)
        y = sinais.decodificar(saida)
        np.testing.assert_array_equal(y, self.src[14400:])
        self.assertEqual(sondar(saida)["streams"][0]["codec_name"], "pcm_s16le")

    def test_fonte_com_perdas_vai_em_24_bits(self):
        for formato, ext, codec in (("flac", "flac", "flac"), ("wav", "wav", "pcm_s24le")):
            r, saida = self.exportar(self.ac3, 1234, formato, "ac3." + ext)
            self.assertTrue(r["conferido"], formato)
            self.assertEqual((r["bits"], r["amostras_atraso"]), (24, 59232))
            self.assertEqual(sondar(saida)["streams"][0]["codec_name"], codec)
        a = sinais.decodificar(os.path.join(self.pasta, "ac3.flac"))
        b = sinais.decodificar(os.path.join(self.pasta, "ac3.wav"))
        np.testing.assert_array_equal(a, b)                                     # FLAC e WAV: as mesmas amostras

    def test_original_copia_exata(self):
        r, saida = self.exportar(self.ac3, 450, "original", "orig.mka")
        self.assertTrue(r["conferido"] and r["copia_exata"])
        st = sondar(saida)["streams"][0]
        self.assertEqual(st["codec_name"], "ac3")
        self.assertAlmostEqual(float(st["start_time"]), 0.45, places=3)
        self.assertEqual(st["tags"].get("language"), "por")
        self.assertEqual(core._hashes(saida, ["0:a:0"], self.ferr), core._hashes(self.ac3, ["0:a:0"], self.ferr))

    def test_original_atraso_negativo(self):
        r, saida = self.exportar(self.dub, -300, "original", "orig_neg.mka")
        self.assertFalse(r["copia_exata"])
        self.assertTrue(r["conferido"])                     # 1.6.7: os pacotes depois do corte sao conferidos
        st = sondar(saida)["streams"][0]
        self.assertEqual(st["codec_name"], "flac")
        # a copia corta no quadro seguinte (4608 amostras = 96 ms): 300 -> 384 ms; o resto (84 ms) fica no inicio
        self.assertAlmostEqual(float(st["start_time"]), 0.084, places=3)

    def test_wav_em_ponto_flutuante_vai_igual(self):
        """1.6.7: WAV float (Audacity) -> WAV float com as mesmas amostras; no FLAC, 24 bits e um aviso."""
        flt = os.path.join(self.pasta, "dub_float.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", self.dub, "-af", "volume=0.731", "-c:a", "pcm_f32le",
                        flt], check=True, stdin=subprocess.DEVNULL)
        r, saida = self.exportar(flt, 250, "wav", "float.wav")
        self.assertTrue(r["conferido"] and r["exata"] and r["flutuante"])
        self.assertEqual((r["bits"], r["aviso"]), (32, ""))
        self.assertEqual(sondar(saida)["streams"][0]["codec_name"], "pcm_f32le")
        y, x = sinais.decodificar(saida), sinais.decodificar(flt)
        self.assertEqual(len(y), 12000 + len(x))
        np.testing.assert_array_equal(y[12000:], x)                             # bit a bit
        r, saida = self.exportar(flt, 250, "flac", "float.flac")
        self.assertTrue(r["conferido"])
        self.assertFalse(r["exata"])
        self.assertEqual(r["bits"], 24)
        self.assertIn("24 bits", r["aviso"])

    def test_so_conferido_recebe_o_nome(self):
        """1.6.7: conferencia que falha deixa _NAO_CONFERIDO no nome; um arquivo que ja existia nao e apagado."""
        saida = os.path.join(self.pasta, "ja_existia.flac")
        with open(saida, "wb") as f:
            f.write(b"bom")
        d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Dub", idioma="por", atraso_ms=100)
        original = core._md5_pcm
        chamadas = []

        def md5_errado(*a, **k):
            chamadas.append(1)
            return original(*a, **k) + ("x" if len(chamadas) == 1 else "")
        core._md5_pcm = md5_errado
        try:
            with self.assertRaises(RuntimeError) as cm:
                core.exportar_audio(self.film, d, saida, "flac", self.ferr)
        finally:
            core._md5_pcm = original
        self.assertIn("ja_existia_NAO_CONFERIDO.flac", str(cm.exception))
        self.assertTrue(os.path.isfile(os.path.join(self.pasta, "ja_existia_NAO_CONFERIDO.flac")))
        with open(saida, "rb") as f:
            self.assertEqual(f.read(), b"bom")
        self.assertFalse(os.path.exists(os.path.join(self.pasta, "ja_existia.parcial.flac")))

    def test_cancelar_no_meio_nao_deixa_arquivo(self):
        saida = os.path.join(self.pasta, "cancelado.wav")
        d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Dub", idioma="por", atraso_ms=100)
        original = core._md5_pcm

        def cancela(*a, **k):
            raise core.Cancelado()
        core._md5_pcm = cancela
        try:
            with self.assertRaises(core.Cancelado):
                core.exportar_audio(self.film, d, saida, "wav", self.ferr)
        finally:
            core._md5_pcm = original
        self.assertEqual([n for n in os.listdir(self.pasta) if n.startswith("cancelado")], [])

    def test_faixa_montada(self):
        """Com correcao de velocidade a faixa e montada (FLAC na linha do tempo do filme) e exportada dela."""
        r, saida = self.exportar(self.dub, 500, "flac", "vel.flac", atempo=1.001)
        self.assertTrue(r["montada"] and r["conferido"])
        self.assertEqual(r["amostras_atraso"], 0)
        r2, saida2 = self.exportar(self.dub, 500, "original", "vel.mka", atempo=1.001)
        self.assertTrue(r2["montada"] and r2["conferido"])
        np.testing.assert_array_equal(sinais.decodificar(saida), sinais.decodificar(saida2))

    def test_mesma_faixa_do_mkv_gerado(self):
        """O FLAC exportado tem as mesmas amostras que a faixa dentro do MKV que o EternalDub gera."""
        for k, (atraso, atempo) in enumerate(((-250, 0.999), (480, 1.0))):     # montada / copia exata com atraso
            d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Dub", idioma="por", atraso_ms=atraso, atempo=atempo)
            mkv = os.path.join(self.pasta, "gerado%d.mkv" % k)
            core.montar(self.film, [d], mkv, False, self.ferr, lambda m: None, lambda v: None)
            saida = os.path.join(self.pasta, "igual%d.flac" % k)
            core.exportar_audio(self.film, d, saida, "flac", self.ferr)
            a = sinais.decodificar(saida)
            b = sinais.decodificar(mkv, pos=1)
            n = min(len(a), len(b))
            self.assertGreater(n, 17 * 48000)
            np.testing.assert_array_equal(a[:n], b[:n])


try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False


@unittest.skipUnless(TEM_QT and shutil.which("ffmpeg"), "precisa do PySide6 e do FFmpeg")
class TestExportarNaJanela(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_exportar_gui_")
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(p, "config"))
        cls.filme = sinais.filme_com_video(p, "filme", sinais.tons(15.0, semente=3))
        cls.dub = sinais.dublagem_flac(p, "dub", sinais.tons(15.0, base=500.0, semente=4))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def _janela(self):
        j = self.gui.Janela()
        self.erros, self.avisos = [], []
        j.erro = lambda titulo, detalhe, **_kw: self.erros.append((titulo, detalhe))
        j.aviso = lambda texto, **_kw: self.avisos.append(texto)
        return j

    def _exportar(self, j, saida, filtro, escolher):
        """Abre Montar > Exportar so o audio; `escolher(dlg)` faz as escolhas na janela (sem mostra-la)."""
        info = QMessageBox.information
        QMessageBox.information = staticmethod(lambda *a, **k: self.avisos.append(a[2]))
        original = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, filtro))
        exec_ = self.gui.EscolherExportacao.exec
        vistas = []

        def falso_exec(dlg):
            vistas.append([dlg.cmb_faixa.itemText(i) for i in range(dlg.cmb_faixa.count())])
            escolher(dlg)
            return True
        self.gui.EscolherExportacao.exec = falso_exec
        try:
            self.assertTrue(j.a_exportar_audio.isEnabled())
            j.acao_exportar_audio()
            fim = time.monotonic() + 120
            while time.monotonic() < fim and j._ocupado():
                QApplication.processEvents()
                time.sleep(0.02)
            QApplication.processEvents()
        finally:
            QFileDialog.getSaveFileName = original
            QMessageBox.information = info
            self.gui.EscolherExportacao.exec = exec_
        return vistas

    def test_exporta_a_faixa_selecionada(self):
        j = self._janela()
        saida = os.path.join(self.pasta, "so_audio")                       # sem extensao: vale o formato escolhido
        try:
            j._carregar_filme(self.filme)
            j._adicionar_arquivos([self.dub], escolha=sinais.ESCOLHA_DUB)
            j.tab.selectRow(0)
            QApplication.processEvents()
            j.dubs[0].atraso_ms = 250

            def escolher(dlg):                                             # a dublagem ja vem marcada
                self.assertEqual(dlg.escolha()[0], ("dub", 0))
                dlg.cmb_formato.setCurrentIndex(dlg.cmb_formato.findData("wav"))
            vistas = self._exportar(j, saida, "WAV (*.wav)", escolher)
            self.assertEqual(len(vistas[0]), 2)                            # a faixa do filme e a dublagem
            self.assertEqual(self.erros, [])
            self.assertTrue(os.path.isfile(saida + ".wav"))
            self.assertTrue(any("12000 amostras" in a for a in self.avisos), self.avisos)
            y = sinais.decodificar(saida + ".wav")
            self.assertEqual(len(y), 12000 + 15 * 48000)
        finally:
            j.player.parar(silencioso=True)
            j.close()
            j.carregador.encerrar()

    def test_so_o_filme_aberto_tambem_exporta(self):
        """1.6.8: sem nenhuma dublagem, a acao fica ligada e exporta uma faixa do proprio filme."""
        j = self._janela()
        saida = os.path.join(self.pasta, "faixa_do_filme.flac")
        try:
            j._carregar_filme(self.filme)
            QApplication.processEvents()
            def escolher(dlg):                                             # so ha a faixa do filme
                self.assertEqual(dlg.escolha()[0], ("filme", 0))
                dlg.cmb_formato.setCurrentIndex(dlg.cmb_formato.findData("flac"))
            vistas = self._exportar(j, saida, "FLAC (*.flac)", escolher)
            self.assertEqual(len(vistas[0]), 1)
            self.assertEqual(self.erros, [])
            self.assertTrue(os.path.isfile(saida))
            self.assertTrue(np.array_equal(sinais.decodificar(saida), sinais.decodificar(self.filme)))
        finally:
            j.player.parar(silencioso=True)
            j.close()
            j.carregador.encerrar()


if __name__ == "__main__":
    unittest.main()
