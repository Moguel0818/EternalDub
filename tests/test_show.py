# SPDX-License-Identifier: MIT
"""
1.7: SHOW / AO VIVO (o video de uma apresentacao e um audio melhor da MESMA apresentacao).

  - os textos: no modo show, as mensagens do fluxo de musica falam de video/show, nao de clipe (em cada idioma);
  - a prova pela forma de onda: um pedaco que so "bate" pelas caracteristicas sai; as pontas sem prova saem;
  - o arquivo: o audio do show (copia exata das amostras) onde ele esta; o som do proprio video na abertura e depois
    do fim, com o volume igualado e cruzamentos curtos;
  - a janela: o assistente pergunta se e ao vivo; o painel fala de video e mostra a linha "Video".

Caso real que motivou: Kid Abelha no Rock in Rio 1985 (36 min de TV, 33 min de audio remasterizado): os 178 s da
abertura da transmissao nao estao no audio do show, e 148 s deles "batiam" com o fim do show pelas caracteristicas.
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

import EternalDub_alinhamento as al     # noqa: E402
import EternalDub_core as core          # noqa: E402
import EternalDub_fluxo as fluxo        # noqa: E402
import EternalDub_i18n as i18n          # noqa: E402
import sinais                           # noqa: E402

TEM_FFMPEG = bool(shutil.which("ffmpeg"))
SR_M = 44100


class TestTextos(unittest.TestCase):
    def tearDown(self):
        i18n.definir_show(False)
        i18n.definir("pt")

    def test_clipe_vira_video(self):
        chave = "Alinhando a música pelo som do clipe (lê o clipe e a música inteiros)"
        i18n.definir("pt")
        self.assertEqual(i18n.tr(chave), chave)
        i18n.definir_show(True)
        self.assertEqual(i18n.tr(chave), "Alinhando a música pelo som do vídeo (lê o vídeo e a música inteiros)")
        self.assertEqual(i18n.tr("Aplicar o padrão de videoclipe"), "Aplicar o padrão de show")
        self.assertEqual(i18n.tr("Música %d: entra por cópia exata (o arquivo original da música, sem recodificar).")
                         [:8], "Show %d:")
        self.assertEqual(i18n.tr("Música selecionada"), "Show selecionado")          # (texto proprio)
        i18n.definir_show(False)
        self.assertEqual(i18n.tr(chave), chave)

    def test_outros_idiomas(self):
        i18n.definir_show(True)
        for cod, nao_tem in (("en", "clip"), ("es", "clip"), ("fr", "clip"), ("it", "clip"), ("de", "Clip")):
            i18n.definir(cod)
            for chave in ("Falas do clipe...", "Medir a velocidade da fita no clipe (VHS)",
                          "Alinhando a música pelo som do clipe (continuidade primeiro; um corte só vale com prova "
                          "dos dois lados)..."):
                self.assertNotIn(nao_tem, i18n.tr(chave), (cod, i18n.tr(chave)))
            self.assertNotEqual(i18n.tr("Música selecionada"), "Show selecionado")    # (traduzido)
            self.assertNotIn("Musi", i18n.tr("Música selecionada"))


def _sinais(dur_intro=20.0, dur_show=70.0, dur_fim=10.0, sr=48000):
    """(video mono sr, show estereo 44,1 kHz): o video tem uma abertura (outra musica + falas), o show e o fim."""
    show = sinais.musica(dur_show, semente=7)
    intro = sinais.musica(dur_intro + 1.0, bpm=97.0, semente=21)
    v_show = sinais.som_de_clipe(show, SR_M, dur_intro, dur_intro + dur_show + dur_fim, sr=sr, wow_ms=0.0)
    v_intro = sinais.som_de_clipe(intro, SR_M, 0.0, dur_intro, sr=sr, wow_ms=0.0, falas=min(6.0, dur_intro - 1.0),
                                  semente=5)
    v = v_show.copy()
    v[:len(v_intro)] += v_intro
    fim = int((dur_intro + dur_show) * sr)
    v[fim:] += 0.05 * np.random.RandomState(9).randn(len(v) - fim).astype(np.float32)     # aplausos
    return v.astype(np.float32), show


class TestProva(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        v, show = _sinais(sr=8000)
        cls.v = v
        cls.m = sinais.para_8k(show, SR_M)

    def test_pedaco_sem_prova_sai(self):
        # o primeiro pedaco poe o fim do show sobre a abertura (o erro do caso real)
        novos, rel = al.provar_pedacos_ao_vivo(self.v, self.m, [[0.0, 20.0, 45.0], [20.0, 1e7, 0.0]])
        self.assertEqual(len(novos), 1)
        self.assertAlmostEqual(novos[0][0], 20.0, places=3)
        self.assertEqual(novos[0][2], 0.0)
        self.assertEqual([x[2] for x in rel["tirados"]], ["sem_prova"])
        self.assertGreater(rel["provadas"], 55)                         # (das ~67 janelas do show)

    def test_ponta_sem_prova_e_aparada(self):
        # o audio do show tem 8 s de outra coisa antes (o fim da musica anterior) e o pedaco comeca ali: a abertura do
        # video ficaria com esses 8 s. Fica so a parte provada, a partir do comeco de verdade (20 s do video)
        antes = sinais.para_8k(sinais.musica(8.0, bpm=131.0, semente=33), SR_M)
        m2 = np.concatenate([antes, self.m]).astype(np.float32)
        novos, rel = al.provar_pedacos_ao_vivo(self.v, m2, [[12.0, 1e7, 0.0]])
        self.assertEqual(len(novos), 1)
        ini, _fim, di = novos[0]
        self.assertGreater(ini, 19.5)
        self.assertLess(ini, 20.6)
        self.assertAlmostEqual(di, ini - 12.0, places=3)                # o mesmo lugar do show, so mais tarde
        self.assertEqual(len(rel["aparados"]), 1)


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestShowNoArquivo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_show_")
        cls.ferr = core.achar_ferramentas()
        cls.ferr.aplicar()
        v, show = _sinais()
        cls.video = sinais.filme_com_video(p, "video", v)
        wav = os.path.join(p, "show.wav")
        sinais.gravar_wav_estereo(wav, show, SR_M)
        cls.show = os.path.join(p, "show.flac")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", "flac", cls.show], check=True,
                       stdin=subprocess.DEVNULL)
        cls.film = core.sondar_arquivo(cls.video)
        cls.res = core.detectar(cls.video, 0, cls.show, 0, fluxo_da_faixa=fluxo.MUSICA, ao_vivo=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def faixa(self, **kw):
        d = core.Dublagem(arquivo=self.show, faixa=0, nome="Show", idioma="por", tipo=fluxo.MUSICA, ao_vivo=True,
                          modo_velocidade="fita", seguir_fita=False, seguir_pontas=False, **kw)
        core.aplicar_alinhamento(d, self.res, cortar=True)
        return d

    def test_deteccao(self):
        r = self.res
        self.assertTrue(r["ao_vivo"])
        self.assertNotEqual(r["status"], "BAIXA_CONFIANCA")
        self.assertEqual(len(r["pedacos"]), 1)
        self.assertLess(abs(r["pedacos"][0][0] - 20.0), 0.003)
        self.assertLess(abs(r["pedacos"][0][2]), 0.003)
        d = self.faixa()
        self.assertTrue(core.eh_show(d))
        lim = core.limite_da_faixa(d, self.film)
        lac = core.buracos(d, self.film, lim)
        self.assertEqual(len(lac), 2)                                    # a abertura e o fim (aplausos)
        self.assertLess(abs(lac[0][1] - 20.0), 0.01)
        self.assertLess(abs(lac[1][0] - 90.0), 0.05)
        self.assertTrue(core.vai_virar_flac(d, self.film))
        d.preservar_original = False                                     # sem o som do video: copia exata
        self.assertEqual(core.buracos(d, self.film, lim), [])

    def test_arquivo(self):
        d = self.faixa()
        tmp = tempfile.mkdtemp(dir=self.pasta)
        msgs = []
        fontes = core._preparar_dublagens([d], self.film, tmp, self.ferr, msgs.append, ref_pos=0)
        rel = fontes[0]["relatorio"]
        self.assertTrue(rel["copia_exata"])
        orig = rel["original"]
        self.assertEqual(len(orig["buracos"]), 2)
        self.assertTrue(any("o som do próprio vídeo em 2 trecho(s)" in m for m in msgs), msgs)

        def ler(arq, af=True):
            cmd = ["ffmpeg", "-v", "error", "-i", arq, "-map", "0:a:0"] + \
                (["-af", "aresample=async=1:first_pts=0"] if af else []) + ["-ac", "2", "-ar", str(SR_M), "-f", "s16le",
                                                                           "-"]
            return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, "<i2").reshape(-1, 2)
        y = ler(fontes[0]["src"], af=False)
        m = ler(self.show)
        o = int(round(d.atraso_ms / 1000.0 * SR_M))
        F = int(round(0.25 * SR_M))
        self.assertEqual(len(y), int(round(core.limite_da_faixa(d, self.film) * SR_M)))   # ate o fim do video
        # o show: cada amostra e a da master (fora dos 0,25 s de cada passagem)
        a, b = o + F, o + len(m) - F
        self.assertTrue(np.array_equal(y[a:b], m[a - o:b - o]))
        # a abertura: o som do video (no volume igualado), e nada do show
        v = core.FonteOriginal(self.ferr, self.video, 0, SR_M, 2)
        try:
            vv = v.ler(o)
        finally:
            v.fechar()
        g = orig["ganhos"][0][2] if orig["ganhos"] else orig["ganho"]
        esperado = np.clip(np.rint(vv[:o - 10].astype(np.float64) * g * 32768.0), -32768, 32767)
        self.assertLessEqual(np.abs(y[:o - 10].astype(np.float64) - esperado).max(), 1.0)
        # sem estalos nas passagens: nenhum salto maior que os da propria musica
        tipico = np.abs(np.diff(y[o + 5 * F:o + 45 * F, 0].astype(np.float64) / 32768.0)).max()
        for t in (o, o + len(m)):
            seg = y[t - F:t + F, 0].astype(np.float64) / 32768.0
            self.assertLess(np.abs(np.diff(seg)).max(), 1.1 * tipico)

    def test_projeto(self):
        d = self.faixa()
        caminho = os.path.join(self.pasta, "show.eternaldub")
        core.salvar_projeto(caminho, self.video, 0, [d])
        p = core.abrir_projeto(caminho)
        d2 = p["dublagens"][0]
        self.assertTrue(d2.ao_vivo)
        self.assertTrue(core.eh_show(d2))


# ======================================================================== a janela
try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    import EternalDub_gui as gui
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False


@unittest.skipUnless(TEM_QT and TEM_FFMPEG, "precisa do PySide6 e do FFmpeg")
class TestJanela(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_show_gui_")
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(p, "config"))
        v, show = _sinais(dur_intro=5.0, dur_show=20.0, dur_fim=3.0)
        cls.video = sinais.filme_com_video(p, "video", v)
        wav = os.path.join(p, "show.wav")
        sinais.gravar_wav_estereo(wav, show, SR_M)
        cls.show = os.path.join(p, "show.flac")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", "flac", cls.show], check=True,
                       stdin=subprocess.DEVNULL)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)
        i18n.definir_show(False)

    def test_assistente(self):
        arq = core.sondar_arquivo(self.show)
        dlg = gui.AssistenteEntrada([arq], None, None, fluxo.MUSICA, False)
        ok = dlg.bb.button(gui.QDialogButtonBox.StandardButton.Ok)
        dlg.idioma.definir("por")
        self.assertFalse(ok.isEnabled())                         # falta dizer se e ao vivo
        self.assertFalse(dlg.sub.isHidden())
        dlg.rb_vivo.setChecked(True)
        self.assertTrue(ok.isEnabled())
        self.assertFalse(dlg.chk_preservar.isHidden())
        self.assertEqual(dlg.lbl_pontas.text(), "Começo e fim do show:")
        self.assertIn("show", dlg.pontas.itemText(0))
        e = dlg.escolha()
        self.assertEqual((e["fluxo"], e["ao_vivo"], e["preservar"]), (fluxo.MUSICA, True, True))
        dlg.rb_clipe.setChecked(True)
        self.assertTrue(dlg.chk_preservar.isHidden())
        self.assertIn("clipe", dlg.pontas.itemText(0))
        self.assertFalse(dlg.escolha()["ao_vivo"])
        dlg.done(0)

    def _esperar(self, cond, limite=180.0):
        fim = time.monotonic() + limite
        while time.monotonic() < fim:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_painel(self):
        j = gui.Janela()
        try:
            j._carregar_filme(self.video)
            esc = dict(sinais.ESCOLHA_MUS, ao_vivo=True, preservar=True)
            j._adicionar_arquivos([self.show], escolha=esc)
            d = j.dubs[0]
            self.assertTrue(d.ao_vivo and d.preservar_original)
            j._refresh_tabela(0)
            self.assertEqual(j.editor.title(), "Show selecionado")
            self.assertEqual(j.b_camadas.text(), "Falas do vídeo...")
            self.assertEqual(j.cmb_tipo.currentData(), fluxo.SHOW)
            self.assertFalse(j.caixa_preservar.isHidden())
            self.assertEqual(j.lbl_preservar_tit.text(), "Vídeo")
            self.assertIn("show", j.chk_preservar.text())
            self.assertTrue(j.b_leg_trechos.isHidden())
            self.assertNotIn("clipe", j.b_mapa.text())
            # o resultado da deteccao (o mesmo que a tarefa entregaria)
            r = core.detectar(self.video, 0, self.show, 0, fluxo_da_faixa=fluxo.MUSICA, ao_vivo=True)
            j._confirmar = lambda *_a: True
            mostrou = []
            orig = gui.QMessageBox.exec
            gui.QMessageBox.exec = lambda self_: mostrou.append(self_.text()) or 0
            try:
                j._aplicar_resultado([d], r, (d.arquivo, d.faixa))
                self.assertTrue(mostrou and "só no vídeo" in mostrou[0], mostrou)
                # depois do resultado vem a medicao da sincronia (tarefa em segundo plano)
                self.assertTrue(self._esperar(lambda: not j._ocupado() and not j._fila), "a medicao nao terminou")
            finally:
                gui.QMessageBox.exec = orig
            self.assertIn("O som do vídeo entra em 2 trecho(s)", j.lbl_preservar.text())
            # trocar para videoclipe: a sincronia sai e os textos voltam a falar de clipe
            j.cmb_tipo.setCurrentIndex(j.cmb_tipo.findData(fluxo.MUSICA))
            self.assertFalse(d.ao_vivo)
            self.assertEqual(fluxo.estado(d), fluxo.IMPORTADA)
            self.assertEqual(j.b_camadas.text(), "Falas do clipe...")
            self.assertTrue(j.caixa_preservar.isHidden())
        finally:
            j._fila.clear()
            if j._atual:
                j._atual[0].cancelar.set()
                j._atual[0].wait(5000)
            self.app.processEvents()
            j.player.parar(silencioso=True)
            j.close()
            j.carregador.encerrar()
            i18n.definir_show(False)


if __name__ == "__main__":
    unittest.main()
