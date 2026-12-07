# SPDX-License-Identifier: MIT
"""
1.5: videoclipes de fita (VHS). A velocidade da fita varia um pouco e devagar ao longo da musica; o EternalDub mede a
curva dessa variacao no clipe (EternalDub_musica.medir_fita) e a musica em alta qualidade acompanha, reamostrada
continuamente como uma fita (ReamostradorFita / core.TocadorFita), no arquivo final e na previa.
"""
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

import numpy as np

import sinais
import EternalDub_musica as musica
import detectar_atraso as da

try:
    import EternalDub_core as core
    import EternalDub_audio as audio
    TEM_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
except Exception:                                   # pragma: no cover
    TEM_FFMPEG = False

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False

SR_M, SR_C = 44100, 48000
INICIO = 1.5


def oscilacao(t):
    """A fita de teste: +-33 ms, devagar (ciclos de 40 s e 23 s), como num VHS."""
    return 0.025 * np.sin(2 * np.pi * np.asarray(t) / 40.0 + 0.5) + 0.008 * np.sin(2 * np.pi * np.asarray(t) / 23.0)


def rodar(*cmd):
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)


# ============================================================ so numpy
class TestFitaNumerica(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mus = sinais.musica(70.0)
        cls.mus8 = sinais.para_8k(cls.mus, SR_M)
        clip = sinais.som_de_clipe(cls.mus, SR_M, INICIO, 60.0, sr=SR_C, deriva=oscilacao)
        cls.clip8 = sinais.para_8k(clip, SR_C)
        cls.estavel8 = sinais.para_8k(sinais.som_de_clipe(cls.mus, SR_M, INICIO, 60.0, sr=SR_C), SR_C)

    def test_suavizador_e_a_solucao_exata(self):
        rs = np.random.RandomState(0)
        for m in (3, 4, 9, 60):
            t = np.sort(rs.uniform(0, m - 1, 3 * m))
            y = np.sin(t / 3) + 0.01 * rs.randn(len(t))
            w = rs.uniform(0.2, 1, len(t))
            g, z, _, _ = musica.suavizar_curva(t, y, w, passo=1.0, suave=10.0, iteracoes=1)
            G = len(g)
            i = np.clip((t - g[0]).astype(int), 0, G - 2)
            f = t - g[i]
            A = np.zeros((len(t), G))
            A[np.arange(len(t)), i], A[np.arange(len(t)), i + 1] = 1 - f, f
            D = np.diff(np.eye(G), 2, axis=0)
            densa = np.linalg.solve(A.T @ (A * w[:, None]) + 10.0 * D.T @ D, A.T @ (w * y))
            self.assertLess(float(np.abs(z - densa).max()), 1e-9, m)

    def test_curva_passa_pelos_pontos(self):
        c = musica.CurvaFita({"t0": 2.0, "passo": 1.0, "d": [0.0, 0.01, 0.015, 0.012, 0.0]})
        np.testing.assert_allclose(c(np.array([2.0, 3.0, 4.0, 5.0, 6.0])), [0.0, 0.01, 0.015, 0.012, 0.0], atol=1e-12)
        np.testing.assert_allclose(c(np.array([-5.0, 99.0])), [0.0, 0.0], atol=1e-12)    # fora: o valor da ponta
        self.assertEqual(c.faixa(), (0.0, 0.015))

    def test_reamostrador_e_quase_perfeito(self):
        """Tons ate 19 kHz, velocidade constante, +0,4% e uma fita de 30 ms: erro abaixo de -90 dB."""
        def sinal(t):
            return sum(a * np.sin(2 * np.pi * f * t + ph) for a, f, ph in
                       ((0.3, 97.0, 0.1), (0.2, 1003.0, 1.0), (0.15, 5021.0, 2.0), (0.1, 12007.0, 0.5),
                        (0.08, 19009.0, 1.5)))
        x = sinal(np.arange(10 * SR_M) / SR_M).astype(np.float32)[:, None]
        for u in (lambda n: n * 1.0 + 0.37, lambda n: n * 1.004 + 3.2,
                  lambda n: n + 0.030 * SR_M * np.sin(2 * np.pi * n / SR_M / 7.0) + 100.0):
            lido = [0]

            def ler(k):
                a = x[lido[0]:lido[0] + k]
                lido[0] += len(a)
                return a
            R = musica.ReamostradorFita(ler, 1)
            p = u(np.arange(int(8 * SR_M)))
            y = np.concatenate([R.gerar(p[k:k + 7919]) for k in range(0, len(p), 7919)])[:, 0]  # blocos tortos
            e = (y - sinal(p / SR_M))[SR_M // 10:-SR_M // 10]
            ref = sinal(p / SR_M)[SR_M // 10:-SR_M // 10]
            self.assertLess(20 * np.log10(np.sqrt(np.mean(e ** 2)) / np.sqrt(np.mean(ref ** 2))), -90.0)

    def test_reamostrador_silencio_fora_da_entrada(self):
        x = np.ones((1000, 2), np.float32)
        lido = [0]

        def ler(k):
            a = x[lido[0]:lido[0] + k]
            lido[0] += len(a)
            return a
        R = musica.ReamostradorFita(ler, 2)
        y = R.gerar(np.arange(-200.0, 1300.0))
        self.assertLess(float(np.abs(y[:150]).max()), 1e-6)          # antes do comeco
        np.testing.assert_allclose(y[300:1100], 1.0, atol=1e-4)      # dentro (ganho 1 em qualquer fase)
        self.assertLess(float(np.abs(y[-150:]).max()), 1e-6)         # depois do fim
        self.assertTrue(R.acabou(1300.0))

    def test_mede_a_curva(self):
        r = musica.medir_fita(self.clip8, self.mus8, [[INICIO, 1e7, 0.0]], 1.0, 8000)
        self.assertTrue(r["ok"])
        self.assertIsNotNone(r["curva"])
        c = musica.CurvaFita(r["curva"])
        tt = np.arange(4.0, 59.5, 0.5)                       # (a musica comeca em 1,5 s e o clipe vai ate 60 s)
        erro = c(tt) + r["ajuste_s"] - oscilacao(tt)
        self.assertLess(float(np.sqrt(np.mean(erro ** 2))), 0.0005)
        self.assertLess(float(np.abs(erro).max()), 0.0015)
        tt = np.arange(1.5, 60.0, 0.5)                       # desde a 1a nota (a fita de teste muda rapido: 3,5 ms/s)
        erro = c(tt) + r["ajuste_s"] - oscilacao(tt)
        self.assertLess(float(np.abs(erro).max()), 0.005)
        verdade = 1000.0 * oscilacao(np.linspace(1.5, 60.0, 4000))
        lo, hi = r["faixa_ms"]
        self.assertAlmostEqual(lo, float(verdade.min()), delta=2.0)
        self.assertAlmostEqual(hi, float(verdade.max()), delta=2.0)

    def test_fita_estavel_nao_vira_curva(self):
        r = musica.medir_fita(self.estavel8, self.mus8, [[INICIO, 1e7, 0.0]], 1.0, 8000)
        self.assertTrue(r["ok"])
        self.assertIsNone(r["curva"])

    def test_sem_a_musica_nao_inventa(self):
        ruido = (np.random.RandomState(5).randn(len(self.clip8)) * 0.1).astype(np.float32)
        r = musica.medir_fita(ruido, self.mus8, [[INICIO, 1e7, 0.0]], 1.0, 8000)
        self.assertIsNone(r["curva"])

    def test_deteccao_nao_confunde_fita_com_cortes(self):
        res = da.analisar_musica(self.clip8, self.mus8)
        self.assertNotEqual(res["status"], "CORTES")
        self.assertIn("fita_ms", res)
        self.assertLess(abs(res["atraso"] - INICIO), 0.04)


# ============================================================ arquivo final, previa e projeto (FFmpeg)
@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestFitaMontagem(unittest.TestCase):
    DUR = 60.0

    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_fita_")
        cls.ferr = core.achar_ferramentas()
        cls.mus = sinais.musica(70.0)
        wav = os.path.join(p, "musica.wav")
        sinais.gravar_wav_estereo(wav, cls.mus, SR_M)
        cls.flac = os.path.join(p, "musica.flac")
        rodar("ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", "flac", "-metadata", "ARTIST=Banda Fita",
              "-metadata", "TITLE=Canção da Fita", cls.flac)
        cls.ref = sinais.decodificar(cls.flac, 0, SR_M)                   # mono, 44,1 kHz
        y = sinais.som_de_clipe(cls.mus, SR_M, INICIO, cls.DUR, sr=SR_C, fade_out=(55.0, 3.0), deriva=oscilacao)
        wav_c = os.path.join(p, "clipe.wav")
        sinais.gravar_wav(wav_c, y, SR_C)
        cls.clipe = os.path.join(p, "Banda Fita - Canção da Fita (VHS).mkv")     # (FLAC: sem o atraso do AAC)
        rodar("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x48:r=25:d=%.3f" % cls.DUR,
              "-i", wav_c, "-c:v", "mpeg4", "-q:v", "10", "-c:a", "flac", "-shortest", cls.clipe)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def musica(self, **kw):
        base = dict(arquivo=self.flac, faixa=0, nome="Banda Fita - Canção da Fita", idioma="und", tipo="musica",
                    modo_velocidade="fita")
        base.update(kw)
        return core.Dublagem(**base)

    def sincronizada(self):
        film = core.sondar_arquivo(self.clipe)
        r = core.detectar(self.clipe, 0, self.flac, 0, musica=True)
        self.assertNotEqual(r["status"], "CORTES")
        self.assertIsNotNone(r.get("fita_ms"))
        d = self.musica(atraso_ms=r["atraso_ms"], atempo=r["atempo"])
        self.assertTrue(core.fita_desatualizada(d))
        core.aplicar_fita(d, core.medir_fita(film, 0, d))
        self.assertTrue(d.segue_fita())
        self.assertFalse(core.fita_desatualizada(d))
        return film, d

    def erro_ms(self, x, t, dur=0.5, raio_ms=4.0):
        """Onde a musica do arquivo esta em t (tempo do video), comparada com a verdade (ms), e a correlacao."""
        n, R = int(dur * SR_M), int(raio_ms / 1000.0 * SR_M)
        seg = x[int(round(t * SR_M)):int(round(t * SR_M)) + n].astype(np.float64)
        tt = t + (np.arange(n + 2 * R) - R) / SR_M
        e = np.interp((tt + oscilacao(tt) - INICIO) * SR_M, np.arange(len(self.ref)), self.ref)
        c = np.correlate(e, seg, mode="valid")
        k = int(np.argmax(c))
        norma = np.linalg.norm(seg) * np.linalg.norm(e[k:k + n]) + 1e-12
        return 1000.0 * (k - R) / SR_M, float(c[k] / norma)

    def test_fluxo_completo(self):
        film, d = self.sincronizada()
        core.aplicar_pontas(d, core.medir_pontas(film, 0, d))
        self.assertIsNotNone(d.fade_saida)
        self.assertFalse(core.pontas_desatualizadas(d))
        org = core.organizar_padrao(film, [d], [])
        saida = os.path.join(self.pasta, "final.mkv")
        msgs = []
        core.montar(film, [d], saida, False, self.ferr, msgs.append, lambda v: None, org=org)
        self.assertTrue(any("seguindo a velocidade da fita" in m for m in msgs), msgs)
        x = sinais.decodificar(saida, 0, SR_M)                             # a musica e a 1a faixa de audio
        for t in (8.0, 16.0, 24.0, 32.0, 40.0, 48.0):
            ms, c = self.erro_ms(x, t)
            self.assertLess(abs(ms), 1.5, "t=%.0f: %.2f ms" % (t, ms))
            self.assertGreater(c, 0.8)
        self.assertLessEqual(len(x) / SR_M, core.fim_do_video(film) + 0.05)   # nada depois do fim do video

    def test_sem_a_fita_ficaria_fora_do_lugar(self):
        """Controle: a mesma musica sem seguir a fita fica dezenas de ms fora do lugar em parte do clipe."""
        film, d = self.sincronizada()
        d.seguir_fita = False
        self.assertIsNone(core.curva_fita(d))
        saida = os.path.join(self.pasta, "sem_fita.flac")
        core.montar_por_pedacos(d.arquivo, d.faixa, core.pedacos_efetivos(d), d.atempo, saida, self.ferr,
                                limite_s=core.limite_da_faixa(d, film), modo_velocidade="fita",
                                dur_s=core.duracao_da_faixa(d))
        x = sinais.decodificar(saida, 0, SR_M)
        self.assertGreater(max(abs(self.erro_ms(x, t, raio_ms=45.0)[0]) for t in (8.0, 24.0, 40.0)), 10.0)

    def test_previa_igual_ao_arquivo(self):
        film, d = self.sincronizada()
        d.fade_saida, d.pontas_sinc = [55.0, 58.0, "cos"], core.assinatura_sinc(d)
        lim = core.limite_da_faixa(d, film)
        final = os.path.join(self.pasta, "previa_ref.flac")
        core.master.montar_musica(d.arquivo, d.faixa, core.pedacos_efetivos(d), d.atempo, final, self.ferr,
                                  limite_s=lim, fades=d.fades(), fita=core.curva_fita(d))   # (como core.montar)
        ref = sinais.decodificar(final)                                    # 48 kHz mono, como a previa
        for t0, t1 in ((0.0, 3.0), (20.3, 23.0), (54.0, 59.0)):
            blocos = []
            audio.Previa(self.ferr, "dub", t0, t1, dub=d, limite_s=lim).executar(blocos.append)
            x = np.concatenate(blocos)
            esperado = ref[int(round(t0 * SR_C)):int(round(t1 * SR_C))]
            n = min(len(x), len(esperado))
            self.assertAlmostEqual(len(x), int(round(t1 * SR_C)) - int(round(t0 * SR_C)), delta=2)
            borda = int(0.02 * SR_C)
            a, b = x[borda:n - borda].astype(np.float64), esperado[borda:n - borda].astype(np.float64)
            K = int(0.002 * SR_C)
            cs = [float(np.dot(a[K + k:len(a) - K + k], b[K:len(b) - K]) /
                        (np.linalg.norm(a[K + k:len(a) - K + k]) * np.linalg.norm(b[K:len(b) - K]) + 1e-12))
                  for k in range(-K, K + 1)]
            k = int(np.argmax(cs)) - K
            self.assertEqual(k, 0, "janela %.1f-%.1f: deslocada %d amostras" % (t0, t1, k))
            self.assertGreater(cs[K], 0.99, "janela %.1f-%.1f: correlacao %.5f" % (t0, t1, cs[K]))
            self.assertAlmostEqual(float(np.linalg.norm(a) / np.linalg.norm(b)), 1.0, delta=0.02)

    def test_curva_acompanha_o_atraso_mas_nao_a_velocidade(self):
        _, d = self.sincronizada()
        sinc = core.assinatura_sinc(d)
        d.atraso_ms += 10                                  # ajuste fino na mao: a curva vai junto
        self.assertTrue(d.segue_fita())
        self.assertNotEqual(core.assinatura_sinc(d), sinc)   # (as pontas sao medidas de novo)
        d.atempo *= 1.001                                  # outra velocidade: a curva nao vale mais
        self.assertFalse(d.segue_fita())
        self.assertTrue(core.fita_desatualizada(d))
        d.atempo /= 1.001
        d.trechos = [[0.0, 30.0, 0.0], [30.0, 60.0, 30.5]]   # 1.6: com trechos a curva tambem e seguida, mas a que
        self.assertFalse(d.segue_fita())                     # foi medida sem eles nao vale: e medida de novo
        self.assertTrue(core.fita_desatualizada(d))

    def test_projeto_guarda_a_fita(self):
        _, d = self.sincronizada()
        caminho = os.path.join(self.pasta, "clipe.eternaldub")
        core.salvar_projeto(caminho, self.clipe, 0, [d])
        with open(caminho, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["versao"], core.PROJETO_VERSAO)
        p = core.abrir_projeto(caminho)
        e = p["dublagens"][0]
        self.assertEqual((e.deriva, e.fita_sinc, e.seguir_fita, e.atraso_ms), (d.deriva, d.fita_sinc, True, d.atraso_ms))
        self.assertTrue(e.segue_fita())


# ============================================================ clipes com Opus/AAC (o audio "comeca antes do zero")
def _tem_encoder(nome):
    try:
        p = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30)
        return (" %s " % nome) in p.stdout
    except Exception:                               # pragma: no cover
        return False


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestClipeComAtrasoDeCodec(unittest.TestCase):
    """
    Clipes baixados quase sempre tem Opus ou AAC, que guardam um "atraso do codec": o 1o pacote fica antes do zero
    (-7 ms no Opus, -21 ms no AAC dentro do MKV). Cada versao do FFmpeg poe isso num lugar (a 6.x empurra o arquivo
    todo para frente, a 8.x nao), mas a leitura para medir e o arquivo final usam a mesma regra: a musica tem de sair
    colada no som do clipe DENTRO do arquivo gerado, como os players mostram (tempos dos pacotes respeitados).
    """
    DUR = 40.0

    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_codec_")
        cls.ferr = core.achar_ferramentas()
        cls.mus = sinais.musica(50.0)
        wav = os.path.join(p, "musica.wav")
        sinais.gravar_wav_estereo(wav, cls.mus, SR_M)
        cls.flac = os.path.join(p, "musica.flac")
        rodar("ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", "flac", cls.flac)
        y = sinais.som_de_clipe(cls.mus, SR_M, INICIO, cls.DUR, sr=SR_C, deriva=oscilacao)
        cls.wav_c = os.path.join(p, "clipe.wav")
        sinais.gravar_wav(cls.wav_c, y, SR_C)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def gerar(self, nome, *codec):
        clipe = os.path.join(self.pasta, nome + ".mkv")
        rodar("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x48:r=25:d=%.3f" % self.DUR,
              "-i", self.wav_c, "-c:v", "mpeg4", "-q:v", "10", *codec, "-shortest", clipe)
        film = core.sondar_arquivo(clipe)
        r = core.detectar(clipe, 0, self.flac, 0, musica=True)
        d = core.Dublagem(arquivo=self.flac, faixa=0, nome="Musica", idioma="und", tipo="musica",
                          modo_velocidade="fita", atraso_ms=r["atraso_ms"], atempo=r["atempo"])
        core.aplicar_fita(d, core.medir_fita(film, 0, d))
        self.assertTrue(d.segue_fita())
        saida = os.path.join(self.pasta, nome + "_final.mkv")
        core.montar(film, [d], saida, False, self.ferr, lambda m: None, lambda v: None,
                    org=core.organizar_padrao(film, [d], []))
        return clipe, saida

    def conferir(self, clipe, saida):
        mus = sinais.para_8k(sinais.decodificar(saida, 0, SR_C), SR_C)     # a musica (1a faixa de audio)
        som = sinais.para_8k(sinais.decodificar(saida, 1, SR_C), SR_C)     # o som original do clipe, copiado
        W = int(4.0 * da.SR_AUDIO)
        medidas = []
        for t in np.arange(4.0, self.DUR - 6.0, 3.0):
            a = int(t * da.SR_AUDIO)
            atraso, pico, segundo = musica._atraso_gcc(som[a:a + W], mus[a:a + W], da.SR_AUDIO, 0.1)
            if pico > 1.5 * max(segundo, 1e-9):
                medidas.append(1000.0 * atraso)
        self.assertGreater(len(medidas), 6)
        m = np.array(medidas)
        self.assertLess(abs(float(np.median(m))), 1.0, "musica fora do som do clipe: %s ms" % np.round(m, 2))
        self.assertLess(float(np.max(np.abs(m))), 2.0, np.round(m, 2))
        # e o clipe continua com a imagem e o som juntos como no original (os dois andam o mesmo tanto, ou nada)
        def inicio(arq, sel):            # 1o quadro decodificado (o 1o pacote de AAC pode sumir inteiro no atraso)
            p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", sel, "-show_entries", "frame=pts_time",
                                "-read_intervals", "%+#8", "-of", "csv=p=0", arq], capture_output=True, text=True)
            return float(next(v for v in p.stdout.split() if v.strip(",") not in ("", "N/A")).strip(","))
        antes = inicio(clipe, "v:0") - inicio(clipe, "a:0")
        depois = inicio(saida, "v:0") - inicio(saida, "a:1")
        self.assertAlmostEqual(antes, depois, delta=0.0011)

    @unittest.skipUnless(_tem_encoder("libopus"), "FFmpeg sem libopus")
    def test_clipe_opus(self):
        self.conferir(*self.gerar("opus", "-c:a", "libopus", "-b:a", "96k"))

    def test_clipe_aac(self):
        self.conferir(*self.gerar("aac", "-c:a", "aac", "-b:a", "128k"))

    def test_cache_separa_versoes_do_ffmpeg(self):
        """O audio de analise lido por um FFmpeg nao serve para outro (cada versao poe o atraso do codec num lugar)."""
        clipe = os.path.join(self.pasta, "chave.mkv")
        shutil.copy(self.wav_c, clipe)
        antes, exe = core._chave(clipe, 0), da.FFMPEG
        try:
            da.FFMPEG = sys.executable                    # qualquer outro programa que exista
            self.assertNotEqual(core._chave(clipe, 0), antes)
        finally:
            da.FFMPEG = exe
        self.assertEqual(core._chave(clipe, 0), antes)


