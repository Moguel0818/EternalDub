# SPDX-License-Identifier: MIT
"""
1.6.7: Blu-ray pelo motor do EternalRemux (EternalDub_mpls.py e a ponte). A leitura do disco (pasta, playlist,
ISO) sem FFmpeg; juntar uma playlist num MKV conferido com o disco (LPCM -> FLAC com as mesmas amostras, os
horarios do disco, os capitulos); e o caminho da janela (escolher a versao, salvar, abrir o MKV como o filme).

Os discos de teste sao escritos aqui mesmo (tests/disco_bd.py, o mesmo do EternalRemux) e a ISO pequena
(tests/amostras_bd/mini.iso.gz) foi gravada pelo tsMuxeR, como um disco de verdade.
"""
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import detectar_atraso as da          # noqa: E402
import EternalDub_core as core        # noqa: E402
import EternalDub_i18n as i18n        # noqa: E402
import EternalDub_mpls as mp          # noqa: E402
import disco_bd as D                  # noqa: E402

AMOSTRAS = Path(__file__).resolve().parent / "amostras_bd"
T = D.T


def disco_de_mentira(raiz):
    """
    Um disco so com as playlists e pedacos de mentira (bytes diferentes em cada um), para o que nao precisa do
    FFmpeg: 00000 "assistir tudo" (00001 + 00002, 20 min), 00001 e 00002 (ja estao na 00000), 00003 (igual a 00000),
    00004 (trecho do 00003, conteudo proprio), 00005 (vinheta de 10 s), 00006 (usa o 00007, que nao existe).
    """
    raiz = D.preparar_pastas(raiz)
    for k, nome in enumerate(("00001", "00002", "00003", "00009")):
        (raiz / "BDMV" / "STREAM" / (nome + ".m2ts")).write_bytes(bytes([k + 1]) * (192 * 64 + k))
    fx = D.faixas_stn(("lpcm24", "ac3"), ["por", "eng"])
    a = {"clipe": "00001", "entrada": T(600), "saida": T(1200), "faixas": fx}
    b = {"clipe": "00002", "entrada": T(1000), "saida": T(1600), "faixas": fx}
    tudo = D.mpls([a, b], [(1, 0, T(600)), (1, 0, T(900)), (1, 1, T(1000))])
    D.salvar_mpls(raiz, "00000", tudo)
    D.salvar_mpls(raiz, "00001", D.mpls([a], [(1, 0, T(600))]))
    D.salvar_mpls(raiz, "00002", D.mpls([b], [(1, 0, T(1000))]))
    D.salvar_mpls(raiz, "00003", tudo)
    D.salvar_mpls(raiz, "00004", D.mpls([{"clipe": "00003", "entrada": T(700), "saida": T(1300), "faixas": fx}]))
    D.salvar_mpls(raiz, "00005", D.mpls([{"clipe": "00009", "entrada": T(600), "saida": T(610), "faixas": fx}]))
    D.salvar_mpls(raiz, "00006", D.mpls([{"clipe": "00007", "entrada": T(600), "saida": T(2400), "faixas": fx}]))
    return raiz


def iso_mini(pasta, nome="Mini Disco (2026).iso"):
    iso = Path(pasta) / nome
    with gzip.open(AMOSTRAS / "mini.iso.gz", "rb") as f, open(iso, "wb") as g:
        shutil.copyfileobj(f, g)
    return iso


