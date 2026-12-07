# SPDX-License-Identifier: MIT
"""
1.6: O IDIOMA DE CADA FAIXA (o fim do "und") e o ASSISTENTE DE ENTRADA.

  * todo idioma escrito no arquivo final e um codigo ISO 639-2 de 3 letras (o que o MKV espera): 'pt-BR' vira 'por',
    'deu' vira 'ger'; o que nao e um codigo vira 'und' e e avisado antes de gerar;
  * a pessoa pode dar o idioma certo a uma faixa do proprio filme/clipe (o original nao e alterado);
  * depois de gerar, os idiomas sao LIDOS DE VOLTA do arquivo e comparados com o planejado;
  * um audio so entra depois de a pessoa escolher o fluxo ([A] dublagem ou [B] musica) e o idioma: o botao
    Adicionar do assistente fica apagado ate la, e nada vem marcado sozinho.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sinais
import EternalDub_core as core
import EternalDub_fluxo as fluxo

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox
    import EternalDub_gui as gui
    import EternalDub_i18n as i18n
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False

TEM_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def faixas(arq):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=index,codec_type:stream_tags=language,title", "-of", "json", arq],
                       stdout=subprocess.PIPE, check=True, stdin=subprocess.DEVNULL)
    return json.loads(p.stdout.decode("utf-8"))["streams"]


def idiomas_de(arq, tipo):
    return [s.get("tags", {}).get("language", "") for s in faixas(arq) if s["codec_type"] == tipo]


def md5(arq):
    with open(arq, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


def filme_sem_idioma(pasta):
    """Um clipe como os de captura: video, dois audios e uma legenda, NENHUM com idioma."""
    for nome, base in (("a1", 300.0), ("a2", 700.0)):
        sinais.gravar_wav(os.path.join(pasta, nome + ".wav"), sinais.tons(12.0, base=base, semente=3))
    with open(os.path.join(pasta, "s.srt"), "w", encoding="utf-8") as f:
        f.write("1\n00:00:01,000 --> 00:00:02,000\nOlá\n\n")
    filme = os.path.join(pasta, "clipe.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x48:r=24:d=12",
                    "-i", os.path.join(pasta, "a1.wav"), "-i", os.path.join(pasta, "a2.wav"),
                    "-i", os.path.join(pasta, "s.srt"), "-map", "0", "-map", "1", "-map", "2", "-map", "3",
                    "-c:v", "mpeg4", "-c:a", "flac", "-c:s", "srt", filme], check=True, stdin=subprocess.DEVNULL)
    return filme


class TestCodigos(unittest.TestCase):
    def test_normalizar(self):
        casos = {"pt-BR": "por", "pt": "por", "PT_br": "por", "pob": "por", "POR": "por", " por ": "por",
                 "en": "eng", "en-US": "eng", "eng": "eng", "de": "ger", "deu": "ger", "ger": "ger",
                 "fr": "fre", "fra": "fre", "es": "spa", "it": "ita", "ja": "jpn", "zh": "chi", "zho": "chi",
                 "nl": "dut", "cs": "cze", "el": "gre", "ro": "rum",
                 "zxx": "zxx", "mul": "mul", "qaa": "qaa",            # codigos de 3 letras passam como estao
                 "": "und", None: "und", "und": "und", "xx": "und", "português": "und", "12a": "und"}
        for entrada, esperado in casos.items():
            self.assertEqual(core.normalizar_idioma(entrada), esperado, entrada)
        self.assertEqual(core.normalizar_idioma("bra"), "bra")       # (Braj, um idioma da India: nao e "Brasil")

    def test_definido(self):
        for c in ("por", "pt-BR", "zxx", "mul"):
            self.assertTrue(core.idioma_definido(c), c)
        for c in ("", None, "und", "xx"):
            self.assertFalse(core.idioma_definido(c), c)

    def test_lista_de_idiomas(self):
        codigos = [c for c, _nome in core.IDIOMAS]
        self.assertEqual(len(codigos), len(set(codigos)))
        self.assertEqual(codigos[0], "por")
        self.assertEqual(codigos[-1], "und")                          # "indefinido" e uma escolha, e fica por ultimo
        for c in codigos:
            self.assertEqual((len(c), core.normalizar_idioma(c)), (3, c), c)
        self.assertEqual(core.nome_do_idioma("ger"), "Alemão")
        self.assertEqual(core.nome_do_idioma("de"), "Alemão")
        self.assertEqual(core.nome_do_idioma("qaa"), "qaa")


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestIdiomasNoArquivo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_idiomas_")
        cls.ferr = core.achar_ferramentas()
        cls.filme = filme_sem_idioma(cls.pasta)
        cls.dub = sinais.dublagem_flac(cls.pasta, "dub", sinais.tons(12.0, base=500.0, semente=5))
        cls.film = core.sondar_arquivo(cls.filme)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def gerar(self, d, idiomas, nome, tudo=True):
        org = core.organizar_padrao(self.film, [d], [], idiomas=idiomas)
        self.assertEqual(org.idiomas, dict(idiomas))
        if tudo:
            org.manter = None                                         # (todas as faixas do clipe marcadas)
        plano = core.idiomas_planejados(self.film, [d], [], org)
        saida = os.path.join(self.pasta, nome)
        core.montar(self.film, [d], saida, False, self.ferr, lambda m: None, lambda v: None, org=org)
        return saida, plano

    def test_o_plano_mostra_o_que_ficaria_und(self):
        d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Dublagem", idioma="", tipo=fluxo.DUBLAGEM)
        org = core.organizar_padrao(self.film, [d], [])
        org.manter = None                                             # todas as faixas do clipe marcadas
        plano = core.idiomas_planejados(self.film, [d], [], org)
        sem = [(x["tipo"], x["pos"]) for x in plano if x["tipo"] != "video" and x["idioma"] == "und"]
        self.assertEqual(len(sem), 4)                                 # a dublagem, os 2 audios e a legenda do clipe
        d.idioma = "pt-BR"
        a1, a2 = (f.idx for f in self.film.audios)
        leg = self.film.legendas[0].idx
        org = core.organizar_padrao(self.film, [d], [], idiomas={a1: "en", a2: "ja", leg: "pt"})
        # a organizacao padrao ja vale pelo idioma corrigido: a legenda marcada como portugues entra (PT-BR), o
        # ingles e o idioma original (entra) e o japones fica desmarcado
        self.assertEqual(org.manter, {self.film.videos[0].idx, a1, leg})
        org.manter = None
        plano = core.idiomas_planejados(self.film, [d], [], org)
        self.assertEqual(sorted(x["idioma"] for x in plano if x["tipo"] == "audio"), ["eng", "jpn", "por"])
        self.assertEqual([x["idioma"] for x in plano if x["tipo"] == "subtitle"], ["por"])
        self.assertEqual(self.film.audios[0].idioma, "")              # o Arquivo sondado nao foi alterado

    def test_gravados_e_lidos_de_volta(self):
        antes = md5(self.filme)
        d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Dublagem", idioma="pt-BR", tipo=fluxo.DUBLAGEM,
                          atraso_ms=120)
        a1, a2 = (f.idx for f in self.film.audios)
        saida, plano = self.gerar(d, {a1: "en", a2: "deu", self.film.legendas[0].idx: "pt"}, "idiomas.mkv")
        self.assertEqual(idiomas_de(saida, "audio"), ["por", "eng", "ger"])       # sempre 3 letras, ISO 639-2
        self.assertEqual(idiomas_de(saida, "subtitle"), ["por"])
        conferido = core.conferir_idiomas(saida, plano)
        self.assertTrue(all(x["ok"] for x in conferido), conferido)
        self.assertEqual([x["gravado"] for x in conferido if x["tipo"] == "audio"], ["por", "eng", "ger"])
        self.assertEqual(md5(self.filme), antes)                      # o clipe original nao foi tocado

    def test_a_conferencia_acusa_idioma_diferente_do_pedido(self):
        d = core.Dublagem(arquivo=self.dub, faixa=0, nome="Dublagem", idioma="por", tipo=fluxo.DUBLAGEM)
        saida, plano = self.gerar(d, {}, "und.mkv")                   # as faixas do clipe continuam sem idioma
        self.assertEqual(len(idiomas_de(saida, "audio")), 3)
        conferido = core.conferir_idiomas(saida, plano)
        self.assertTrue(all(x["ok"] for x in conferido))              # "und" planejado, "und" gravado: confere
        self.assertEqual(idiomas_de(saida, "audio")[0], "por")
        errado = [dict(x, idioma="eng") if x["tipo"] == "audio" and x["pos"] == 1 else x for x in plano]
        ruins = [x for x in core.conferir_idiomas(saida, errado) if not x["ok"]]
        self.assertEqual([(x["tipo"], x["pos"], x["idioma"], x["gravado"]) for x in ruins],
                         [("audio", 1, "eng", "und")])


@unittest.skipUnless(TEM_QT, "precisa do PySide6")
class TestAssistente(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")

    @staticmethod
    def arquivo(idioma=""):
        return core.Arquivo(caminho="/m/01 - Faixa.flac", duracao=200.0,
                            faixas=[core.Faixa(idx=0, tipo="audio", codec="flac", idioma=idioma)])

    def ok(self, dlg):
        return dlg.bb.button(QDialogButtonBox.StandardButton.Ok).isEnabled()

    @staticmethod
    def escolher(dlg, codigo):
        """Como a pessoa faz: escolhe o idioma na lista."""
        dlg.idioma.setCurrentIndex(dlg.idioma.findData(codigo))

    def test_nada_vem_escolhido(self):
        dlg = gui.AssistenteEntrada([self.arquivo()])
        self.assertIsNone(dlg.fluxo_escolhido())
        self.assertEqual(dlg.idioma.codigo(), "")
        self.assertFalse(self.ok(dlg))
        dlg.opcoes[fluxo.MUSICA].setChecked(True)                     # so o fluxo: ainda falta o idioma
        self.assertFalse(self.ok(dlg))
        self.escolher(dlg, "ger")
        self.assertFalse(self.ok(dlg))                                # 1.7: falta dizer se e ao vivo
        dlg.rb_clipe.setChecked(True)
        self.assertTrue(self.ok(dlg))
        self.assertEqual(dlg.escolha(), {"fluxo": "musica", "idioma": "ger", "pontas": "auto",
                                         "idioma_no_clipe": False, "ao_vivo": False, "preservar": True})
        dlg.opcoes[fluxo.DUBLAGEM].setChecked(True)                   # trocar de ideia antes de adicionar
        self.assertEqual(dlg.escolha()["fluxo"], "dublagem")
        self.assertEqual(sorted(dlg.opcoes), ["dublagem", "musica"])  # so existem os dois fluxos

    def test_so_o_idioma_nao_basta(self):
        dlg = gui.AssistenteEntrada([self.arquivo()])
        self.escolher(dlg, "por")
        self.assertFalse(self.ok(dlg))
        dlg.opcoes[fluxo.DUBLAGEM].setChecked(True)
        self.assertTrue(self.ok(dlg))
        dlg.idioma.setEditText("deu")                                 # ou digita um codigo de 3 letras
        self.assertTrue(self.ok(dlg))
        self.assertEqual(dlg.escolha()["idioma"], "ger")
        dlg.idioma.setEditText("xyz1")                                # o que nao e um codigo nao vale
        self.assertFalse(self.ok(dlg))

    def test_o_botao_que_abriu_ja_diz_o_fluxo_mas_nao_o_idioma(self):
        dlg = gui.AssistenteEntrada([self.arquivo()], fluxo_inicial=fluxo.MUSICA)
        self.assertEqual(dlg.fluxo_escolhido(), "musica")
        self.assertFalse(self.ok(dlg))                                # o idioma continua sendo da pessoa
        self.escolher(dlg, "eng")
        self.assertFalse(self.ok(dlg))                                # 1.7: e se e ao vivo, tambem
        dlg.rb_vivo.setChecked(True)
        self.assertTrue(self.ok(dlg))

    def test_opcoes_de_musica_so_na_musica(self):
        dlg = gui.AssistenteEntrada([self.arquivo()], ref_sem_idioma=True)
        dlg.show()
        self.assertFalse(dlg.pontas.isVisible())
        dlg.opcoes[fluxo.MUSICA].setChecked(True)
        self.assertTrue(dlg.sub.isVisible())                          # 1.7: primeiro, se e ao vivo
        self.assertFalse(dlg.pontas.isVisible())
        dlg.rb_clipe.setChecked(True)
        self.assertTrue(dlg.pontas.isVisible() and dlg.chk_clipe.isVisible())
        self.assertEqual([dlg.pontas.itemData(i) for i in range(dlg.pontas.count())], ["auto", "sempre", "nunca"])
        self.escolher(dlg, "por")
        self.assertTrue(dlg.escolha()["idioma_no_clipe"])
        dlg.chk_clipe.setChecked(False)
        self.assertFalse(dlg.escolha()["idioma_no_clipe"])
        dlg.opcoes[fluxo.DUBLAGEM].setChecked(True)
        self.assertFalse(dlg.pontas.isVisible() or dlg.chk_clipe.isVisible())
        self.assertFalse(dlg.escolha()["idioma_no_clipe"])
        dlg.close()

    def test_arquivo_que_ja_tem_idioma(self):
        dlg = gui.AssistenteEntrada([self.arquivo("por")])
        self.assertEqual(dlg.idioma.codigo(), "*")                    # "manter o de cada faixa": vem do arquivo
        self.assertFalse(self.ok(dlg))                                # mas o fluxo ninguem adivinha
        dlg.opcoes[fluxo.DUBLAGEM].setChecked(True)
        self.assertTrue(self.ok(dlg))

    def test_campo_de_idioma(self):
        c = gui.CampoIdioma("pt-BR")
        self.assertEqual(c.codigo(), "por")
        c.definir("deu")
        self.assertEqual(c.codigo(), "ger")
        c.definir("qaa")                                              # um codigo de fora da lista entra nela
        self.assertEqual(c.codigo(), "qaa")
        c.definir("und")                                              # "indefinido" e uma opcao que se escolhe
        self.assertEqual(c.codigo(), "und")
        c.definir("")                                                 # nada escolhido ainda
        self.assertEqual(c.codigo(), "")


@unittest.skipUnless(TEM_QT and TEM_FFMPEG, "precisa do PySide6 e do FFmpeg")
class TestJanelaIdiomas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_janela_idiomas_")
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                          os.path.join(cls.pasta, "config"))
        cls.filme = filme_sem_idioma(cls.pasta)
        cls.dub = sinais.dublagem_flac(cls.pasta, "dub", sinais.tons(12.0, base=500.0, semente=5))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def setUp(self):
        self.avisos, self.erros, self.perguntas = [], [], []
        self._info = QMessageBox.information
        QMessageBox.information = lambda *a, **k: self.avisos.append(a[2] if len(a) > 2 else "")
        self.j = gui.Janela()
        self.j.erro = lambda titulo, detalhe, **_kw: self.erros.append((titulo, detalhe))
        self.respostas = []
        self.j._confirmar = lambda texto: (self.perguntas.append(texto), self.respostas.pop(0))[1]
        self._exec = gui.AssistenteEntrada.exec
        self.j.show()
        self.j._carregar_filme(self.filme)
        self.esperar(lambda: self.j.film is not None)

    def tearDown(self):
        QMessageBox.information = self._info
        gui.AssistenteEntrada.exec = self._exec
        self.j.close()
        self.app.processEvents()

    def esperar(self, cond, limite=60.0):
        fim = time.monotonic() + limite
        while time.monotonic() < fim:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_arrastar_um_audio_abre_o_assistente(self):
        j = self.j
        vistos = []

        def cancelar(dlg):
            vistos.append((dlg.fluxo_escolhido(), dlg.idioma.codigo()))
            return False
        gui.AssistenteEntrada.exec = cancelar
        j._adicionar_arquivos([self.dub])                             # como ao arrastar: sem fluxo nenhum
        self.assertEqual(vistos, [(None, "")])                        # abriu, e nada veio marcado
        self.assertEqual(j.dubs, [])                                  # cancelou: nada entra

        def escolher(dlg):
            dlg.opcoes[fluxo.DUBLAGEM].setChecked(True)
            dlg.idioma.definir("pt-BR")
            return True
        gui.AssistenteEntrada.exec = escolher
        j._adicionar_arquivos([self.dub])
        self.assertEqual([(d.tipo, d.idioma) for d in j.dubs], [("dublagem", "por")])
        self.assertIn("fluxo", j.txt_log.toPlainText().lower())
        # os botoes do fluxo de musica nao existem para uma dublagem (e vice-versa)
        j.tab.selectRow(0)
        self.app.processEvents()
        self.assertTrue(j.caixa_pontas.isHidden())
        self.assertEqual(j.cmb_tipo.currentData(), "dublagem")

    def test_idioma_das_faixas_do_clipe_e_aviso_do_und(self):
        j = self.j
        j._adicionar_arquivos([self.dub], escolha={"fluxo": "dublagem", "idioma": "por"})
        saida = os.path.join(self.pasta, "final.mkv")
        gui.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        # ---- as faixas do clipe estao sem idioma: gerar pergunta antes, e "Nao" nao gera nada
        self.respostas = [False]
        j.acao_gerar(False)
        self.assertEqual(len(self.perguntas), 1)
        self.assertIn("SEM IDIOMA", self.perguntas[0])
        self.assertFalse(j._ocupado())
        self.assertFalse(os.path.exists(saida))
        # ---- dar o idioma certo a cada faixa do clipe (aba Arquivo final); a tabela mostra, o original nao muda
        antes = md5(self.filme)
        a1, a2 = (f.idx for f in j.film.audios)
        j._definir_idioma_do_filme(a1, "en")
        j._definir_idioma_do_filme(a2, "ja")
        j._definir_idioma_do_filme(j.film.legendas[0].idx, "pt-BR")
        self.assertEqual(j.idiomas_filme, {a1: "eng", a2: "jpn", j.film.legendas[0].idx: "por"})
        # a organizacao automatica ja segue o idioma corrigido: a legenda (agora PT-BR) entrou sozinha
        self.assertIn(j.film.legendas[0].idx, j.manter)
        j.b_marcar.click()                                            # e a pessoa marca o resto
        coluna = [j.tab_filme.item(r, j.COL_IDIOMA).text() for r in range(j.tab_filme.rowCount())
                  if j.tab_filme.item(r, j.COL_IDIOMA)]
        self.assertNotIn("und", [c for c in coluna if c])
        self.perguntas.clear()
        j.acao_gerar(False)
        self.assertTrue(self.esperar(lambda: not j._ocupado(), 120), "a geracao nao terminou")
        self.assertEqual((self.erros, self.perguntas), ([], []))      # nada sem idioma: nada a perguntar
        self.assertEqual(idiomas_de(saida, "audio"), ["por", "eng", "jpn"])
        self.assertEqual(idiomas_de(saida, "subtitle"), ["por"])
        self.assertIn("idiomas gravados e conferidos no arquivo", j.txt_log.toPlainText())
        self.assertEqual(md5(self.filme), antes)
        # ---- o projeto guarda a correcao
        projeto = os.path.join(self.pasta, "p.eternaldub")
        core.salvar_projeto(projeto, j.film.caminho, 0, j.dubs, org=j._organizacao())
        p = core.abrir_projeto(projeto)
        self.assertEqual(p["idiomas_filme"], {a1: "eng", a2: "jpn", j.film.legendas[0].idx: "por"})
        # ---- voltar ao idioma do arquivo tira a correcao
        j._definir_idioma_do_filme(a1, "")
        self.assertNotIn(a1, j.idiomas_filme)

    def test_a_conferencia_que_falha_vira_aviso_de_problema(self):
        linhas, graves = gui.Janela._linhas_da_conferencia(
            [{"tipo": "audio", "pos": 0, "nome": "Música", "idioma": "ger", "gravado": "und", "ok": False}],
            [("Música", {"ok": True, "n": 40, "min_ms": -0.4, "max_ms": 12.6, "mediana_ms": 0.1, "janelas": 44,
                         "sem_musica": 2, "fora": [(31.0, 12.4), (32.0, 12.6)], "referencia": "arquivo"})])
        self.assertEqual(len(graves), 2)
        self.assertIn("devia ser ger e ficou und", graves[0])
        self.assertIn("mais de 5 ms fora", graves[1])
        linhas, graves = gui.Janela._linhas_da_conferencia(
            [{"tipo": "audio", "pos": 0, "nome": "Música", "idioma": "ger", "gravado": "ger", "ok": True}],
            [("Música", {"ok": True, "n": 40, "min_ms": -0.4, "max_ms": 0.6, "mediana_ms": 0.1, "janelas": 44,
                         "sem_musica": 2, "fora": [], "referencia": "arquivo"})])
        self.assertEqual(graves, [])
        self.assertTrue(any("idiomas gravados e conferidos" in x for x in linhas))
        self.assertTrue(any("40 pontos" in x for x in linhas))
        _linhas, graves = gui.Janela._linhas_da_conferencia(
            [], [("Música", {"ok": True, "n": 30, "min_ms": -0.4, "max_ms": 0.6, "mediana_ms": 0.1, "janelas": 55,
                             "sem_musica": 25, "fora": [], "referencia": "arquivo"})])
        self.assertEqual(len(graves), 1)                              # quase metade da musica nao bate com o clipe
        self.assertIn("25 dos 55 s", graves[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