# ============================================================ janela (PySide6 + FFmpeg)
@unittest.skipUnless(TEM_QT and TEM_FFMPEG, "precisa do PySide6 e do FFmpeg")
class TestJanelaFita(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        import EternalDub_i18n as i18n
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_janela_fita_")
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(p, "config"))
        mus = sinais.musica(50.0)
        wav = os.path.join(p, "m.wav")
        sinais.gravar_wav_estereo(wav, mus, SR_M)
        cls.flac = os.path.join(p, "musica.flac")
        rodar("ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", "flac", "-metadata", "ARTIST=Banda Fita",
              "-metadata", "TITLE=Canção da Fita", cls.flac)
        y = sinais.som_de_clipe(mus, SR_M, INICIO, 44.0, sr=SR_C, fade_out=(39.0, 3.0), deriva=oscilacao)
        wav_c = os.path.join(p, "c.wav")
        sinais.gravar_wav(wav_c, y, SR_C)
        cls.clipe = os.path.join(p, "Banda Fita - Canção (VHS).mkv")
        rodar("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x48:r=25:d=44", "-i", wav_c,
              "-c:v", "mpeg4", "-q:v", "10", "-c:a", "flac", "-shortest", cls.clipe)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def setUp(self):
        self.avisos, self.erros = [], []
        self._orig = (QMessageBox.information, QFileDialog.getSaveFileName)
        QMessageBox.information = staticmethod(lambda *a, **k: self.avisos.append(a[2] if len(a) > 2 else ""))
        self.j = self.gui.Janela()
        self.j.erro = lambda titulo, detalhe, **_kw: self.erros.append((titulo, detalhe))
        self.j._perguntar_velocidade = lambda r, mus: "fita"
        self.perguntas = []                                 # (perguntas de sim/nao: sem janela modal nos testes)
        self.j._confirmar = lambda texto: (self.perguntas.append(texto), True)[1]
        self.j.show()
        self.j._carregar_filme(self.clipe)

    def tearDown(self):
        QMessageBox.information, QFileDialog.getSaveFileName = self._orig
        self.j.player.parar(silencioso=True)
        self.j.close()
        self.j.carregador.encerrar()

    def esperar(self, cond, limite=120.0):
        fim = time.monotonic() + limite
        while time.monotonic() < fim:
            QApplication.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_detecta_mede_a_fita_e_gera(self):
        j = self.j
        j._adicionar_arquivos([self.flac], escolha=sinais.ESCOLHA_MUS)
        d = j.dubs[0]
        self.assertTrue(d.eh_musica())
        j.acao_detectar()
        self.assertTrue(self.esperar(lambda: not j._ocupado() and not j._fila and d.pontas_sinc), "nao terminou")
        self.assertEqual(self.erros, [])
        self.assertTrue(d.segue_fita())                                   # medida sozinha depois de detectar
        self.assertFalse(j.caixa_fita.isHidden())
        self.assertIn("acompanha", j.lbl_fita.text())
        self.assertIn("Fita de", j.txt_log.toPlainText())
        self.assertEqual(d.pontas_sinc, core.assinatura_sinc(d))           # pontas medidas COM a curva
        saida = os.path.join(self.pasta, "final.mkv")
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saida, ""))
        j.acao_gerar(False)
        self.assertTrue(self.esperar(lambda: not j._ocupado() and not j._fila, 180), "a geracao nao terminou")
        self.assertEqual(self.erros, [])
        self.assertEqual(self.perguntas, [])                               # (nenhuma faixa ficou sem idioma)
        registro = j.txt_log.toPlainText()
        self.assertIn("seguindo a velocidade da fita", registro)
        self.assertIn("sincronia medida no arquivo gerado", registro)      # 1.6: a prova final, a cada segundo
        self.assertNotIn("ATENÇÃO, mais de 5 ms fora", registro)
        self.assertTrue(any("sincronizada" in a for a in self.avisos), self.avisos)
        # desligar: a musica volta a seguir uma velocidade so, e Desfazer devolve a curva
        j.chk_fita.setChecked(False)
        self.assertFalse(d.segue_fita())
        self.assertTrue(self.esperar(lambda: not j._ocupado() and not j._fila))
        self.assertIn("Desligado", j.lbl_fita.text())
        while not d.seguir_fita and j._hist.get(id(d)) and j._hist[id(d)].passado:
            j.acao_desfazer()
        self.assertTrue(d.segue_fita())


if __name__ == "__main__":
    unittest.main()
