# SPDX-License-Identifier: MIT
"""
1.6.9: a legenda dos trechos sem dublagem.

Onde a dublagem nao tem o trecho do filme (censura, corte diferente), o audio original entra (1.6.8) e agora tambem
uma legenda so com as falas desses trechos, tirada de uma legenda que o filme ja tem (texto ou PGS do Blu-ray),
cada fala no tempo exato do filme, para a pessoa traduzir a mao. Aqui:
  - SRT e PGS: ler, montar a imagem (conferida com o que o FFmpeg desenha) e recortar so as falas escolhidas;
  - a regra de quais falas entram e o que fica preso a cada fala (marca e traducao);
  - o nucleo: as fontes, os arquivos escritos, o arquivo final (forcada + padrao, falas nos tempos certos),
    a legenda refeita quando a sincronia muda, o projeto;
  - a correcao das legendas externas .sup/.mks (iam para o zero do filme ao juntar);
  - o editor (janela) e a janela principal.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import EternalDub_core as core           # noqa: E402
import EternalDub_legendas as L          # noqa: E402
import mkv_falso as M                    # noqa: E402
import pgs_falso as P                    # noqa: E402
import sinais                            # noqa: E402

SR = sinais.SR
TEM_FFMPEG = bool(shutil.which("ffmpeg"))

# as falas do filme de teste (s). A dublagem nao tem o trecho de 20 s a 30 s do filme.
FALAS = [(5.0, 7.0), (21.0, 24.0), (25.0, 27.0), (28.0, 31.5), (31.8, 33.0), (45.0, 47.0)]
TEXTOS = ["Before the cut.", "By the power\nof Grayskull!", "I have the power!", "Skeletor is here.",
          "Run!", "After the cut."]
BURACO = (20.0, 30.0)


def srt(linhas):
    return L.escrever_srt(linhas)


def pacotes(arq, fluxo):
    """[(pts_time, duration_time)] dos pacotes do fluxo `fluxo` (indice global) do arquivo."""
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", str(fluxo), "-show_entries",
                        "packet=pts_time,duration_time", "-of", "json", arq], stdout=subprocess.PIPE, check=True,
                       stdin=subprocess.DEVNULL)
    return [(float(x["pts_time"]), float(x.get("duration_time") or 0)) for x in json.loads(p.stdout)["packets"]]


def sondar(arq):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=index,codec_type,codec_name:stream_tags=language,title:"
                        "stream_disposition=default,forced", "-of", "json", arq],
                       stdout=subprocess.PIPE, check=True, stdin=subprocess.DEVNULL)
    return json.loads(p.stdout.decode("utf-8"))["streams"]


def filme_de_teste(pasta, dur=60.0):
    """
    MKV: video preto 1920x1080, audio (eng), legenda PGS (eng; uma fala em duas linhas e uma em estado NORMAL) e
    legenda de texto (eng) com as mesmas falas. Um conjunto PGS vazio em 0 s deixa o arquivo comecar no zero.
    """
    sup = os.path.join(pasta, "filme.sup")
    with open(sup, "wb") as f:
        f.write(P.seg(P.PCS, 0, P.pcs(0, 0x80, [])) + P.seg(P.END, 0, b"") +
                P.sup(FALAS, duas_linhas_na=1, normal_na=2))
    texto = os.path.join(pasta, "filme.srt")
    with open(texto, "w", encoding="utf-8") as f:
        f.write(srt([(a, b, t) for (a, b), t in zip(FALAS, TEXTOS)]))
    som = os.path.join(pasta, "filme.wav")
    sinais.gravar_wav(som, sinais.tons(dur, semente=3))
    saida = os.path.join(pasta, "filme.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=1920x1080:r=24:d=%g" % dur,
                    "-i", som, "-i", sup, "-i", texto, "-map", "0:v", "-map", "1:a", "-map", "2:s", "-map", "3:s",
                    "-c:v", "mpeg4", "-q:v", "20", "-c:a", "flac", "-c:s:0", "copy", "-c:s:1", "srt",
                    "-metadata:s:a:0", "language=eng", "-metadata:s:s:0", "language=eng",
                    "-metadata:s:s:1", "language=eng", saida], check=True, stdin=subprocess.DEVNULL)
    return saida


# ======================================================================== sem FFmpeg
class TestSrt(unittest.TestCase):
    def test_ida_e_volta(self):
        linhas = [(1.0, 2.5, "Olá"), (3.25, 4.0, "Duas\nlinhas"), (3661.001, 3662.0, "1 h")]
        texto = L.escrever_srt(linhas)
        self.assertIn("\r\n", texto)
        self.assertIn("01:01:01,001 --> 01:01:02,000", texto)
        self.assertEqual([(f.ini, f.fim, f.texto) for f in L.ler_srt(texto)], linhas)

    def test_srt_de_fora(self):
        texto = ("﻿1\n00:00:01.5 --> 00:00:02,250\n<i>Itálico</i>\n\n\n2\n00:00:03,000 --> 00:00:04,000 X1:0\n"
                 "Fim\n")
        f = L.ler_srt(texto)
        self.assertEqual([(x.ini, x.fim) for x in f], [(1.5, 2.25), (3.0, 4.0)])
        self.assertEqual(f[1].texto, "Fim")


class TestRegra(unittest.TestCase):
    def falas(self):
        return [L.Fala(a, b, t) for (a, b), t in zip(FALAS, TEXTOS)]

    def test_quais_entram(self):
        its = L.itens_do_editor(self.falas(), [BURACO])
        self.assertEqual([(i["fala"].ini, i["auto"]) for i in its],
                         [(21.0, True), (25.0, True), (28.0, True), (31.8, False)])     # 31,8: perto, mas fora
        self.assertAlmostEqual(its[2]["dentro"], 2.0)
        self.assertEqual([i["incluir"] for i in its], [True, True, True, False])

    def test_metade_ou_um_segundo(self):
        f = L.Fala(18.0, 22.0)                              # 2 s dos 4 s: metade
        self.assertTrue(L.entra_sozinha(f, [BURACO]))
        f = L.Fala(16.0, 21.0)                              # 1 s dos 5 s: 1 s
        self.assertTrue(L.entra_sozinha(f, [BURACO]))
        f = L.Fala(16.0, 20.9)                              # 0,9 s dos 4,9 s
        self.assertFalse(L.entra_sozinha(f, [BURACO]))

    def test_o_que_a_pessoa_fez_fica_preso_a_fala(self):
        f = self.falas()
        estado = {f[1].chave(): {"traducao": "Pelos poderes\nde Grayskull!"}, f[3].chave(): {"incluir": False},
                  f[4].chave(): {"incluir": True, "traducao": "Corra!"}, "99-100": {"traducao": "de outra fala"}}
        its = L.itens_do_editor(f, [BURACO], estado)
        self.assertEqual([i["incluir"] for i in its], [True, True, False, True])
        texto, n, faltam = L.srt_da_traducao(its)
        self.assertEqual((n, faltam), (3, 0))
        lidas = L.ler_srt(texto)
        # sem traducao, a fala de texto entra como esta no original
        self.assertEqual([(x.ini, x.fim, x.texto) for x in lidas],
                         [(21.0, 24.0, "Pelos poderes\nde Grayskull!"), (25.0, 27.0, "I have the power!"),
                          (31.8, 33.0, "Corra!")])

    def test_fala_em_imagem_sem_traducao_fica_de_fora(self):
        img = np.zeros((2, 2, 4), np.uint8)
        f = [L.Fala(a, b, imagem=img) for a, b in FALAS]
        its = L.itens_do_editor(f, [BURACO], {f[2].chave(): {"traducao": "Eu tenho a força!"}})
        texto, n, faltam = L.srt_da_traducao(its)
        self.assertEqual((n, faltam), (1, 2))
        self.assertEqual([(x.ini, x.texto) for x in L.ler_srt(texto)], [(25.0, "Eu tenho a força!")])


class TestPgs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dados = P.sup(FALAS, duas_linhas_na=1, normal_na=2)
        cls.conj = L.conjuntos_pgs(L.ler_sup(cls.dados))
        cls.falas = L.falas_pgs(cls.conj)

    def test_falas_e_tempos(self):
        self.assertEqual([(f.ini, f.fim) for f in self.falas], FALAS)
        self.assertEqual(self.falas[0].imagem.shape, (36, 240, 4))
        self.assertEqual(self.falas[1].imagem.shape, (86, 240, 4))          # duas linhas (dois objetos)
        branco = self.falas[0].imagem[P.imagem_da_fala(0) == 1]
        self.assertTrue((branco[:, 3] == 255).all() and (branco[:, :3] >= 234).all())
        self.assertTrue((self.falas[0].imagem[P.imagem_da_fala(0) == 0][:, 3] == 0).all())

    def test_recorte_so_com_as_escolhidas(self):
        escolhidas = [self.falas[1], self.falas[2], self.falas[3]]
        rec = L.recortar_pgs(self.conj, escolhidas)
        c2 = L.conjuntos_pgs(L.ler_sup(rec))
        f2 = L.falas_pgs(c2)
        self.assertEqual([(f.ini, f.fim) for f in f2], [(21.0, 24.0), (25.0, 27.0), (28.0, 31.5)])
        for a, b in zip(escolhidas, f2):
            self.assertTrue(np.array_equal(a.imagem, b.imagem))
        self.assertEqual(c2[0].pts, 0)                                      # o conjunto vazio no zero
        self.assertFalse(c2[0].pcs.objetos)
        # a fala em comeco de epoca vai byte a byte como no disco; a em estado NORMAL vira comeco de epoca
        self.assertIn(b"".join(s.bruto() for s in self.conj[self.falas[1].conj[0]].segs), rec)
        self.assertTrue(all(c.pcs.estado & L.EPOCA for c in c2 if c.pcs.objetos))

    def test_recorte_vazio(self):
        c2 = L.conjuntos_pgs(L.ler_sup(L.recortar_pgs(self.conj, [])))
        self.assertEqual(L.falas_pgs(c2), [])


# ======================================================================== com FFmpeg
@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestNucleo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_legendas_")
        cls.ferr = core.achar_ferramentas()
        cls.ferr.aplicar()
        L.CACHE = core.Path(p) / "cache"
        cls.filme = filme_de_teste(p)
        cls.film = core.sondar_arquivo(cls.filme)
        cls.dub_arq = sinais.dublagem_flac(p, "dub", sinais.tons(50.0, base=500.0, semente=5))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def dub(self, **kw):
        d = core.Dublagem(arquivo=self.dub_arq, faixa=0, nome="Dublagem", idioma="por",
                          trechos=[[0.0, 20.0, 0.0], [30.0, 60.0, 20.0]], **kw)
        return d

    def fontes(self, legendas=()):
        return core.fontes_de_legenda(self.film, legendas)

    def test_imagem_igual_a_que_o_ffmpeg_desenha(self):
        tipo, dados = L.extrair(self.ferr.ffmpeg, self.filme, 2, L.CODEC_PGS)
        self.assertEqual(tipo, "pgs")
        falas, _ = L.falas_do_arquivo(tipo, dados)
        self.assertEqual([(f.ini, f.fim) for f in falas], FALAS)
        for k, y0 in ((0, 960), (1, 910)):
            t = (falas[k].ini + falas[k].fim) / 2
            r = subprocess.run([self.ferr.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                                "color=c=black:s=1920x1080:r=24:d=60", "-i", self.filme, "-filter_complex",
                                "[0:v][1:s:0]overlay,format=rgb24", "-ss", "%.3f" % t, "-frames:v", "1", "-f",
                                "rawvideo", "-"], stdout=subprocess.PIPE, check=True, stdin=subprocess.DEVNULL)
            quadro = np.frombuffer(r.stdout, np.uint8).reshape(1080, 1920, 3)
            img = falas[k].imagem
            rgb = (img[..., :3].astype(float) * img[..., 3:4] / 255).astype(int)
            x0 = (1920 - 240) // 2
            self.assertLessEqual(np.abs(quadro[y0:y0 + img.shape[0], x0:x0 + img.shape[1]].astype(int) - rgb).max(),
                                 2)

    def test_fontes_e_automatica(self):
        fs = self.fontes()
        self.assertEqual([(f["codec"], f["suportada"]) for f in fs], [(L.CODEC_PGS, True), ("subrip", True)])
        self.assertIs(core.fonte_automatica(self.film, fs, self.dub()), fs[0])
        externa = core.LegendaExterna(arquivo=os.path.join(self.pasta, "filme.srt"), idioma="eng", atraso_ms=500)
        feita = core.LegendaExterna(arquivo=os.path.join(self.pasta, "filme.srt"), trechos={"dub": ["x", 0]})
        fs = self.fontes([externa, feita])
        self.assertEqual(len(fs), 3)                     # (a feita pelo EternalDub nao serve de origem)
        self.assertEqual(fs[2]["atraso_ms"], 500)

    def test_itens_com_a_legenda_de_texto(self):
        d = self.dub()
        d.legenda_trechos = {"fonte": self.fontes()[1]}
        tipo, itens, conj, b = core.itens_da_legenda_trechos(self.film, d, self.ferr)
        self.assertEqual(tipo, "texto")
        self.assertIsNone(conj)
        self.assertEqual(len(b), 1)
        self.assertLess(abs(b[0][0] - BURACO[0]), 0.01)
        self.assertLess(abs(b[0][1] - BURACO[1]), 0.01)
        self.assertEqual([(i["fala"].texto, i["incluir"]) for i in itens],
                         [(TEXTOS[1], True), (TEXTOS[2], True), (TEXTOS[3], True), (TEXTOS[4], False)])

    def test_atraso_da_externa(self):
        externa = core.LegendaExterna(arquivo=os.path.join(self.pasta, "filme.srt"), idioma="eng", atraso_ms=-1000)
        d = self.dub()
        d.legenda_trechos = {"fonte": self.fontes([externa])[2]}
        _, itens, _, _ = core.itens_da_legenda_trechos(self.film, d, self.ferr)
        self.assertEqual([i["fala"].ini for i in itens], [21.0 - 1, 25.0 - 1, 28.0 - 1, 31.8 - 1])

    def escrever(self, d, original=True):
        fonte = self.fontes()[0]
        falas_pgs = L.falas_pgs(L.conjuntos_pgs(L.ler_sup(P.sup(FALAS, duas_linhas_na=1, normal_na=2))))
        d.legenda_trechos = {"fonte": fonte, "idioma": "por", "traducao": True, "original": original,
                             "itens": {falas_pgs[1].chave(): {"traducao": "Pelos poderes\nde Grayskull!"},
                                       falas_pgs[3].chave(): {"traducao": "O Esqueleto está aqui."},
                                       falas_pgs[5].chave(): {"traducao": "Depois do corte."}}}
        return core.escrever_legenda_trechos(self.film, d, self.ferr, [d])

    def test_escrever_os_arquivos(self):
        d = self.dub()
        feitos = self.escrever(d)
        self.assertEqual([r["papel"] for r in feitos], ["traducao", "original"])
        trad, orig = feitos
        self.assertEqual(os.path.basename(trad["arquivo"]), "filme - trechos sem dublagem.por.srt")
        self.assertEqual(os.path.basename(orig["arquivo"]), "filme - trechos sem dublagem.original.sup")
        self.assertEqual((trad["falas"], trad["faltam"]), (2, 1))           # a fala de 25 s ainda sem traducao
        self.assertEqual(trad["nome"], "Português (Brasil) - trechos sem dublagem")
        with open(trad["arquivo"], encoding="utf-8") as f:
            lidas = L.ler_srt(f.read())
        self.assertEqual([(x.ini, x.fim, x.texto) for x in lidas],
                         [(21.0, 24.0, "Pelos poderes\nde Grayskull!"), (28.0, 31.5, "O Esqueleto está aqui.")])
        with open(orig["arquivo"], "rb") as f:
            f2 = L.falas_pgs(L.conjuntos_pgs(L.ler_sup(f.read())))
        self.assertEqual([(x.ini, x.fim) for x in f2], [(21.0, 24.0), (25.0, 27.0), (28.0, 31.5)])
        self.assertEqual((orig["codec"], orig["idioma"]), (L.CODEC_PGS, "eng"))

    def test_arquivo_final(self):
        d = self.dub()
        feitos = self.escrever(d)
        legs = []
        for r in feitos:
            legs.append(core.LegendaExterna(arquivo=r["arquivo"], nome=r["nome"], idioma=r["idioma"],
                                            forcada=r["papel"] == "traducao", codec=r["codec"],
                                            trechos={"dub": [d.arquivo, d.faixa], "papel": r["papel"]}))
        # depois da traducao a sincronia mudou: o arquivo e escrito de novo ao gerar (o que esta no disco e velho)
        with open(feitos[0]["arquivo"], "w", encoding="utf-8") as f:
            f.write(srt([(1.0, 2.0, "velho")]))
        org = core.organizar_padrao(self.film, [d], legs)
        self.assertEqual(org.padrao_legenda, ("leg", legs[0]))
        saida = os.path.join(self.pasta, "final.mkv")
        msgs = []
        core.montar(self.film, [d], saida, False, self.ferr, msgs.append, lambda v: None, org=org, legendas=legs)
        st = sondar(saida)
        sub = [s for s in st if s["codec_type"] == "subtitle"]
        trad = next(s for s in sub if s["tags"].get("title") == "Português (Brasil) - trechos sem dublagem")
        self.assertEqual((trad["disposition"]["default"], trad["disposition"]["forced"]), (1, 1))
        self.assertEqual(trad["tags"].get("language"), "por")
        self.assertEqual(sum(s["disposition"]["default"] for s in sub), 1)
        texto = subprocess.run([self.ferr.ffmpeg, "-v", "error", "-i", saida, "-map", "0:%d" % trad["index"], "-f",
                                "srt", "-"], stdout=subprocess.PIPE, check=True,
                               stdin=subprocess.DEVNULL).stdout.decode("utf-8")
        self.assertEqual([(x.ini, x.fim, x.texto) for x in L.ler_srt(texto)],
                         [(21.0, 24.0, "Pelos poderes\nde Grayskull!"), (28.0, 31.5, "O Esqueleto está aqui.")])
        orig = next(s for s in sub if s["codec_name"] == L.CODEC_PGS and "trechos" in s["tags"].get("title", ""))
        tipo, dados = L.extrair(self.ferr.ffmpeg, saida, orig["index"], L.CODEC_PGS)
        f2, _ = L.falas_do_arquivo(tipo, dados)
        self.assertEqual([(x.ini, x.fim) for x in f2], [(21.0, 24.0), (25.0, 27.0), (28.0, 31.5)])
        self.assertTrue(any("trechos sem dublagem (tradução): 2 fala(s)" in m for m in msgs), msgs)

    def test_sincronia_mudou(self):
        d = self.dub()
        feitos = self.escrever(d, original=False)
        x = core.LegendaExterna(arquivo=feitos[0]["arquivo"], trechos={"dub": [d.arquivo, d.faixa],
                                                                        "papel": "traducao"})
        d.trechos = [[0.0, 40.0, 0.0], [50.0, 60.0, 40.0]]          # agora o buraco e de 40 s a 50 s
        core.legendas_dos_trechos_em_dia(self.film, [d], [x], self.ferr)
        with open(x.arquivo, encoding="utf-8") as f:
            lidas = L.ler_srt(f.read())
        self.assertEqual([(y.ini, y.texto) for y in lidas], [(45.0, "Depois do corte.")])   # a traducao foi junto

    def test_legenda_sem_a_dublagem(self):
        x = core.LegendaExterna(arquivo=os.path.join(self.pasta, "nao existe.srt"),
                                trechos={"dub": ["outra.flac", 0], "papel": "traducao"})
        with self.assertRaises(RuntimeError):
            core.legendas_dos_trechos_em_dia(self.film, [self.dub()], [x], self.ferr)

    def test_sup_externa_no_tempo_certo(self):
        # um .sup de fora (sem o conjunto vazio no zero): antes da 1.6.9, a 1a fala ia para o zero do filme
        legs = []
        for k, atraso in enumerate((0, 500)):
            sup = os.path.join(self.pasta, "externa%d.sup" % k)
            with open(sup, "wb") as f:
                f.write(P.sup([(21.0, 24.0), (28.0, 31.5)]))
            legs.append(core.LegendaExterna(arquivo=sup, idioma="eng", codec=L.CODEC_PGS, atraso_ms=atraso))
        saida = os.path.join(self.pasta, "sup_externa.mkv")
        core.montar(self.film, [], saida, False, self.ferr, lambda m: None, lambda v: None, legendas=legs)
        sub = [s for s in sondar(saida) if s["codec_type"] == "subtitle"]
        for s, a in zip(sub[-2:], (0.0, 0.5)):
            tipo, dados = L.extrair(self.ferr.ffmpeg, saida, s["index"], L.CODEC_PGS)
            f2, _ = L.falas_do_arquivo(tipo, dados)
            self.assertEqual([(x.ini, x.fim) for x in f2], [(21.0 + a, 24.0 + a), (28.0 + a, 31.5 + a)])

    def test_padrao_nao_tira_a_forcada_do_filme(self):
        film = core.sondar_arquivo(self.filme)
        film.legendas[1].idioma, film.legendas[1].titulo = "por", "Forçada"
        film.legendas[1].disposicao["forced"] = 1
        x = core.LegendaExterna(arquivo="t.srt", idioma="por", forcada=True,
                                nome="Português (Brasil) - trechos sem dublagem",
                                trechos={"dub": [self.dub_arq, 0], "papel": "traducao"})
        org = core.organizar_padrao(film, [self.dub()], [x])
        legs = [k for k in org.ordem if k[0] == "leg" or (k[0] == "filme" and k[1] in org.manter and
                                                           core.tipo_da_chave(film, k) == "subtitle")]
        self.assertEqual(legs, [("filme", film.legendas[1].idx), ("leg", x)])
        self.assertEqual(org.padrao_legenda, ("leg", x))

    def test_projeto(self):
        d = self.dub()
        d.legenda_trechos = {"fonte": self.fontes()[0], "idioma": "por", "traducao": True, "original": False,
                             "itens": {"21000-24000": {"traducao": "Pelos poderes"}}}
        x = core.LegendaExterna(arquivo="t.srt", idioma="por", forcada=True,
                                trechos={"dub": [d.arquivo, d.faixa], "papel": "traducao"})
        org = core.organizar_padrao(self.film, [d], [x])
        caminho = os.path.join(self.pasta, "projeto.eternaldub")
        core.salvar_projeto(caminho, self.filme, 0, [d], legendas=[x], org=org)
        p = core.abrir_projeto(caminho)
        d2, x2 = p["dublagens"][0], p["legendas"][0]
        self.assertEqual(d2.legenda_trechos, d.legenda_trechos)
        self.assertEqual(x2.trechos, x.trechos)
        self.assertEqual(p["padrao_legenda"], ("leg", x2))
        with open(caminho, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["versao"], core.PROJETO_VERSAO)     # (11: as legendas dos trechos)
        self.assertGreaterEqual(core.PROJETO_VERSAO, 11)


# ======================================================================== 1.6.10: mais rapido
def _falas_texto():
    return [(int(a * 1000), ("Fala %d\nlinha <i>dois</i>" % k).encode("utf-8"), int((b - a) * 1000))
            for k, (a, b) in enumerate(FALAS)]


def _blocos_pgs():
    return [(ms, d, None) for ms, d in M.pgs_em_blocos(P.sup(FALAS, duas_linhas_na=1, normal_na=2))]


class TestImagemSoQuandoPedir(unittest.TestCase):
    def test_nada_e_decodificado_antes(self):
        chamadas = []
        original = L.decodificar_rle

        def contar(dados, w, h):
            chamadas.append((w, h))
            return original(dados, w, h)
        L.decodificar_rle = contar
        try:
            falas = L.falas_pgs(L.conjuntos_pgs(L.ler_sup(P.sup(FALAS, duas_linhas_na=1, normal_na=2))))
            self.assertEqual(len(falas), 6)
            self.assertEqual(chamadas, [])                       # a lista inteira sem montar uma imagem
            self.assertTrue(all(f.em_imagem for f in falas))
            img = falas[1].imagem                                 # a fala de duas linhas: dois objetos
            self.assertEqual(img.shape, (86, 240, 4))
            self.assertEqual(len(chamadas), 2)
            self.assertIs(falas[1].imagem, img)                   # montada uma vez so
            copia = falas[1].copia(0.5)
            self.assertIs(copia.imagem, img)
            self.assertEqual((copia.ini, copia.fim), (21.5, 24.5))
            self.assertEqual(len(chamadas), 2)
        finally:
            L.decodificar_rle = original

    def test_srt_da_traducao_nao_monta_imagem(self):
        falas = L.falas_pgs(L.conjuntos_pgs(L.ler_sup(P.sup(FALAS))))
        its = L.itens_do_editor(falas, [BURACO])
        L.srt_da_traducao(its)
        self.assertTrue(all(f._imagem is None for f in falas))


@unittest.skipUnless(TEM_FFMPEG, "precisa do FFmpeg")
class TestIndiceMkv(unittest.TestCase):
    """A legenda lida direto pelo indice do MKV tem de dar EXATAMENTE o que o FFmpeg daria lendo o arquivo todo."""

    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp(prefix="eternaldub_indice_")
        cls.ferr = core.achar_ferramentas()
        cls.ferr.aplicar()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)
        L.USAR_INDICE = True

    def setUp(self):
        L._MEMORIA.clear()

    def mkv(self, nome, legendas, **kw):
        cam = os.path.join(self.pasta, nome + ".mkv")
        M.gravar(cam, legendas, **kw)
        return cam

    def as_duas(self, cam, idx, codec):
        """(o que sai pelo indice, como, o que sai pelo FFmpeg)."""
        L.CACHE = core.Path(tempfile.mkdtemp(dir=self.pasta))
        como = []
        _t, rapido = L.extrair(self.ferr.ffmpeg, cam, idx, codec, como=como)
        L.CACHE = core.Path(tempfile.mkdtemp(dir=self.pasta))
        L.USAR_INDICE = False
        try:
            como_ff = []
            _t, lento = L.extrair(self.ferr.ffmpeg, cam, idx, codec, como=como_ff)
        finally:
            L.USAR_INDICE = True
        self.assertEqual(como_ff, ["ffmpeg"])
        return rapido, como, lento

    def test_pgs_igual_ao_ffmpeg(self):
        for nome, comp, ini in (("simples", None, 0), ("zlib", "zlib", 0), ("comeca_depois", "zlib", 1500),
                                ("cabecalho", ("cabecalho", b"\x16"), 0)):
            cam = self.mkv(nome, [{"codec": "S_HDMV/PGS", "blocos": _blocos_pgs(), "compressao": comp}],
                           inicio_ms=ini)
            rapido, como, lento = self.as_duas(cam, 1, L.CODEC_PGS)
            self.assertEqual(como, ["indice"], (nome, L.MOTIVO_SEM_INDICE.get(os.path.abspath(cam))))
            self.assertEqual(rapido, lento, nome)                 # byte a byte
            f, _ = L.falas_do_arquivo("pgs", rapido)
            self.assertEqual([(x.ini, x.fim) for x in f], FALAS)

    def test_texto_igual_ao_ffmpeg(self):
        cam = self.mkv("texto", [{"codec": "S_TEXT/UTF8", "blocos": _falas_texto()}], inicio_ms=500)
        rapido, como, lento = self.as_duas(cam, 1, "subrip")
        self.assertEqual(como, ["indice"])
        a = [(x.ini, x.fim, x.texto) for x in L.ler_srt(rapido.decode("utf-8"))]
        self.assertEqual(a, [(x.ini, x.fim, x.texto) for x in L.ler_srt(lento.decode("utf-8"))])
        self.assertEqual(a[1], (21.0, 24.0, "Fala 1\nlinha <i>dois</i>"))

    def test_a_faixa_certa_entre_varias(self):
        outra = [(ms, d, None) for ms, d in M.pgs_em_blocos(P.sup([(2.0, 3.0), (40.0, 41.0)]))]
        cam = self.mkv("varias", [{"codec": "S_HDMV/PGS", "blocos": outra, "idioma": "por"},
                                  {"codec": "S_TEXT/UTF8", "blocos": _falas_texto()},
                                  {"codec": "S_HDMV/PGS", "blocos": _blocos_pgs(), "compressao": "zlib"}])
        rapido, como, lento = self.as_duas(cam, 3, L.CODEC_PGS)
        self.assertEqual(como, ["indice"])
        self.assertEqual(rapido, lento)
        self.assertEqual(len(L.falas_do_arquivo("pgs", rapido)[0]), 6)

    def test_sem_certeza_le_pelo_ffmpeg(self):
        casos = {"sem_tags": dict(tags=False), "falta_um": dict(falta_no_indice=(0, 4))}
        for nome, kw in casos.items():
            cam = self.mkv(nome, [{"codec": "S_HDMV/PGS", "blocos": _blocos_pgs()}], **kw)
            rapido, como, lento = self.as_duas(cam, 1, L.CODEC_PGS)
            self.assertEqual(como, ["ffmpeg"], nome)
            self.assertEqual(rapido, lento)
            self.assertIn(os.path.abspath(cam), L.MOTIVO_SEM_INDICE)
        # o fluxo que o FFmpeg chama de 1 nao e a faixa que o indice acharia: nao arrisca
        cam = self.mkv("outra_faixa", [{"codec": "S_HDMV/PGS", "blocos": _blocos_pgs()}])
        original = L.tags_pelo_ffprobe
        L.tags_pelo_ffprobe = lambda *a: (L.CODEC_PGS, {"NUMBER_OF_FRAMES": "3"}, 0.0)
        try:
            rapido, como, lento = self.as_duas(cam, 1, L.CODEC_PGS)
        finally:
            L.tags_pelo_ffprobe = original
        self.assertEqual(como, ["ffmpeg"])
        # o fluxo pedido e o audio: nem tenta ler como legenda
        with self.assertRaises(L._NaoDa):
            L.blocos_pelo_indice(cam, 0, L.CODEC_PGS)

    @unittest.skipUnless(shutil.which("mkvmerge"), "precisa do mkvmerge")
    def test_mkv_do_mkvmerge(self):
        sup = os.path.join(self.pasta, "mkvmerge.sup")
        with open(sup, "wb") as f:
            f.write(P.sup(FALAS, duas_linhas_na=1, normal_na=2))
        srt_ = os.path.join(self.pasta, "mkvmerge.srt")
        with open(srt_, "w", encoding="utf-8") as f:
            f.write(srt([(a, b, t) for (a, b), t in zip(FALAS, TEXTOS)]))
        som = os.path.join(self.pasta, "mkvmerge.wav")
        sinais.gravar_wav(som, sinais.tons(60.0, semente=3))
        cam = os.path.join(self.pasta, "mkvmerge.mkv")
        subprocess.run(["mkvmerge", "-q", "-o", cam, som, sup, srt_], check=True, stdin=subprocess.DEVNULL)
        for idx, codec in ((1, L.CODEC_PGS), (2, "subrip")):
            rapido, como, lento = self.as_duas(cam, idx, codec)
            self.assertEqual(como, ["indice"], L.MOTIVO_SEM_INDICE.get(os.path.abspath(cam)))
            if codec == L.CODEC_PGS:
                self.assertEqual(rapido, lento)
            else:
                self.assertEqual([(x.ini, x.fim, x.texto) for x in L.ler_srt(rapido.decode("utf-8"))],
                                 [(x.ini, x.fim, x.texto) for x in L.ler_srt(lento.decode("utf-8"))])

    def test_memoria(self):
        cam = self.mkv("memoria", [{"codec": "S_HDMV/PGS", "blocos": _blocos_pgs()}])
        L.CACHE = core.Path(tempfile.mkdtemp(dir=self.pasta))
        avisos = []
        r1 = L.ler_faixa(self.ferr.ffmpeg, cam, 1, L.CODEC_PGS, ao_comecar=avisos.append)
        self.assertEqual((r1[3], avisos), ("indice", ["indice"]))
        for f in r1[1]:
            f.ini += 100.0                                         # mexer na copia nao muda o que esta guardado
        r2 = L.ler_faixa(self.ferr.ffmpeg, cam, 1, L.CODEC_PGS)
        self.assertEqual(r2[3], "memoria")
        self.assertEqual([(f.ini, f.fim) for f in r2[1]], FALAS)
        self.assertIs(r2[2], r1[2])
        L._MEMORIA.clear()
        self.assertEqual(L.ler_faixa(self.ferr.ffmpeg, cam, 1, L.CODEC_PGS)[3], "cache")

    def test_original_de_sup_externa_com_atraso(self):
        # 1.6.9 deslocava o fim de cada fala duas vezes (o atraso ja estava nas falas e entrava de novo ao juntar)
        film = core.sondar_arquivo(filme_de_teste(self.pasta))
        sup = os.path.join(self.pasta, "externa_atraso.sup")
        with open(sup, "wb") as f:
            f.write(P.seg(P.PCS, 0, P.pcs(0, 0x80, [])) + P.seg(P.END, 0, b"") + P.sup(FALAS, normal_na=2))
        x = core.LegendaExterna(arquivo=sup, idioma="eng", codec=L.CODEC_PGS, atraso_ms=500)
        d = core.Dublagem(arquivo=sinais.dublagem_flac(self.pasta, "dub_atraso", sinais.tons(50.0, semente=5)),
                          faixa=0, nome="Dublagem", idioma="por", trechos=[[0.0, 20.0, 0.0], [30.0, 60.0, 20.0]])
        fonte = core.fontes_de_legenda(film, [x])[-1]
        self.assertEqual(fonte["arquivo"], sup)
        d.legenda_trechos = {"fonte": fonte, "traducao": False, "original": True}
        r = core.escrever_legenda_trechos(film, d, self.ferr, [d])[0]
        self.assertEqual(r["atraso_ms"], 500)
        with open(r["arquivo"], "rb") as f:
            gravadas = L.falas_pgs(L.conjuntos_pgs(L.ler_sup(f.read())))
        # as falas que caem no buraco (20-30 s) DEPOIS do atraso, com os tempos do disco (o atraso entra ao juntar)
        self.assertEqual([(g.ini, g.fim) for g in gravadas], [(21.0, 24.0), (25.0, 27.0), (28.0, 31.5)])


# ======================================================================== a janela
try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import EternalDub_gui as gui
    import EternalDub_i18n as i18n
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False


@unittest.skipUnless(TEM_QT and TEM_FFMPEG, "precisa do PySide6 e do FFmpeg")
class TestJanela(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.pasta = p = tempfile.mkdtemp(prefix="eternaldub_legendas_gui_")
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, os.path.join(p, "config"))
        cls.ferr = core.achar_ferramentas()
        cls.ferr.aplicar()
        L.CACHE = core.Path(p) / "cache"
        cls.filme = filme_de_teste(p)
        cls.film = core.sondar_arquivo(cls.filme)
        cls.dub_arq = sinais.dublagem_flac(p, "dub", sinais.tons(50.0, base=500.0, semente=5))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.pasta, ignore_errors=True)

    def dub(self):
        return core.Dublagem(arquivo=self.dub_arq, faixa=0, nome="Dublagem", idioma="por",
                             trechos=[[0.0, 20.0, 0.0], [30.0, 60.0, 20.0]])

    def editor(self, d, fontes=None):
        fontes = fontes if fontes is not None else core.fontes_de_legenda(self.film)
        return gui.LegendaDosTrechos(self.film, d, fontes, self.ferr, None, None, sincrono=True)

    def test_editor(self):
        d = self.dub()
        dlg = self.editor(d)
        self.assertEqual(dlg.tipo, "pgs")
        self.assertEqual(dlg.tab.rowCount(), 4)
        self.assertEqual(dlg._linha, 0)                                      # a primeira fala marcada
        self.assertFalse(dlg.img_orig.isHidden())
        self.assertEqual(dlg.img_orig.pixmap().height(), 86)
        self.assertFalse(dlg.b_copiar.isEnabled())                           # (imagem: nada para copiar)
        dlg.ed_trad.setPlainText("Pelos poderes\nde Grayskull!")
        self.assertEqual(dlg.tab.item(0, dlg.COL_TRAD).text(), "Pelos poderes / de Grayskull!")
        dlg._andar(1)
        self.assertEqual(dlg._linha, 1)
        self.assertEqual(dlg.ed_trad.toPlainText(), "")
        dlg.ed_trad.setPlainText("Eu tenho a força!")
        dlg._andar(-1)
        self.assertEqual(dlg.ed_trad.toPlainText(), "Pelos poderes\nde Grayskull!")
        dlg.tab.cellWidget(2, dlg.COL_INC).findChild(gui.QCheckBox).setChecked(False)   # tira a de 28 s
        dlg.tab.cellWidget(3, dlg.COL_INC).findChild(gui.QCheckBox).setChecked(True)    # poe a de 31,8 s
        self.assertIn("2 de 3", dlg.lbl_conta.text())
        e = dlg.estado()
        self.assertEqual(e["fonte"]["codec"], L.CODEC_PGS)
        self.assertEqual(e["idioma"], "por")
        self.assertEqual(e["itens"], {"21000-24000": {"traducao": "Pelos poderes\nde Grayskull!"},
                                      "25000-27000": {"traducao": "Eu tenho a força!"},
                                      "28000-31500": {"incluir": False}, "31800-33000": {"incluir": True}})
        # trocar para a legenda de texto e voltar: o que foi feito continua preso a cada fala
        dlg.cmb_fonte.setCurrentIndex(1)
        self.assertEqual(dlg.tipo, "texto")
        self.assertTrue(dlg.b_copiar.isEnabled())
        self.assertEqual(dlg.ed_trad.toPlainText(), "Pelos poderes\nde Grayskull!")
        dlg._copiar_original()
        self.assertEqual(dlg.ed_trad.toPlainText(), TEXTOS[1])
        dlg.cmb_fonte.setCurrentIndex(0)
        self.assertEqual([it["incluir"] for it in dlg.itens], [True, True, False, True])
        dlg.done(0)

    def test_editor_sem_legenda_que_de_para_ler(self):
        fontes = [{"tipo": "filme", "arquivo": self.filme, "idx": 9, "codec": "dvd_subtitle", "idioma": "eng",
                   "atraso_ms": 0, "rotulo": "VobSub", "forcada": False, "suportada": False}]
        dlg = self.editor(self.dub(), fontes)
        self.assertIsNone(dlg.tipo)
        self.assertIn("VobSub", dlg.lbl_estado.text())
        self.assertFalse(dlg.bb.button(gui.QDialogButtonBox.StandardButton.Save).isEnabled())
        dlg.done(0)

    def test_janela_poe_a_legenda_no_arquivo_final(self):
        avisos = []
        info = QMessageBox.information
        QMessageBox.information = staticmethod(lambda *a, **k: avisos.append(a[2] if len(a) > 2 else ""))
        j = gui.Janela()
        try:
            j.erro = lambda titulo, detalhe, **_kw: self.fail((titulo, detalhe))
            j._carregar_filme(self.filme)
            d = self.dub()
            j.dubs.append(d)
            j._refresh_tabela(0)
            self.assertTrue(j.b_leg_trechos.isEnabled())
            dlg = self.editor(d)
            dlg.ed_trad.setPlainText("Pelos poderes")
            dlg.chk_orig.setChecked(True)
            d.legenda_trechos = dlg.estado()
            j._aplicar_legenda_trechos(d, dlg.itens, dlg.tipo, dlg.conj)
            dlg.done(0)
            trechos = [x for x in j.legendas if x.trechos]
            self.assertEqual([x.trechos["papel"] for x in trechos], ["traducao", "original"])
            trad, orig = trechos
            self.assertTrue(trad.forcada)
            self.assertFalse(orig.forcada)
            self.assertEqual(j.padrao_legenda, ("leg", trad))
            self.assertIn(("leg", trad), j.ordem)
            self.assertIn("Legenda desses trechos", j.lbl_preservar.text())
            # sem a faixa do original: ela sai da lista; a traducao continua (e continua padrao)
            d.legenda_trechos["original"] = False
            j._aplicar_legenda_trechos(d, dlg.itens, dlg.tipo, dlg.conj)
            self.assertEqual([x for x in j.legendas if x.trechos], [trad])
            self.assertEqual(j.padrao_legenda, ("leg", trad))
            # tirar a dublagem leva a legenda dela junto
            j.tab.selectRow(0)
            j.acao_remover()
            self.assertEqual([x for x in j.legendas if x.trechos], [])
            self.assertIsNone(j.padrao_legenda)
        finally:
            QMessageBox.information = info
            j.player.parar(silencioso=True)
            j.close()
            j.carregador.encerrar()


if __name__ == "__main__":
    unittest.main()