class TestLer(unittest.TestCase):
    """O disco e as playlists, sem FFmpeg (roda tambem no teste do Windows)."""

    @classmethod
    def setUpClass(cls):
        i18n.definir("pt")
        cls.tmp = Path(tempfile.mkdtemp(prefix="eternaldub_bd_ler_"))
        cls.raiz = disco_de_mentira(cls.tmp / "MEU DISCO")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def abrir(self, caminho=None):
        disco, pedida = mp.abrir(str(caminho or self.raiz))
        self.addCleanup(mp.fechar, disco)
        return disco, pedida

    def test_reconhece_o_que_e_blu_ray(self):
        pl = self.raiz / "BDMV" / "PLAYLIST" / "00004.mpls"
        for caminho in (self.raiz, self.raiz / "BDMV", self.tmp, pl):
            self.assertTrue(mp.eh_blu_ray(str(caminho)), caminho)
        iso = self.tmp / "x.iso"
        iso.write_bytes(b"\0" * 2048)
        self.assertTrue(mp.eh_blu_ray(str(iso)))                    # pela extensao (abrir confere o resto)
        outra = self.tmp / "nada"
        outra.mkdir(exist_ok=True)
        for caminho in (outra, self.tmp / "filme.mkv", self.tmp / "nao_existe"):
            self.assertFalse(mp.eh_blu_ray(str(caminho)), caminho)

    def test_lista_recomendadas_primeiro_e_falta_no_fim(self):
        disco, pedida = self.abrir()
        self.assertIsNone(pedida)
        self.assertEqual(disco.nome, "MEU DISCO")
        lista = mp.playlists(disco)
        self.assertEqual([x["nome"] for x in lista], ["00000", "00004", "00003", "00001", "00002", "00005", "00006"])
        rec = {x["nome"]: x["recomendada"] for x in lista}
        self.assertEqual([n for n, r in rec.items() if r], ["00000", "00004"])
        por_nome = {x["nome"]: x for x in lista}
        self.assertEqual(por_nome["00000"]["itens"], 2)
        self.assertEqual(por_nome["00000"]["capitulos"], 3)
        self.assertAlmostEqual(por_nome["00000"]["duracao_s"], 1200.0, places=6)
        self.assertEqual(por_nome["00003"]["nota"], "igual à 00000")
        self.assertEqual(por_nome["00001"]["nota"], "já está na 00000")
        self.assertEqual(por_nome["00005"]["nota"], "curta (menu, aviso ou vinheta?)")
        self.assertEqual(por_nome["00006"]["nota"], "falta o arquivo 00007.m2ts")
        self.assertTrue(por_nome["00006"]["falta"])
        self.assertFalse(any(x["falta"] for x in lista[:-1]))
        self.assertIn("LPCM", por_nome["00000"]["faixas"])
        self.assertEqual(mp.escolha_padrao(lista), "00000")
        self.assertEqual(mp.escolha_padrao(lista, "00004"), "00004")
        self.assertIsNone(mp.escolha_padrao([]))

    def test_abrir_a_playlist_abre_o_disco_inteiro(self):
        disco, pedida = self.abrir(self.raiz / "BDMV" / "PLAYLIST" / "00004.mpls")
        self.assertEqual(pedida, "00004")
        self.assertEqual(len(mp.playlists(disco)), 7)                # as outras versoes tambem aparecem

    def test_erros_com_mensagem(self):
        solta = self.tmp / "solta"
        solta.mkdir(exist_ok=True)
        shutil.copy(self.raiz / "BDMV" / "PLAYLIST" / "00000.mpls", solta / "00000.mpls")
        with self.assertRaises(mp.ErroBluRay) as cm:
            mp.abrir(str(solta / "00000.mpls"))
        self.assertIn("BDMV/PLAYLIST", str(cm.exception))
        with self.assertRaises(mp.ErroBluRay):
            mp.abrir(str(solta))                                     # pasta sem BDMV
        ruim = D.preparar_pastas(self.tmp / "RUIM")
        (ruim / "BDMV" / "PLAYLIST" / "00000.mpls").write_bytes(b"MPLS0200 estragado")
        with self.assertRaises(mp.ErroBluRay) as cm:
            mp.abrir(str(ruim))
        self.assertIn("nenhuma playlist", str(cm.exception))
        with self.assertRaises(mp.ErroBluRay) as cm:
            mp.abrir(str(ruim / "BDMV" / "PLAYLIST" / "00000.mpls"))
        self.assertIn("00000", str(cm.exception))

    def assertMesmoArquivo(self, a, b):
        self.assertEqual(os.path.normcase(os.path.realpath(a)), os.path.normcase(os.path.realpath(b)))

    def test_nome_sugerido(self):
        disco, _ = self.abrir()
        outra = self.tmp / "saidas"
        outra.mkdir(exist_ok=True)
        self.assertMesmoArquivo(mp.nome_sugerido(disco, "00000", str(outra)), outra / "MEU DISCO - 00000.mkv")
        # a ultima pasta usada e dentro do disco (ou nao existe): ao lado da pasta do disco
        for preferida in (str(self.raiz / "BDMV" / "STREAM"), str(self.tmp / "sumiu"), ""):
            self.assertMesmoArquivo(mp.nome_sugerido(disco, "00004", preferida), self.tmp / "MEU DISCO - 00004.mkv")

    def test_nome_de_disco_com_caracteres_proibidos(self):
        raiz = disco_de_mentira(self.tmp / "Show: Ao Vivo?")
        disco, _ = self.abrir(raiz)
        nome = os.path.basename(mp.nome_sugerido(disco, "00000"))
        self.assertEqual(nome, "Show Ao Vivo - 00000.mkv")

    def test_observacoes_e_mensagens_traduzidas(self):
        try:
            i18n.definir("en")
            self.assertEqual(mp._nota("igual à 00000"), "same as 00000")
            self.assertEqual(mp._nota("falta o arquivo 00007.m2ts"), "missing file 00007.m2ts")
            self.assertEqual(mp._nota("curta (menu, aviso ou vinheta?)"), "short (menu, notice or bumper?)")
            self.assertEqual(mp.traduzir("   OK  vídeo h264 [und] PID 0x1011 — quadros: idênticos"),
                             "   OK  video h264 [und] PID 0x1011 — frames: identical")
            self.assertEqual(mp.traduzir("   aviso: os clipes têm as faixas em ordens diferentes: casando pelo PID"),
                             "   warning: the clips have the tracks in different orders: matching by PID")
            self.assertEqual(mp.traduzir("ERRO em 00006.mpls: Não encontrei X"), "ERROR in 00006.mpls: Not found: X")
            self.assertEqual(mp.traduzir("uma linha que o motor ainda nao escrevia"),
                             "uma linha que o motor ainda nao escrevia")
        finally:
            i18n.definir("pt")
        self.assertEqual(mp.traduzir("Pronto: x.mkv"), "Pronto: x.mkv")


