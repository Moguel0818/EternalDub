# SPDX-License-Identifier: MIT
"""
1.4.1: a ordem das faixas DENTRO do arquivo e o que muda entre versoes do FFmpeg.

O defeito: no FFmpeg 7 ou mais novo, os anexos do filme (fontes, a capa de um video baixado da internet) copiados
com -map 0:t faziam o FFmpeg ler o filme inteiro antes das outras entradas, e a dublagem/musica ia parar no fim do
arquivo: o Kodi nao achava a faixa e o VLC pulava para o fim ao trocar de faixa. Estes testes tambem passam no
FFmpeg 6.x (que nao tinha o defeito); rode-os com um FFmpeg novo no PATH para conferir de verdade (o GitHub faz
isso no fluxo "Testes").
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

import sinais
from sinais import SR
import EternalDub_core as core

try:
    import EternalDub_audio as audio
except Exception:                                   # pragma: no cover
    audio = None

TEM_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
FONTE = b"\x00\x01\x00\x00" + bytes(range(256)) * 3     # "fonte" anexada (o conteudo tem de chegar igual)


def anexos(caminho):
    return [(a.nome_arquivo, a.mime) for a in core.anexos_do_arquivo(core.sondar_arquivo(caminho))]


def bytes_do_anexo(caminho, pasta):
    alvo = os.path.join(pasta, "anexo_extraido.bin")
    if os.path.exists(alvo):
        os.remove(alvo)
    subprocess.run(["ffmpeg", "-v", "quiet", "-y", "-dump_attachment:t:0", alvo, "-i", caminho],
                   stdin=subprocess.DEVNULL)          # termina com "sem saida": normal
    with open(alvo, "rb") as f:
        return f.read()


class TestStreamhash(unittest.TestCase):
    """A verificacao de integridade le o formato streamhash do FFmpeg, que mudou nas versoes novas."""
    H = ["8ac9a3f31f7c8a3ed58b5b5a3610247b", "6e8a75dc64d515ff140977256d0d0c48"]

    def test_formato_ate_o_8_1(self):
        self.assertEqual(core.ler_streamhash("0,v,MD5=8ac9a3f31f7c8a3ed58b5b5a3610247b\n"
                                             "1,a,MD5=6E8A75DC64D515FF140977256D0D0C48\n"), self.H)

    def test_formato_novo(self):
        texto = ("#format: stream checksums\n#version: 2\n#hash: MD5\n"
                 "#extradata 0,                              42, 0786f33afdcd119c44cd4b8bba9028ad\n"
                 "#software: Lavf63.18.100\n#tb 0: 1/1000\n#media_type 0: video\n#stream#, size, hash\n"
                 "0,     5130915, 8ac9a3f31f7c8a3ed58b5b5a3610247b\n1,    53745422, 6e8a75dc64d515ff140977256d0d0c48\n")
        self.assertEqual(core.ler_streamhash(texto), self.H)


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestAnexos(unittest.TestCase):
    """Filme com anexo + dublagem de outro arquivo: tudo lado a lado e o anexo igual ao original."""

    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_ordem_")
        cls.ferr = core.achar_ferramentas()
        fonte = os.path.join(cls.pasta, "fonte.ttf")
        with open(fonte, "wb") as f:
            f.write(FONTE)
        cls.film = sinais.filme_com_video(cls.pasta, "filme", sinais.tons(40.0, semente=11), anexo=(fonte, "font/ttf"))
        cls.dub = sinais.dublagem_flac(cls.pasta, "dub", sinais.tons(40.0, base=600.0, semente=12))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def test_comando_usa_attach_e_nao_mapeia_anexos(self):
        film = core.sondar_arquivo(self.film)
        self.assertEqual(anexos(self.film), [("fonte.ttf", "font/ttf")])
        tmp = tempfile.mkdtemp(dir=self.pasta)
        cmd = core.comando_ffmpeg(film, [], os.path.join(self.pasta, "x.mkv"), False, self.ferr, tmp, lambda m: None)
        self.assertFalse([a for a in cmd if a.startswith("0:t")], cmd)       # -map 0:t? era o defeito
        self.assertIn("-attach", cmd)

    def montar_e_conferir(self, dubs, nome):
        film = core.sondar_arquivo(self.film)
        saida = os.path.join(self.pasta, nome)
        core.montar(film, dubs, saida, False, self.ferr, lambda m: None, lambda v: None)
        atras = core.entrelacamento(saida, self.ferr)
        self.assertLess(max(atras.values()), 1.0, atras)                    # todas as faixas lado a lado
        self.assertEqual(anexos(saida), [("fonte.ttf", "font/ttf")])
        self.assertEqual(bytes_do_anexo(saida, self.pasta), FONTE)
        return saida

    def test_copia_com_atraso(self):
        self.montar_e_conferir([core.Dublagem(arquivo=self.dub, faixa=0, nome="Dub", idioma="por", atraso_ms=700)],
                               "copia.mkv")

    def test_trecho_por_trecho(self):
        d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Dub", idioma="por",
                          trechos=[[1.0, 20.0, 0.0], [21.0, 39.0, 19.5]])
        self.montar_e_conferir([d], "trechos.mkv")

    def test_musica_de_videoclipe(self):
        d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Musica", tipo="musica", atraso_ms=-300)
        self.montar_e_conferir([d], "musica.mkv")


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestReintercalar(unittest.TestCase):
    """Conserto de arquivos gerados com o defeito (Ferramentas > Consertar a ordem das faixas de um MKV)."""

    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_conserto_")
        cls.ferr = core.achar_ferramentas()
        cls.a = sinais.tons(20.0, sr=8000, semente=21)
        cls.b = sinais.tons(20.0, sr=8000, base=640.0, semente=22)
        faixas = [(cls.a, "por", "Original", True), (cls.b, "eng", "Outra", False)]
        cls.mal = sinais.mkv_mal_intercalado(os.path.join(cls.pasta, "mal.mkv"), faixas,
                                             anexo=("fonte.ttf", "font/ttf", FONTE), atrasada=1)
        cls.bom = sinais.mkv_mal_intercalado(os.path.join(cls.pasta, "bom.mkv"), faixas, atrasada=None)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def test_mede_o_defeito(self):
        atras = core.entrelacamento(self.mal, self.ferr)
        self.assertLess(atras[0], 1.0)
        self.assertGreater(atras[1], 15.0)                                  # a faixa 2 inteira depois da 1
        self.assertLess(max(core.entrelacamento(self.bom, self.ferr).values()), 1.0)

    def test_conserta_sem_mudar_nada(self):
        saida = os.path.join(self.pasta, "consertado.mkv")
        res = core.reintercalar(self.mal, saida, self.ferr)
        self.assertTrue(res["consertou"])
        self.assertEqual(res["fora"], [1])
        self.assertLess(max(core.entrelacamento(saida, self.ferr).values()), 1.0)
        out = core.sondar_arquivo(saida)
        self.assertEqual([(f.idioma, f.titulo, f.disposicao.get("default")) for f in out.audios],
                         [("por", "Original", 1), ("eng", "Outra", 0)])     # nomes, idiomas e marcas iguais
        self.assertEqual(anexos(saida), [("fonte.ttf", "font/ttf")])
        self.assertEqual(bytes_do_anexo(saida, self.pasta), FONTE)
        for pos in (0, 1):                                                 # o som de cada faixa, amostra a amostra
            np.testing.assert_array_equal(sinais.decodificar(self.mal, pos, 8000), sinais.decodificar(saida, pos, 8000))

    def test_arquivo_bom_fica_como_esta(self):
        saida = os.path.join(self.pasta, "nao_deve_existir.mkv")
        res = core.reintercalar(self.bom, saida, self.ferr)
        self.assertFalse(res["consertou"])
        self.assertFalse(os.path.exists(saida))

    def test_consertar_no_lugar(self):
        copia = os.path.join(self.pasta, "copia_mal.mkv")
        shutil.copyfile(self.mal, copia)
        self.assertTrue(core.consertar_no_lugar(copia, self.ferr)["consertou"])
        self.assertLess(max(core.entrelacamento(copia, self.ferr).values()), 1.0)
        self.assertFalse([n for n in os.listdir(self.pasta) if "consertando" in n])   # sem sobra


@unittest.skipUnless(TEM_FFMPEG and audio is not None, "precisa do FFmpeg")
class TestPreviaComTempoArredondado(unittest.TestCase):
    """
    FLAC com quadros de 85,33 ms (o padrao do FFmpeg 8; AAC e DTS tambem tem quadros fora de ms inteiros): o MKV
    arredonda os tempos e a busca (-ss) perde o quadro que cruza o ponto pedido. A previa do filme comeca um pouco
    antes (PRE_ROLL) para nao comecar muda, e fica alinhada dentro do arredondamento do MKV (0,5 ms).
    """

    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_previa85_")
        cls.ferr = core.achar_ferramentas()
        cls.x = sinais.tons(40.0, base=500.0, passo=23.0, semente=2)
        cls.film = sinais.filme_com_video(cls.pasta, "filme85", cls.x, flac=["-c:a", "flac", "-frame_size", "4096"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def test_comeco_com_som_e_alinhado(self):
        for t0 in (12.0, 20.5, 33.3):
            blocos = []
            audio.Previa(self.ferr, "filme", t0, t0 + 2.0, filme=(self.film, 0, "flac")).executar(blocos.append)
            x = np.concatenate(blocos)
            esperado = self.x[int(round(t0 * SR)):int(round((t0 + 2.0) * SR))]
            self.assertAlmostEqual(len(x), len(esperado), delta=2)
            self.assertGreater(float(np.sqrt(np.mean(x[:int(0.03 * SR)] ** 2))), 0.03, t0)   # nada de comeco mudo
            n = min(len(x), len(esperado)) - 100
            melhor = max(range(-48, 49), key=lambda k: float(np.dot(x[50 + k:50 + k + n - 100],
                                                                    esperado[50:50 + n - 100])))
            self.assertLessEqual(abs(melhor), int(0.0005 * SR) + 1, (t0, melhor))


try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False


@unittest.skipUnless(TEM_QT and TEM_FFMPEG, "precisa do PySide6 e do FFmpeg")
class TestJanelaConserto(unittest.TestCase):
    """Ferramentas > Consertar a ordem das faixas de um MKV (sem filme aberto)."""

    @classmethod
    def setUpClass(cls):
        import time
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.time, cls.gui = time, gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_janela_conserto_")
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(p, "config"))
        faixas = [(sinais.tons(12.0, sr=8000, semente=31), "por", "Clipe", False),
                  (sinais.tons(12.0, sr=8000, base=640.0, semente=32), "por", "Musica", True)]
        cls.mal = sinais.mkv_mal_intercalado(os.path.join(p, "clipe_musica.mkv"), faixas, atrasada=1)
        cls.bom = sinais.mkv_mal_intercalado(os.path.join(p, "bom.mkv"), faixas, atrasada=None)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def setUp(self):
        self.infos, self.avisos = [], []
        self._orig = (QMessageBox.information, QFileDialog.getOpenFileName, QFileDialog.getSaveFileName)
        QMessageBox.information = staticmethod(lambda *a, **k: self.infos.append(a[2] if len(a) > 2 else ""))
        self.j = self.gui.Janela()
        self.j.aviso = self.avisos.append
        self.j.show()

    def tearDown(self):
        QMessageBox.information, QFileDialog.getOpenFileName, QFileDialog.getSaveFileName = self._orig
        self.j.player.parar(silencioso=True)
        self.j.close()
        self.j.carregador.encerrar()

    def rodar(self, entrada, saida):
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (entrada, ""))
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        self.assertTrue(self.j.a_ordem.isEnabled())                   # funciona sem filme aberto
        self.j.acao_consertar_ordem()
        fim = self.time.monotonic() + 120
        while self.time.monotonic() < fim and (self.j._ocupado() or self.j._fila):
            QApplication.processEvents()
            self.time.sleep(0.02)
        QApplication.processEvents()

    def test_conserta_pela_janela(self):
        saida = os.path.join(self.pasta, "clipe_musica_consertado.mkv")
        self.rodar(self.mal, saida)
        self.assertTrue(os.path.isfile(saida))
        self.assertLess(max(core.entrelacamento(saida, core.achar_ferramentas()).values()), 1.0)
        self.assertEqual(len(self.infos), 1, self.avisos)
        self.assertIn("Faixa áudio 2", self.infos[0])                  # diz qual faixa estava fora do lugar

    def test_arquivo_bom_avisa_e_nao_grava(self):
        saida = os.path.join(self.pasta, "bom_consertado.mkv")
        self.rodar(self.bom, saida)
        self.assertFalse(os.path.exists(saida))
        self.assertTrue(any("já estão lado a lado" in a for a in self.avisos), self.avisos)


@unittest.skipUnless(TEM_QT and TEM_FFMPEG, "precisa do PySide6 e do FFmpeg")
class TestRedeDeSeguranca(unittest.TestCase):
    """
    Se um FFmpeg gravar a faixa nova longe do video (por este ou outro motivo), a janela conserta sozinha depois de
    gerar. Para provar, o comando volta a mapear os anexos como antes (-map 0:t?). So roda com um FFmpeg que tem o
    defeito (7 ou mais novo); no 6.x o teste e pulado.
    """

    @classmethod
    def setUpClass(cls):
        import time
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.time, cls.gui = time, gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_rede_")
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(p, "config"))
        fonte = os.path.join(p, "fonte.ttf")
        with open(fonte, "wb") as f:
            f.write(FONTE)
        cls.film = sinais.filme_com_video(p, "filme", sinais.tons(60.0, semente=41), anexo=(fonte, "font/ttf"))
        cls.dub = sinais.dublagem_flac(p, "dub", sinais.tons(60.0, base=600.0, semente=42))
        teste = os.path.join(p, "defeito.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", cls.film, "-i", cls.dub, "-map", "0:v", "-map", "1:a",
                        "-map", "0:t?", "-c", "copy", teste], check=True, stdin=subprocess.DEVNULL)
        cls.defeito = max(core.entrelacamento(teste, core.achar_ferramentas()).values()) > \
            core.LIMITE_ENTRELACAMENTO_S

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def setUp(self):
        if not self.defeito:
            self.skipTest("o FFmpeg deste computador nao tem o defeito dos anexos (FFmpeg 6.x)")
        self.infos, self.erros = [], []
        self._orig = (QMessageBox.information, QFileDialog.getSaveFileName, core.comando_ffmpeg)
        QMessageBox.information = staticmethod(lambda *a, **k: self.infos.append(a[2] if len(a) > 2 else ""))
        original = core.comando_ffmpeg

        def jeito_antigo(*a, **k):          # so a GERACAO volta a mapear os anexos (o conserto fica como e)
            cmd, limpo, i = original(*a, **k), [], 0
            while i < len(cmd):
                if cmd[i] == "-attach" or cmd[i].startswith("-metadata:s:t:"):
                    i += 2
                    continue
                limpo.append(cmd[i])
                i += 1
            c = limpo.index("-c")
            return limpo[:c] + ["-map", "0:t?"] + limpo[c:]
        core.comando_ffmpeg = jeito_antigo
        self.j = self.gui.Janela()
        self.j.erro = lambda titulo, detalhe, **_kw: self.erros.append((titulo, detalhe))   # (sem janela modal)
        self.j._confirmar = lambda texto: True              # (o filme de teste nao tem idioma: gerar assim mesmo)
        self.j.show()

    def tearDown(self):
        QMessageBox.information, QFileDialog.getSaveFileName, core.comando_ffmpeg = self._orig
        self.j.player.parar(silencioso=True)
        self.j.close()
        self.j.carregador.encerrar()

    def test_conserta_sozinho_depois_de_gerar(self):
        j = self.j
        j._carregar_filme(self.film)
        j._adicionar_arquivos([self.dub], escolha=sinais.ESCOLHA_DUB)
        saida = os.path.join(self.pasta, "final.mkv")
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        j.acao_gerar(False)
        fim = self.time.monotonic() + 180
        while self.time.monotonic() < fim and (j._ocupado() or j._fila):
            QApplication.processEvents()
            self.time.sleep(0.02)
        QApplication.processEvents()
        self.assertEqual(self.erros, [])
        self.assertIn("consertada sozinha", j.txt_log.toPlainText())
        self.assertLess(max(core.entrelacamento(saida, core.achar_ferramentas()).values()), 1.0)
        self.assertFalse([n for n in os.listdir(self.pasta) if "consertando" in n])
        self.assertTrue(any("bem entrelaçado" in i for i in self.infos), self.infos)


if __name__ == "__main__":
    unittest.main()
