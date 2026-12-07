# SPDX-License-Identifier: MIT
"""
1.6: A MASTER NA MEMORIA (EternalDub_master): leitura conferida e montagem exata por indice de amostra.

A musica de um videoclipe e a master do arquivista (um FLAC de LP ou de CD). O que se confere aqui, com FFmpeg:
  * a leitura e conferida de tres jeitos (retorno do decodificador, contagem de amostras, MD5 do STREAMINFO) e um
    FLAC danificado PARA tudo, em vez de virar silencio ou um corte calado no arquivo final;
  * sem mudanca de velocidade, a master entra por COPIA de amostras: identica do primeiro ao ultimo numero,
    inclusive a primeira amostra (a 1.5 punha 8 ms de fade-in nela);
  * so mudam as amostras de uma transicao de 8 ms: onde o VIDEO corta a musica e em cada emenda de corte;
  * com velocidade de fita, cada amostra sai do ponto exato da master (mapeamento de tempo conferido contra um
    sinal conhecido), com erro do tamanho do passo dos 24 bits.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

import sinais
import EternalDub_master as em
import EternalDub_musica as musica

TEM_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
SR = 44100
F = int(round(em.TRANSICAO_S * SR))                 # as amostras de uma transicao (8 ms)


def rodar(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(args), check=True, stdin=subprocess.DEVNULL)


def gravar_flac(caminho, x, bits):
    """Grava inteiros (n, canais) num FLAC de `bits` bits, sem passar por nenhum filtro."""
    cru = caminho + ".raw"
    if bits == 16:
        with open(cru, "wb") as f:
            f.write(np.ascontiguousarray(x, dtype="<i2").tobytes())
        fmt = "s16le"
    else:
        with open(cru, "wb") as f:
            f.write(em._para_s24(x))
        fmt = "s24le"
    rodar("-f", fmt, "-ar", str(SR), "-ac", str(x.shape[1]), "-i", cru, "-c:a", "flac", caminho)
    os.remove(cru)


def decodificar(caminho, bits=16):
    """Os inteiros do primeiro audio de `caminho`, sem filtro (16 ou 24 bits)."""
    canais = int(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                 "stream=channels", "-of", "csv=p=0", caminho], capture_output=True, text=True,
                                check=True).stdout.strip().split(",")[0])
    codec, fmt = ("pcm_s16le", "s16le") if bits == 16 else ("pcm_s24le", "s24le")
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", caminho, "-map", "0:a:0", "-c:a", codec, "-f", fmt,
                        "-"], stdout=subprocess.PIPE, check=True)
    if bits == 16:
        return np.frombuffer(p.stdout, dtype="<i2").reshape(-1, canais)
    return em._de_s24(p.stdout).reshape(-1, canais)


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestMaster(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_master_")
        cls.ferr = SimpleNamespace(ffmpeg="ffmpeg", ffprobe="ffprobe")
        # 30 s de "disco": a primeira amostra ja e som alto (um ataque seco), para o fade-in indevido aparecer
        x = (sinais.musica(30.0, SR, semente=7) * 30000).astype(np.int16)
        x[0] = (12345, -23456)
        cls.x16 = x
        cls.flac16 = os.path.join(cls.pasta, "master16.flac")
        gravar_flac(cls.flac16, x, 16)
        rs = np.random.RandomState(3)
        cls.x24 = (x.astype(np.int32) << 8) + rs.randint(-128, 128, x.shape)      # 24 bits de verdade
        cls.flac24 = os.path.join(cls.pasta, "master24.flac")
        gravar_flac(cls.flac24, cls.x24, 24)
        cls.saida = os.path.join(cls.pasta, "saida.mka")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def montar(self, src, pedacos, **kw):
        rel = em.montar_musica(src, 0, pedacos, kw.pop("atempo", 1.0), self.saida, self.ferr, **kw)
        return rel, decodificar(self.saida, rel["bits"])

    # ------------------------------------------------------------------ leitura conferida
    def test_leitura_exata_e_conferida(self):
        for arq, x, bits in ((self.flac16, self.x16, 16), (self.flac24, self.x24, 24)):
            with self.subTest(bits=bits):
                info = em.info_do_flac(arq)
                self.assertEqual((info["sr"], info["canais"], info["bits"], info["amostras"]),
                                 (SR, 2, bits, len(x)))
                m = em.ler_master(arq, 0, self.ferr)
                self.assertTrue(m.exata)
                self.assertTrue(m.md5)                          # o MD5 do audio bate com o gravado no FLAC
                self.assertEqual((m.sr, m.canais, m.bits, m.esperadas), (SR, 2, bits, len(x)))
                self.assertTrue(np.array_equal(m.pcm, x))       # todas as amostras, bit a bit
                self.assertEqual(m.aviso, "")

    def test_flac_cortado_para_tudo(self):
        """Um arquivo que perdeu o final (copia interrompida): a contagem de amostras nao bate."""
        ruim = os.path.join(self.pasta, "cortado.flac")
        with open(self.flac16, "rb") as f:
            dados = f.read()
        with open(ruim, "wb") as f:
            f.write(dados[:int(len(dados) * 0.6)])
        with self.assertRaises(em.MasterComDefeito) as erro:
            em.ler_master(ruim, 0, self.ferr)
        self.assertIn("amostras", str(erro.exception))
        with self.assertRaises(em.MasterComDefeito):            # e nada de arquivo final com um buraco
            em.montar_musica(ruim, 0, [[0.0, 1e7, 0.0]], 1.0, self.saida, self.ferr)

    def test_flac_corrompido_para_tudo(self):
        """Bytes trocados no meio do arquivo (HD com defeito): o som decodificado nao e o que foi gravado."""
        ruim = os.path.join(self.pasta, "corrompido.flac")
        with open(self.flac16, "rb") as f:
            dados = bytearray(f.read())
        meio = len(dados) // 2
        for k in range(meio, meio + 64):
            dados[k] ^= 0x5A
        with open(ruim, "wb") as f:
            f.write(dados)
        with self.assertRaises(em.MasterComDefeito):
            em.ler_master(ruim, 0, self.ferr)

    def test_fonte_com_perdas_e_lida_em_ponto_flutuante(self):
        mp3 = os.path.join(self.pasta, "musica.mp3")
        try:
            rodar("-i", self.flac16, "-c:a", "libmp3lame", "-b:a", "192k", mp3)
        except subprocess.CalledProcessError:
            self.skipTest("FFmpeg sem libmp3lame")
        m = em.ler_master(mp3, 0, self.ferr)
        self.assertFalse(m.exata)
        self.assertEqual(m.pcm.dtype, np.float32)
        self.assertLess(abs(len(m.pcm) - len(self.x16)), 3000)

    # ------------------------------------------------------------------ copia exata
    def test_um_atraso_copia_todas_as_amostras(self):
        """A musica comeca 2 s depois do video: 2 s de silencio digital e a master inteira, numero por numero."""
        rel, y = self.montar(self.flac16, [[2.0, 1e7, 0.0]])
        i0 = 2 * SR
        self.assertFalse(y[:i0].any())
        self.assertTrue(np.array_equal(y[i0:i0 + len(self.x16)], self.x16))
        self.assertEqual(tuple(y[i0]), (12345, -23456))         # a PRIMEIRA amostra: sem fade-in nenhum
        self.assertEqual(len(y), i0 + len(self.x16))
        self.assertTrue(rel["copia_exata"] and rel["exata"] and rel["md5_master"] and rel["conferido"])
        self.assertEqual((rel["identicas"], rel["transicao"], rel["alteradas_por_fade"]), (len(self.x16), 0, 0))
        self.assertEqual((rel["bits"], rel["bits_master"], rel["amostras_master"]), (16, 16, len(self.x16)))

    def test_24_bits(self):
        rel, y = self.montar(self.flac24, [[1.5, 1e7, 0.0]])
        i0 = int(1.5 * SR)
        self.assertEqual(rel["bits"], 24)
        self.assertTrue(np.array_equal(y[i0:i0 + len(self.x24)], self.x24))
        self.assertEqual(rel["identicas"], len(self.x24))

    def test_o_video_acaba_antes_da_musica(self):
        """So os ultimos 8 ms mudam (a descida para o silencio); tudo antes e identico."""
        rel, y = self.montar(self.flac16, [[2.0, 1e7, 0.0]], limite_s=20.0)
        fim = 20 * SR
        self.assertEqual(len(y), fim)
        i0 = 2 * SR
        self.assertTrue(np.array_equal(y[i0:fim - F], self.x16[:fim - F - i0]))
        self.assertLess(int(np.abs(y[-1]).max()), 300)          # termina em (quase) zero, sem estalo
        self.assertEqual(rel["transicao"], F)
        self.assertEqual(rel["identicas"], fim - i0 - F)

    def test_o_video_comeca_no_meio_da_musica(self):
        """Atraso negativo: a musica ja esta tocando no primeiro quadro. So os primeiros 8 ms mudam (a subida)."""
        rel, y = self.montar(self.flac16, [[0.0, 1e7, 5.0]])
        m0 = 5 * SR
        self.assertTrue(np.array_equal(y[F:], self.x16[m0 + F:]))
        self.assertEqual(len(y), len(self.x16) - m0)
        self.assertEqual(rel["transicao"], F)
        self.assertFalse(np.array_equal(y[:F], self.x16[m0:m0 + F]))

    def test_cortes_de_edicao(self):
        """
        O clipe pula 5 s da musica, depois repete 3 s, depois para 2 s: fora dos 8 ms de cada emenda, cada amostra
        e a amostra certa da master.
        """
        ped = [[1.0, 9.0, 0.0],            # 0 a 8 s da master
               [9.0, 15.0, 13.0],          # pula 5 s: 13 a 19 s
               [15.0, 20.0, 16.0],         # volta 3 s: 16 a 21 s
               [22.0, 1e7, 21.0]]          # 2 s de pausa (20 a 22 s do clipe) e segue de onde parou
        rel, y = self.montar(self.flac16, ped)
        x = self.x16
        for (fi, ff, di), prox in zip(ped, [9.0, 15.0, 20.0, None]):
            a = int(fi * SR) + F
            b = (int(prox * SR) if prox is not None else len(y)) - F
            m0 = int(di * SR) + (a - int(fi * SR))
            self.assertTrue(np.array_equal(y[a:b], x[m0:m0 + (b - a)]), (fi, ff, di))
        self.assertFalse(y[20 * SR + F:22 * SR - F].any())      # a pausa: silencio digital
        self.assertFalse(y[:SR].any())
        self.assertFalse(rel["alteradas_por_fade"])
        self.assertGreater(rel["identicas"], 27 * SR)
        self.assertLessEqual(rel["transicao"], 8 * F)           # no maximo 2 x 8 ms por emenda
        self.assertTrue(rel["copia_exata"])

    def test_fade_do_clipe_so_altera_o_trecho_do_fade(self):
        fades = (None, [18.0, 20.0, "lin"])                  # (fade de entrada, fade de saida) em tempo do clipe
        rel, y = self.montar(self.flac16, [[2.0, 1e7, 0.0]], limite_s=20.0, fades=fades)
        i0, f0 = 2 * SR, 18 * SR
        self.assertTrue(np.array_equal(y[i0:f0], self.x16[:f0 - i0]))       # ate o fade comecar: identica
        self.assertGreater(rel["alteradas_por_fade"], 1.9 * SR)
        meio = y[19 * SR:19 * SR + SR // 10].astype(np.float64)
        ref = self.x16[17 * SR:17 * SR + SR // 10].astype(np.float64)
        self.assertAlmostEqual(float(np.sqrt(np.mean(meio ** 2)) / np.sqrt(np.mean(ref ** 2))), 0.5, delta=0.06)

    # ------------------------------------------------------------------ velocidade de fita
    def test_reamostragem_no_ponto_exato(self):
        """
        Velocidade de fita + curva + um corte, numa master de 24 bits feita de senos conhecidos: cada amostra da
        saida e o valor da master no instante calculado, com erro abaixo de -120 dB.
        """
        freqs = np.array([110.0, 440.0, 1234.5, 5000.0, 9876.5, 15000.0, 19000.0])
        amps = np.array([0.2, 0.15, 0.1, 0.1, 0.08, 0.06, 0.04])

        def sinal(t):
            t = np.asarray(t, dtype=np.float64)
            return (amps[None, :] * np.sin(2 * np.pi * freqs[None, :] * t[:, None])).sum(axis=1)
        dur = 24.0
        x = sinal(np.arange(int(dur * SR)) / SR)
        arq = os.path.join(self.pasta, "senos24.flac")
        gravar_flac(arq, np.rint(np.stack([x, -x], axis=1) * 8388608).astype(np.int32), 24)
        curva = musica.CurvaFita({"t0": 0.0, "passo": 1.0,
                                  "d": list(0.02 * np.sin(2 * np.pi * np.arange(0, 40) / 37.0))})
        atempo = 0.9995
        ped = [[1.0, 10.0, 0.0], [10.0, 1e7, 12.0]]
        rel, y = self.montar(arq, ped, atempo=atempo, fita=curva)
        self.assertFalse(rel["copia_exata"])
        self.assertEqual(rel["bits"], 24)
        self.assertTrue(rel["conferido"])
        y = y[:, 0] / 8388608.0
        t = np.arange(len(y)) / SR
        tt = t + curva(t)
        for (fi, ff, di) in ped:
            a, b = int(fi * SR) + 2 * F, min(len(y), int(min(ff, 1e6) * SR)) - 2 * F
            tm = di + (tt[a:b] - fi) * atempo                    # o instante da master em cada amostra da saida
            ok = (tm > 0.01) & (tm < dur - 0.01)
            e = sinal(tm[ok])
            erro = y[a:b][ok] - e
            db = 20 * np.log10(np.sqrt(np.mean(erro ** 2)) / np.sqrt(np.mean(e ** 2)))
            self.assertLess(db, -120.0, (fi, db))
            self.assertLess(float(np.abs(erro).max()), 4.0 / 8388608.0)     # poucos passos dos 24 bits

    def test_previa_e_arquivo_no_mesmo_lugar(self):
        """
        A previa usa o filtro curto e o arquivo o longo: mesma posicao, e a diferenca e so a do filtro (abaixo de
        -80 dB ate 15 kHz; o curto comeca a cair perto dos 20 kHz, o longo so depois dos 21).
        """
        t = np.arange(24 * SR) / SR
        x = sum(a * np.sin(2 * np.pi * f * t + f) for a, f in ((0.3, 97.0), (0.2, 1003.0), (0.15, 5021.0),
                                                                  (0.1, 12007.0), (0.05, 15011.0)))
        pcm = np.rint(np.stack([x, 0.5 * x], axis=1) * 30000).astype(np.int16)
        ped = [[1.0, 9.0, 0.0], [9.0, 1e7, 13.0]]
        ta = em.TocadorMusica(pcm, SR, ped, 0.9992, alta=True)
        tb = em.TocadorMusica(pcm, SR, ped, 0.9992, alta=False)
        self.assertEqual(ta.total, tb.total)
        self.assertFalse(ta.exato)
        ya, yb = ta.gerar(5 * SR, 6 * SR), tb.gerar(5 * SR, 6 * SR)
        self.assertEqual((ya.dtype, yb.dtype), (np.float64, np.float32))
        self.assertLess(20 * np.log10(np.sqrt(np.mean((ya - yb) ** 2)) / np.sqrt(np.mean(ya ** 2))), -80.0)
        # e gerar aos pedacos da o mesmo que gerar de uma vez (o arquivo e escrito em blocos)
        inteiro = ta.gerar(8 * SR, 10 * SR)
        partes = np.concatenate([ta.gerar(a, min(a + 7919, 10 * SR)) for a in range(8 * SR, 10 * SR, 7919)])
        self.assertTrue(np.array_equal(inteiro, partes))

    def test_cabe_na_memoria(self):
        self.assertTrue(em.cabe_na_memoria(self.flac16, 0, self.ferr, 30.0))
        self.assertFalse(em.cabe_na_memoria(self.flac16, 0, self.ferr, em.DUR_MAX_S + 60.0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