class TestStreamhash(unittest.TestCase):
    """
    1.7.0: o motor do EternalRemux 1.1.3 le os dois formatos do streamhash (a 1.1.2 so lia o antigo, e a ponte trocava
    a funcao dele); os arquivos do motor vao iguais aos do EternalRemux.
    """

    H = ["8ac9a3f31f7c8a3ed58b5b5a3610247b", "0123456789abcdef0123456789abcdef"]

    def test_os_dois_formatos(self):
        antigo = "0,v,MD5=8ac9a3f31f7c8a3ed58b5b5a3610247b\n1,a,MD5=0123456789ABCDEF0123456789ABCDEF\n"
        novo = ("#format: stream checksums\n#version: 2\n#hash: MD5\n#tb 0: 1/90000\n#stream#, size, hash\n"
                "0,    123456, 8ac9a3f31f7c8a3ed58b5b5a3610247b\n1,      9000, 0123456789abcdef0123456789abcdef\n")
        self.assertEqual(mp.ler_streamhash(antigo), self.H)
        self.assertEqual(mp.ler_streamhash(novo), self.H)
        self.assertIs(mp.ler_streamhash, mp.rx.ler_streamhash)
        self.assertEqual(mp.rx.VERSAO, mp.bd.VERSAO_BD)
        self.assertGreaterEqual(tuple(int(x) for x in mp.rx.VERSAO.split(".")), (1, 1, 3))

    def test_md5_que_falta_nao_e_diferente(self):
        # o motor 1.1.3 diz "nao deu para conferir" (e nao "DIFERENTES (None / None)"); a janela traduz a linha
        linha = "ERRO vídeo h264 [und] PID 0x1011 — quadros: " + mp.rx._sem_md5(None, None)
        self.assertTrue(mp._CONFERE.match(linha))
        try:
            i18n.definir("en")
            t = mp.traduzir(linha)
            self.assertNotIn("não deu", t)
            self.assertIn("MD5", t)
            self.assertNotIn("amostras", mp.traduzir("OK  áudio flac [por] PID 0x1100 — amostras: idênticas"))
        finally:
            i18n.definir("pt")

    @unittest.skipUnless(D.tem_ffmpeg(), "precisa do FFmpeg")
    def test_com_o_ffmpeg_deste_computador(self):
        """O MD5 que o motor le do FFmpeg instalado (qualquer formato) e o md5 do PCM inteiro, calculado aqui mesmo."""
        import hashlib
        tmp = Path(tempfile.mkdtemp(prefix="eternaldub_t_md5_"))
        try:
            wav = tmp / "s.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=0.2:sample_rate=48000",
                            "-c:a", "pcm_s16le", str(wav)], check=True, stdin=subprocess.DEVNULL)
            f = mp.rx.achar_ferramentas()
            h = mp.rx._hashes(["-i", str(wav)], ["0:0"], ["pcm_s32le"], f, [], 200000, None, None, 0.0, 1.0)
            pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-map", "0:0", "-c:a", "pcm_s32le",
                                  "-f", "s32le", "-"], stdout=subprocess.PIPE, check=True,
                                 stdin=subprocess.DEVNULL).stdout
            self.assertEqual(h, [hashlib.md5(pcm).hexdigest()])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestISO(unittest.TestCase):
    """A ISO e lida direto (leitor UDF do EternalRemux), sem montar e sem FFmpeg."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="eternaldub_bd_iso_"))
        cls.iso = iso_mini(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_abre_a_iso_direto(self):
        self.assertTrue(mp.eh_blu_ray(str(self.iso)))
        msgs = []
        disco, pedida = mp.abrir(str(self.iso), msgs.append)
        try:
            self.assertIsNone(disco.montagem)
            self.assertEqual(disco.nome, "Mini Disco (2026)")
            lista = mp.playlists(disco)
            self.assertEqual([(x["nome"], x["recomendada"], x["falta"]) for x in lista], [("00000", True, False)])
            self.assertEqual(lista[0]["capitulos"], 2)
            self.assertEqual(os.path.normcase(os.path.realpath(mp.nome_sugerido(disco, "00000", "", str(self.iso)))),
                             os.path.normcase(os.path.realpath(self.tmp / "Mini Disco (2026) - 00000.mkv")))
        finally:
            mp.fechar(disco)
        self.assertTrue(any("sem montar" in m for m in msgs), msgs)


def sondar(caminho):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-show_format", "-of", "json",
                        str(caminho)], stdout=subprocess.PIPE, check=True, stdin=subprocess.DEVNULL)
    return json.loads(p.stdout.decode("utf-8"))


@unittest.skipUnless(D.tem_ffmpeg(), "precisa do FFmpeg")
class TestGerar(unittest.TestCase):
    """Juntar e conferir de verdade (clipes .m2ts gerados pelo FFmpeg: H.264 + LPCM + AC-3)."""

    @classmethod
    def setUpClass(cls):
        i18n.definir("pt")
        cls.tmp = Path(tempfile.mkdtemp(prefix="eternaldub_bd_gerar_"))
        cls.raiz = D.disco_padrao(cls.tmp / "SHOW")
        cls.ferr = core.achar_ferramentas()
        cls.disco, _ = mp.abrir(str(cls.raiz))

    @classmethod
    def tearDownClass(cls):
        mp.fechar(cls.disco)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def gerar(self, nome_pl, arquivo, **kw):
        msgs = []
        r = mp.gerar_mkv(self.disco, nome_pl, str(self.tmp / arquivo), self.ferr, msgs.append, **kw)
        return r, msgs

    def test_assistir_tudo_lpcm_vira_flac_conferido(self):
        r, msgs = self.gerar("00000", "tudo.mkv")
        self.assertTrue(r["ok"] and r["conferido"], msgs)
        self.assertEqual(r["saida"], str(self.tmp / "tudo.mkv"))
        self.assertEqual((r["playlist"], r["itens"], r["capitulos"]), ("00000", 2, 3))
        self.assertAlmostEqual(r["duracao_s"], 11.0, delta=0.05)
        self.assertTrue(all(ok for _rot, ok, _det in r["conferencia"]), r["conferencia"])
        s = sondar(r["saida"])
        self.assertEqual([x["codec_name"] for x in s["streams"]], ["h264", "flac", "ac3"])
        self.assertEqual([x.get("tags", {}).get("language") for x in s["streams"][1:]], ["por", "eng"])
        self.assertEqual(s["streams"][1].get("bits_per_raw_sample"), "24")
        self.assertEqual(len(s["chapters"]), 3)
        # (o AC-3 do disco comeca 5,3 ms antes do video: o MKV comeca nele e os capitulos vem 5,3 ms depois)
        for obtido, esperado in zip([float(c["start_time"]) for c in s["chapters"]], [0.0, 3.0053, 6.0053]):
            self.assertAlmostEqual(obtido, esperado, delta=0.0011)
        # a sincronia do disco continua: cada bipe junto do seu quadro branco, nos dois pedacos
        bipes, flashes = D.bipes(r["saida"], 0), D.flashes(r["saida"])
        self.assertEqual((len(bipes), len(flashes)), (11, 11))
        for b, f in zip(bipes, flashes):
            self.assertAlmostEqual(b, f, delta=0.0011)
        self.assertTrue(any("idênticos" in m for m in msgs), msgs)

    def test_trecho_de_pedaco_51(self):
        r, msgs = self.gerar("00004", "trecho.mkv")
        self.assertTrue(r["ok"], msgs)
        s = sondar(r["saida"])
        self.assertEqual([x["codec_name"] for x in s["streams"]], ["h264", "flac"])
        self.assertEqual(s["streams"][1]["channels"], 6)
        self.assertAlmostEqual(float(s["format"]["duration"]), 4.5, delta=0.1)

    def test_pedaco_faltando(self):
        with self.assertRaises(mp.ErroBluRay) as cm:
            self.gerar("00006", "falta.mkv")
        self.assertIn("00007.m2ts", str(cm.exception))
        self.assertFalse((self.tmp / "falta.mkv").exists())

    def test_cancelar_nao_deixa_arquivo(self):
        cancelar = threading.Event()
        cancelar.set()
        with self.assertRaises(da.Cancelado):
            self.gerar("00001", "cancelado.mkv", cancelar=cancelar)
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith("cancelado")], [])

    def test_sem_conferir(self):
        r, msgs = self.gerar("00002", "sem_conferir.mkv", conferir=False)
        self.assertTrue(r["ok"])
        self.assertFalse(r["conferido"])
        self.assertEqual(r["conferencia"], [])
        self.assertTrue(os.path.isfile(r["saida"]))

    def test_iso_lida_direto(self):
        iso = iso_mini(self.tmp, "mini.iso")
        disco, _ = mp.abrir(str(iso))
        try:
            r = mp.gerar_mkv(disco, "00000", str(self.tmp / "da_iso.mkv"), self.ferr)
        finally:
            mp.fechar(disco)
        self.assertTrue(r["ok"] and r["conferido"])
        s = sondar(r["saida"])
        self.assertEqual([x["codec_name"] for x in s["streams"]], ["h264", "flac", "ac3", "hdmv_pgs_subtitle"])
        self.assertEqual([x.get("tags", {}).get("language") for x in s["streams"][1:]], ["por", "eng", "por"])


try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
    TEM_QT = True
except Exception:                                   # pragma: no cover
    TEM_QT = False


@unittest.skipUnless(TEM_QT, "precisa do PySide6")
class TestJanelaDeEscolha(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")

    def test_mostra_as_recomendadas_e_escolhe(self):
        lista = [{"nome": n, "duracao_s": dur, "itens": 1, "capitulos": 1, "angulos": 1, "faixas": "V: H.264",
                  "recomendada": rec, "nota": nota, "falta": falta}
                 for n, dur, rec, nota, falta in (("00800", 7000.0, True, "", False), ("00801", 6000.0, True, "", False),
                                                 ("00001", 600.0, False, "já está na 00800", False),
                                                 ("00006", 90.0, False, "falta o arquivo 00007.m2ts", True))]
        dlg = self.gui.EscolherPlaylist("MEU DISCO", lista, "00801")
        visiveis = [lista[i]["nome"] for i in range(len(lista)) if not dlg.tab.isRowHidden(i)]
        self.assertEqual(visiveis, ["00800", "00801"])
        self.assertEqual(dlg.resultado(), ("00801", True))
        dlg.chk_todas.setChecked(True)
        self.assertFalse(any(dlg.tab.isRowHidden(i) for i in range(len(lista))))
        dlg.tab.selectRow(3)                                        # pedaco faltando: nao da para escolher
        self.assertNotEqual(dlg.resultado(), ("00006", True))
        dlg.tab.selectRow(0)
        dlg.chk_conferir.setChecked(False)
        self.assertEqual(dlg.resultado(), ("00800", False))
        self.assertTrue(dlg.b_ok.isEnabled())


@unittest.skipUnless(TEM_QT and D.tem_ffmpeg(), "precisa do PySide6 e do FFmpeg")
class TestAbrirNaJanela(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import EternalDub_gui as gui
        cls.gui = gui
        cls.app = QApplication.instance() or QApplication([])
        i18n.definir("pt")
        cls.tmp = Path(tempfile.mkdtemp(prefix="eternaldub_bd_gui_"))
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(cls.tmp / "config"))
        cls.raiz = D.preparar_pastas(cls.tmp / "CLIPES")
        st = cls.raiz / "BDMV" / "STREAM"
        au = ("lpcm24", "ac3")
        D.gerar_clipe(st / "00001.m2ts", 1, duracao=4, inicio=600.0, audio=au)
        D.gerar_clipe(st / "00002.m2ts", 2, duracao=3, inicio=900.0, audio=au)
        fx = D.faixas_stn(au, ["por", "eng"])
        a = {"clipe": "00001", "entrada": T(600), "saida": T(604), "faixas": fx}
        b = {"clipe": "00002", "entrada": T(900), "saida": T(903), "faixas": fx}
        D.salvar_mpls(cls.raiz, "00000", D.mpls([a, b], [(1, 0, T(600)), (1, 1, T(900))]))
        D.salvar_mpls(cls.raiz, "00001", D.mpls([a], [(1, 0, T(600))]))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def rodar(self, caminho, aceitar=True, nome_saida="clipes.mkv"):
        j = self.gui.Janela()
        erros, sugestoes = [], []
        j.erro = lambda titulo, detalhe, **_kw: erros.append((titulo, detalhe))
        j.aviso = lambda texto, **_kw: erros.append(texto)
        saida = str(self.tmp / nome_saida)
        exec_original = self.gui.EscolherPlaylist.exec
        salvar_original = QFileDialog.getSaveFileName
        pergunta_original = QMessageBox.question
        self.gui.EscolherPlaylist.exec = lambda dlg: (QDialog.DialogCode.Accepted if aceitar else
                                                      QDialog.DialogCode.Rejected)
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (sugestoes.append(a[2]), (saida[:-4], ""))[1])
        # "nao passou na conferencia: abrir mesmo assim?" seria uma janela esperando um clique: vira um erro
        QMessageBox.question = staticmethod(lambda *a, **k: (erros.append(("pergunta", a[2])),
                                                             QMessageBox.StandardButton.No)[1])
        try:
            j._carregar_filme(str(caminho))                 # o mesmo caminho de Abrir filme... e de arrastar
            fim = time.monotonic() + 180
            while time.monotonic() < fim and (j._ocupado() or (aceitar and j.film is None and not erros)):
                QApplication.processEvents()
                time.sleep(0.02)
            QApplication.processEvents()
        finally:
            self.gui.EscolherPlaylist.exec = exec_original
            QFileDialog.getSaveFileName = salvar_original
            QMessageBox.question = pergunta_original
        self.addCleanup(self.fechar, j)
        return j, erros, sugestoes, saida

    @staticmethod
    def fechar(j):
        j.player.parar(silencioso=True)
        j.close()
        j.carregador.encerrar()

    def test_abre_o_disco_como_filme(self):
        j, erros, sugestoes, saida = self.rodar(self.raiz)
        self.assertEqual(erros, [])
        self.assertTrue(sugestoes[0].endswith("CLIPES - 00000.mkv"), sugestoes)
        self.assertIsNotNone(j.film)
        self.assertEqual(os.path.abspath(j.film.caminho), os.path.abspath(saida))      # .mkv foi acrescentado
        self.assertEqual([f.idioma for f in j.film.audios], ["por", "eng"])
        self.assertAlmostEqual(j.film.duracao, 7.0, delta=0.1)
        self.assertIsNone(j._bd_aberto)                                                # o disco foi fechado
        texto = j.txt_log.toPlainText()
        self.assertIn("idênticos", texto)
        self.assertIn("Blu-ray: playlist 00000 juntada", texto)

    def test_desistir_fecha_o_disco(self):
        j, erros, sugestoes, _ = self.rodar(self.raiz / "BDMV" / "PLAYLIST" / "00001.mpls", aceitar=False,
                                            nome_saida="desistiu.mkv")
        self.assertEqual((erros, sugestoes), ([], []))
        self.assertIsNone(j.film)
        self.assertIsNone(j._bd_aberto)
        self.assertFalse((self.tmp / "desistiu.mkv").exists())

    def test_erro_aparece_so_com_a_mensagem(self):
        solta = self.tmp / "solta"
        solta.mkdir(exist_ok=True)
        shutil.copy(self.raiz / "BDMV" / "PLAYLIST" / "00000.mpls", solta / "00000.mpls")
        j, erros, _s, _saida = self.rodar(solta / "00000.mpls", nome_saida="erro.mkv")
        self.assertEqual(len(erros), 1, erros)
        titulo, detalhe = erros[0]
        self.assertEqual(titulo, "Blu-ray")
        self.assertIn("BDMV/PLAYLIST", detalhe)
        self.assertNotIn("Traceback", detalhe)
        self.assertIsNone(j._bd_aberto)


if __name__ == "__main__":
    unittest.main()
