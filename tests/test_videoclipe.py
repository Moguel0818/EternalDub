# SPDX-License-Identifier: MIT
"""
1.6: VIDEOCLIPE DE PONTA A PONTA (com FFmpeg): do clipe e da master ate o arquivo final conferido.

Tres casos, cada um com um video de verdade (MP4 com som em AAC, como uma captura) e uma master em FLAC:
  * clipe DIGITAL que e outra edicao da musica (pula 8 s): a master e cortada exatamente ali e, fora dos 8 ms da
    emenda, cada amostra do arquivo final e a amostra da master (copia de inteiros). Sem aplicar o corte, a
    conferencia final acusa a musica fora do lugar;
  * clipe de FITA (velocidade diferente, fita variando) que repete um trecho: os cortes e a curva da fita juntos;
  * musica em LOOP num clipe de fita (o caso relatado: cortes, sincronia e fade-in indevido): nenhum corte, a master
    inteira desde a primeira nota, sincronia de poucos milissegundos do comeco ao fim.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import sinais
import EternalDub_core as core

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False

TEM_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
SR_M, SR_C = 44100, 48000
F = int(round(core.master.TRANSICAO_S * SR_M))


def rodar(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(args), check=True, stdin=subprocess.DEVNULL)


def inteiros(caminho, pos=0, bits=16):
    """Os inteiros da faixa de audio `pos`, sem filtro nenhum."""
    codec, fmt, tipo = ("pcm_s16le", "s16le", "<i2") if bits == 16 else ("pcm_s24le", "s24le", None)
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:%d" % pos, "-c:a", codec,
                        "-f", fmt, "-"], stdout=subprocess.PIPE, check=True)
    if bits == 16:
        return np.frombuffer(p.stdout, dtype=tipo).reshape(-1, 2)
    return core.master._de_s24(p.stdout).reshape(-1, 2)


def faixas(caminho):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", caminho], capture_output=True,
                       text=True, check=True)
    return json.loads(p.stdout)["streams"]


class Caso(unittest.TestCase):
    """Base: grava a master e o clipe, e leva a musica ate o arquivo final como a janela faz."""

    @classmethod
    def preparar(cls, mus, som_do_clipe, dur_clipe):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_clipe_")
        cls.ferr = core.achar_ferramentas()
        wav = os.path.join(p, "master.wav")
        sinais.gravar_wav_estereo(wav, mus, SR_M)
        cls.flac = os.path.join(p, "master.flac")
        rodar("-i", wav, "-c:a", "flac", cls.flac)
        cls.x = inteiros(cls.flac)                             # a master como ela e: inteiros de 16 bits
        wav_c = os.path.join(p, "clipe.wav")
        sinais.gravar_wav(wav_c, som_do_clipe, SR_C)
        cls.clipe = os.path.join(p, "clipe.mp4")                # o som do clipe sem idioma, como numa captura
        rodar("-f", "lavfi", "-i", "color=c=black:s=64x48:r=25:d=%.3f" % dur_clipe, "-i", wav_c, "-c:v", "mpeg4",
              "-q:v", "10", "-c:a", "aac", "-b:a", "160k", "-shortest", cls.clipe)
        cls.film = core.sondar_arquivo(cls.clipe)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def musica(self, **kw):
        base = dict(arquivo=self.flac, faixa=0, nome="Banda - Canção", idioma="ger", tipo="musica",
                    modo_velocidade="fita")
        base.update(kw)
        return core.Dublagem(**base)

    def sincronizar(self, d, r, cortar=True):
        """O que a janela faz depois da medicao: aplica, mede a fita e as pontas."""
        core.aplicar_alinhamento(d, r, cortar=cortar)
        core.aplicar_fita(d, core.medir_fita(self.film, 0, d))
        core.aplicar_pontas(d, core.medir_pontas(self.film, 0, d))
        return d

    def gerar(self, d, nome):
        saida = os.path.join(self.pasta, nome)
        org = core.organizar_padrao(self.film, [d], [])
        org.idiomas = {self.film.audios[0].idx: d.idioma}       # o som do clipe leva o idioma da musica
        plano = core.idiomas_planejados(self.film, [d], [], org)
        registro = []
        core.montar(self.film, [d], saida, False, self.ferr, registro.append, lambda v: None, org=org)
        pos, _nomes, ref = core.posicoes_para_conferencia(self.film, [d], [], org, 0)
        return saida, pos[0], ref, core.conferir_idiomas(saida, plano), "\n".join(registro)


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestClipeEditado(Caso):
    INICIO, CORTE, PULA = 2.0, 30.0, 8.0

    @classmethod
    def setUpClass(cls):
        mus = sinais.musica(60.0, SR_M, semente=5)
        ed = np.concatenate([mus[:int(cls.CORTE * SR_M)], mus[int((cls.CORTE + cls.PULA) * SR_M):]])
        cls.preparar(mus, sinais.som_de_clipe(ed, SR_M, cls.INICIO, 58.0, sr=SR_C, ruido_db=-50.0, wow_ms=0.0), 58.0)

    def test_a_master_e_cortada_onde_o_clipe_corta(self):
        r = core.detectar(self.clipe, 0, self.flac, 0, fluxo_da_faixa="musica")
        self.assertEqual((r["status"], r["fluxo"]), ("CORTES", "musica"))
        cortes = r["relatorio"]["cortes"]
        self.assertEqual(len(cortes), 1)
        self.assertEqual(cortes[0]["tipo"], "corte")
        self.assertLess(abs(cortes[0]["t"] - (self.INICIO + self.CORTE)), 0.03)
        self.assertLess(abs(cortes[0]["salto_s"] - self.PULA), 0.005)
        self.assertTrue(r["relatorio"]["forma_de_onda"])
        d = self.sincronizar(self.musica(), r)
        self.assertEqual(len(d.trechos), 2)
        self.assertEqual((d.atempo, d.deriva, d.fade_entrada, d.fade_saida), (1.0, None, None, None))
        saida, pos, ref, idiomas, registro = self.gerar(d, "editado.mkv")
        # ---- a master entrou por copia de amostras: so os 8 ms de cada lado da emenda nao sao identicos
        self.assertIn("cópias exatas da master", registro)
        y = inteiros(saida, pos)
        x = self.x
        (f1, _, d1), (f2, _, d2) = d.trechos
        o1, o2 = int(round(f1 * SR_M)), int(round(f2 * SR_M))
        i1, i2 = int(round(d1 * SR_M)), int(round(d2 * SR_M))
        self.assertEqual(i1, 0)                                # a master desde a primeira amostra...
        self.assertFalse(y[:o1].any())                         # ...depois do silencio digital do atraso
        self.assertTrue(np.array_equal(y[o1:o2 - F], x[:o2 - F - o1]))
        self.assertTrue(np.array_equal(y[o2 + F:], x[i2 + F:i2 + len(y) - o2]))
        self.assertLess(abs((i2 - (i1 + o2 - o1)) / SR_M - self.PULA), 0.005)      # pulou os 8 s, e so eles
        self.assertEqual(len(y), o2 + len(x) - i2)             # e foi ate a ultima amostra da master
        # ---- a prova final, no arquivo: a cada segundo, a musica contra o som do clipe
        c = core.conferir_musica(saida, pos, ref, self.ferr)
        self.assertTrue(c["ok"])
        self.assertEqual((c["fora"], c["referencia"]), ([], "arquivo"))
        self.assertGreater(c["n"], 40)
        self.assertLess(max(abs(c["min_ms"]), abs(c["max_ms"])), 1.5, c)
        # ---- idiomas: o escolhido para a musica, e o som do clipe (que era "und") com o mesmo
        self.assertTrue(all(i["ok"] for i in idiomas), idiomas)
        self.assertEqual([s["tags"].get("language") for s in faixas(saida) if s["codec_type"] == "audio"],
                         ["ger", "ger"])
        self.assertNotIn("und", [i["idioma"] for i in idiomas if i["tipo"] == "audio"])

    def test_sem_aplicar_o_corte_a_conferencia_acusa(self):
        r = core.detectar(self.clipe, 0, self.flac, 0, fluxo_da_faixa="musica")
        d = self.sincronizar(self.musica(), r, cortar=False)   # "um atraso so": a master inteira, sem pular nada
        self.assertIsNone(d.trechos)
        # o corte do clipe nao vira um "fade-out" (a 1a ideia da medida das pontas, que deixaria o resto em silencio)
        self.assertEqual((d.fade_entrada, d.fade_saida), (None, None))
        saida, pos, ref, _idiomas, _registro = self.gerar(d, "sem_corte.mkv")
        c = core.conferir_musica(saida, pos, ref, self.ferr)
        self.assertTrue(c["ok"])
        # antes do corte a musica esta no lugar; depois dele esta 8 s fora e nao bate com nada: a conferencia ve
        self.assertGreater(c["janelas"], 50)
        self.assertGreater(c["sem_musica"], 0.3 * c["janelas"], c)
        self.assertLess(max(abs(c["min_ms"]), abs(c["max_ms"])), 1.5, c)       # (o que bate, bate no lugar)

    def test_a_prova_final_sem_o_som_do_clipe_no_arquivo(self):
        """Se o som original do clipe nao vai para o arquivo final, a musica e conferida contra o clipe original."""
        r = core.detectar(self.clipe, 0, self.flac, 0, fluxo_da_faixa="musica")
        d = self.sincronizar(self.musica(), r)
        saida = os.path.join(self.pasta, "so_a_musica.mkv")
        org = core.organizar_padrao(self.film, [d], [])
        org.manter = {f.idx for f in self.film.faixas if f.tipo != "audio"}
        core.montar(self.film, [d], saida, False, self.ferr, lambda m: None, lambda v: None, org=org)
        pos, _nomes, ref = core.posicoes_para_conferencia(self.film, [d], [], org, 0)
        self.assertIsNone(ref)
        self.assertEqual(len([s for s in faixas(saida) if s["codec_type"] == "audio"]), 1)
        c = core.conferir_musica(saida, pos[0], None, self.ferr, clipe=(self.clipe, 0))
        self.assertTrue(c["ok"])
        self.assertEqual((c["fora"], c["referencia"]), ([], "original"))
        self.assertLess(max(abs(c["min_ms"]), abs(c["max_ms"])), 1.5, c)
        self.assertFalse(core.conferir_musica(saida, pos[0], None, self.ferr)["ok"])     # sem ter com o que comparar


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestClipeDeFitaComCorte(Caso):
    INICIO, VELOCIDADE = 3.0, 1.0008

    @classmethod
    def setUpClass(cls):
        mus = sinais.musica(70.0, SR_M, semente=9)
        ed = np.concatenate([mus[:int(40 * SR_M)], mus[int(25 * SR_M):]])      # volta 15 s e segue (repete)
        cls.deriva = sinais.deriva_vhs(30.0, 3)
        cls.preparar(mus, sinais.som_de_clipe(ed, SR_M, cls.INICIO, 90.0, sr=SR_C, velocidade=cls.VELOCIDADE,
                                              deriva=cls.deriva, ruido_db=-38.0, wow_ms=0.5), 90.0)

    def test_cortes_e_curva_da_fita_juntos(self):
        r = core.detectar(self.clipe, 0, self.flac, 0, fluxo_da_faixa="musica")
        self.assertEqual(r["status"], "CORTES")
        cortes = r["relatorio"]["cortes"]
        self.assertEqual(len(cortes), 1)
        self.assertLess(abs(cortes[0]["salto_s"] + 15.0), 0.01)               # negativo: a master volta 15 s
        d = self.sincronizar(self.musica(), r)
        self.assertEqual(len(d.trechos), 2)
        self.assertIsNotNone(d.deriva)                                        # a fita e seguida mesmo com cortes
        self.assertTrue(d.segue_fita())
        self.assertLess(abs(1.0 / d.atempo - 1.0 / self.VELOCIDADE), 6e-4)
        saida, pos, ref, idiomas, registro = self.gerar(d, "fita.mkv")
        self.assertIn("reamostrada", registro)                                # dito com todas as letras
        self.assertNotIn("cópias exatas da master", registro)
        self.assertEqual([s["codec_name"] for s in faixas(saida) if s["codec_type"] == "audio"][pos], "flac")
        c = core.conferir_musica(saida, pos, ref, self.ferr)
        self.assertTrue(c["ok"])
        self.assertEqual(c["fora"], [])
        self.assertGreater(c["n"], 60)
        self.assertLess(max(abs(c["min_ms"]), abs(c["max_ms"])), 3.0, c)
        self.assertTrue(all(i["ok"] for i in idiomas), idiomas)


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestLoopNumClipeDeFita(Caso):
    """O caso relatado: musica repetitiva, FLAC de alta qualidade, clipe de fita."""
    INICIO, VELOCIDADE = 2.5, 1.0008

    @classmethod
    def setUpClass(cls):
        mus = sinais.loop_repetitivo(100.0, SR_M, bpm=150.0, semente=2, intro_compassos=12)
        cls.preparar(mus, sinais.som_de_clipe(mus, SR_M, cls.INICIO, 106.0, sr=SR_C, velocidade=cls.VELOCIDADE,
                                              deriva=sinais.deriva_vhs(40.0, 1), ruido_db=-38.0, wow_ms=0.5), 106.0)

    def test_sem_cortes_sem_fade_e_no_lugar(self):
        r = core.detectar(self.clipe, 0, self.flac, 0, fluxo_da_faixa="musica")
        self.assertIn(r["status"], ("DERIVA", "VELOCIDADE"))                  # so a velocidade da fita; nada de CORTES
        self.assertEqual(r["relatorio"]["cortes"], [])
        self.assertEqual(len(r["pedacos"]), 1)
        d = self.sincronizar(self.musica(), r)
        self.assertIsNone(d.trechos)
        self.assertEqual((d.fade_entrada, d.fade_saida), (None, None))        # nenhum fade inventado
        self.assertTrue(d.segue_fita())
        saida, pos, ref, _idiomas, _registro = self.gerar(d, "loop.mkv")
        c = core.conferir_musica(saida, pos, ref, self.ferr)
        self.assertTrue(c["ok"])
        self.assertEqual(c["fora"], [])
        self.assertGreater(c["n"], 80)
        self.assertLess(max(abs(c["min_ms"]), abs(c["max_ms"])), 3.0, c)
        # a primeira nota entra inteira: os primeiros 50 ms tem a mesma forca que na master
        y = inteiros(saida, pos, 24)[:, 0].astype(np.float64) / 256.0
        x = self.x[:, 0].astype(np.float64)
        i0 = int(np.argmax(np.abs(y) > 200))                                  # onde a musica comeca no arquivo
        self.assertLess(abs(i0 / SR_M - d.atraso_ms / 1000.0), 0.02)
        k = int(0.05 * SR_M)
        forca = float(np.sqrt(np.mean(y[i0:i0 + k] ** 2)) / np.sqrt(np.mean(x[:k] ** 2)))
        self.assertAlmostEqual(forca, 1.0, delta=0.05)


@unittest.skipUnless(TEM_QT and TEM_FFMPEG, "precisa do PySide6 e do FFmpeg")
class TestJanelaClipeEditado(Caso):
    """O mesmo clipe editado, agora pela janela: do assistente de entrada ate a conferencia do arquivo gerado."""
    INICIO, CORTE, PULA = 2.0, 30.0, 8.0

    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        mus = sinais.musica(60.0, SR_M, semente=5)
        ed = np.concatenate([mus[:int(cls.CORTE * SR_M)], mus[int((cls.CORTE + cls.PULA) * SR_M):]])
        cls.preparar(mus, sinais.som_de_clipe(ed, SR_M, cls.INICIO, 58.0, sr=SR_C, ruido_db=-50.0, wow_ms=0.0), 58.0)
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                          os.path.join(cls.pasta, "config"))

    def setUp(self):
        self.avisos, self.erros, self.perguntas, self.cortes = [], [], [], []
        self._orig = (QMessageBox.information, QFileDialog.getSaveFileName)
        QMessageBox.information = staticmethod(lambda *a, **k: self.avisos.append(a[2] if len(a) > 2 else ""))
        self.j = self.gui.Janela()
        self.j.erro = lambda titulo, detalhe, **_kw: self.erros.append((titulo, detalhe))
        self.j._confirmar = lambda texto: (self.perguntas.append(texto), True)[1]
        self.resposta = "aplicar"
        self.j._perguntar_cortes = lambda r, linhas: (self.cortes.append(linhas), self.resposta)[1]
        self.j.show()
        self.j._carregar_filme(self.clipe)
        self.esperar(lambda: self.j.film is not None)

    def tearDown(self):
        QMessageBox.information, QFileDialog.getSaveFileName = self._orig
        self.j.close()
        self.app.processEvents()

    def esperar(self, cond, limite=120.0):
        fim = time.monotonic() + limite
        while time.monotonic() < fim:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def detectar(self):
        j = self.j
        j._adicionar_arquivos([self.flac], escolha={"fluxo": "musica", "idioma": "ger", "pontas": "auto",
                                                    "idioma_no_clipe": True})
        d = j.dubs[0]
        j.acao_detectar()
        self.assertTrue(self.esperar(lambda: not j._ocupado() and (d.pontas_sinc or d.status)), "nao detectou")
        self.assertTrue(self.esperar(lambda: not j._ocupado()), "as medidas nao terminaram")
        return d

    def gerar(self, nome):
        j = self.j
        saida = os.path.join(self.pasta, nome)
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        j.acao_gerar(False)
        self.assertTrue(self.esperar(lambda: not j._ocupado()), "a geracao nao terminou")
        return saida

    def test_do_assistente_ao_arquivo_conferido(self):
        j = self.j
        d = self.detectar()
        self.assertEqual(self.erros, [])
        # a pessoa viu o corte provado, com o lugar e o tamanho, antes de qualquer coisa ser cortada
        self.assertEqual(len(self.cortes), 1)
        self.assertEqual(len(self.cortes[0]), 1)
        self.assertIn("o clipe pula 8.00", self.cortes[0][0])
        self.assertIn("0:32", self.cortes[0][0])
        self.assertEqual(len(d.trechos), 2)
        self.assertEqual((d.atempo, d.deriva, d.fade_entrada, d.fade_saida), (1.0, None, None, None))
        self.assertEqual(len(d.relatorio["cortes"]), 1)
        self.assertIn("2 trechos", d.status)
        # as regras de dublagem nao estao a mao numa musica
        self.assertFalse(j.b_video.isEnabled() if hasattr(j, "b_video") else False)
        saida = self.gerar("janela_editado.mkv")
        self.assertEqual((self.erros, self.perguntas), ([], []))
        registro = j.txt_log.toPlainText()
        self.assertIn("cópias exatas da master", registro)
        self.assertIn("sincronia medida no arquivo gerado", registro)
        self.assertIn("idiomas gravados e conferidos no arquivo", registro)
        self.assertNotIn("ATENÇÃO", registro)
        self.assertEqual([s["tags"].get("language") for s in faixas(saida) if s["codec_type"] == "audio"],
                         ["ger", "ger"])
        self.assertTrue(any("Arquivo final gerado" in a for a in self.avisos), self.avisos)
        # o projeto guarda os cortes e o relatorio da prova
        projeto = os.path.join(self.pasta, "clipe.eternaldub")
        core.salvar_projeto(projeto, j.film.caminho, 0, j.dubs, org=j._organizacao())
        p = core.abrir_projeto(projeto)
        self.assertEqual(p["versao"], core.PROJETO_VERSAO)
        self.assertEqual(len(p["dublagens"][0].trechos), 2)
        self.assertEqual(len(p["dublagens"][0].relatorio["cortes"]), 1)
        self.assertEqual((p["dublagens"][0].tipo, p["dublagens"][0].idioma, p["dublagens"][0].pontas_modo), ("musica", "ger", "auto"))

    def test_sem_os_cortes_o_arquivo_sai_com_aviso_de_problema(self):
        j = self.j
        self.resposta = "um"                                   # "Nao cortar (um atraso so)"
        d = self.detectar()
        self.assertIsNone(d.trechos)
        self.assertEqual((d.fade_entrada, d.fade_saida), (None, None))
        saida = self.gerar("janela_sem_corte.mkv")
        self.assertTrue(os.path.exists(saida))
        self.assertEqual(len(self.erros), 1)                   # gerou, mas com o aviso em janela de erro
        self.assertIn("problema", self.erros[0][0])
        self.assertIn("não bate com o som do clipe", self.erros[0][1])
        self.assertFalse(any("Arquivo final gerado" in a for a in self.avisos), self.avisos)


if __name__ == "__main__":
    unittest.main(verbosity=2)
