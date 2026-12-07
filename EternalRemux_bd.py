# SPDX-License-Identifier: MIT
# EternalRemux - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalRemux_bd.py - tudo que e do DISCO Blu-ray e nao precisa de FFmpeg nem de interface.

  * le as playlists (.mpls): os clipes (.m2ts) na ordem, os tempos de entrada e saida (IN/OUT) de cada um,
    os capitulos, os angulos e a tabela de faixas (STN: PID, formato e idioma de cada faixa, na ordem do disco);
  * acha a pasta BDMV (numa pasta, numa unidade ou numa ISO montada);
  * le a ISO direto, sem montar nem extrair (EternalRemux_udf.py). Plano B: monta a ISO (Windows:
    Mount-DiskImage, somente leitura; macOS: hdiutil; Linux: udisksctl) e desmonta no fim;
  * confere o MD5 da ISO com o arquivo .md5 que estiver ao lado dela;
  * escolhe as playlists recomendadas (todo o conteudo do disco, sem repetir).

Tempos: em ticks de 45 kHz (a unidade do proprio Blu-ray), sempre inteiros. Nada aqui arredonda tempo.
Formato do MPLS conferido com a libbluray (tests/test_mpls.py usa playlists feitas pelo tsMuxeR).
"""
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

VERSAO_BD = "1.1.3"
TICKS = 45000                       # ticks por segundo nos tempos do Blu-ray
CRIAR_SEM_JANELA = 0x08000000 if sys.platform == "win32" else 0


class ErroMPLS(ValueError):
    """Playlist que nao segue o formato (arquivo cortado, corrompido ou que nao e MPLS)."""


class ErroDisco(RuntimeError):
    """Problema para abrir o disco (sem BDMV, ISO que nao monta etc.)."""


# ----------------------------------------------------------------- nomes legiveis
CODEC_VIDEO = {0x01: "MPEG-1", 0x02: "MPEG-2", 0x1B: "H.264", 0x20: "H.264 MVC (3D)", 0x24: "HEVC",
               0xEA: "VC-1"}
CODEC_AUDIO = {0x03: "MPEG áudio", 0x04: "MPEG áudio", 0x80: "LPCM", 0x81: "Dolby Digital", 0x82: "DTS",
               0x83: "Dolby TrueHD", 0x84: "Dolby Digital Plus", 0x85: "DTS-HD HR", 0x86: "DTS-HD MA",
               0xA1: "Dolby Digital Plus", 0xA2: "DTS Express"}
CODEC_OUTROS = {0x90: "PGS", 0x91: "menu (IG)", 0x92: "texto"}
FORMATO_VIDEO = {1: "480i", 2: "576i", 3: "480p", 4: "1080i", 5: "720p", 6: "1080p", 7: "576p", 8: "2160p"}
TAXA_VIDEO = {1: "23,976", 2: "24", 3: "25", 4: "29,97", 6: "50", 7: "59,94"}
CANAIS_AUDIO = {1: "1.0", 3: "2.0", 6: "multicanal", 12: "2.0+multicanal"}
TAXA_AUDIO = {1: "48 kHz", 4: "96 kHz", 5: "192 kHz", 12: "48/192 kHz", 14: "48/96 kHz"}

_VIDEO_CT = (0x01, 0x02, 0x1B, 0x20, 0x24, 0xEA)
_AUDIO_CT = (0x03, 0x04, 0x80, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0xA1, 0xA2)


def tamanho_texto(b):
    """Bytes -> '4.98 GB', '212 MB'..."""
    if b >= 1e9:
        return "%.2f GB" % (b / 1e9)
    if b >= 1e6:
        return "%.0f MB" % (b / 1e6)
    return "%.0f kB" % (b / 1e3)


def formatar_tempo(ticks, casas=0):
    """45 kHz -> 'h:mm:ss' (ou 'h:mm:ss.fff' com casas decimais)."""
    if casas:
        s = ticks / TICKS
        h, s = divmod(s, 3600)
        m, s = divmod(s, 60)
        return "%d:%02d:%0*.*f" % (h, m, 3 + casas, casas, s)
    s = int(round(ticks / TICKS))
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)


# ----------------------------------------------------------------- estruturas
@dataclass
class Faixa:
    """Uma faixa da tabela STN de um PlayItem (o que o player oferece no menu de áudio/legendas)."""
    grupo: str                  # video, audio, legenda, menu, audio_sec, video_sec, legenda_pip, dolby_vision
    pid: int
    codificacao: int
    formato: int = 0
    taxa: int = 0
    idioma: str = ""
    tipo_entrada: int = 1       # 1 = esta no proprio .m2ts; 2/3/4 = em outro arquivo (sub-caminho)
    sub_caminho: int = -1

    @property
    def no_clipe(self):
        return self.tipo_entrada == 1

    @property
    def codec(self):
        return (CODEC_VIDEO.get(self.codificacao) or CODEC_AUDIO.get(self.codificacao)
                or CODEC_OUTROS.get(self.codificacao) or "tipo 0x%02X" % self.codificacao)

    def descricao(self):
        partes = [self.codec]
        if self.codificacao in _VIDEO_CT:
            partes += [FORMATO_VIDEO.get(self.formato, ""), TAXA_VIDEO.get(self.taxa, "")]
        elif self.codificacao in _AUDIO_CT:
            partes += [CANAIS_AUDIO.get(self.formato, "")]
        if self.idioma and self.idioma != "und":
            partes.append(self.idioma)
        return " ".join(p for p in partes if p)


@dataclass
class Item:
    """PlayItem: um trecho [entrada, saida) de um clipe .m2ts."""
    clipe: str                  # nome do .m2ts sem extensao ("00001")
    codec_id: str               # "M2TS"
    entrada: int                # IN, ticks de 45 kHz no relogio do clipe (= PTS / 2)
    saida: int                  # OUT
    conexao: int = 1            # connection_condition (1 = sem emenda, 5/6 = emenda perfeita)
    stc: int = 0
    angulos: list = field(default_factory=list)     # clipes dos angulos 2, 3...
    faixas: list = field(default_factory=list)      # [Faixa], na ordem do disco

    @property
    def duracao(self):
        return self.saida - self.entrada


@dataclass
class Marca:
    tipo: int                   # 1 = capitulo (entry mark), 2 = ponto de ligacao
    item: int                   # indice do PlayItem
    tempo: int                  # ticks no relogio do clipe
    duracao: int = 0


@dataclass
class Playlist:
    nome: str                   # "00001"
    caminho: str
    versao: str
    tipo_reproducao: int
    itens: list
    marcas: list
    sub_caminhos: int = 0

    @property
    def duracao(self):
        return sum(it.duracao for it in self.itens)

    @property
    def angulos(self):
        return max([1 + len(it.angulos) for it in self.itens] or [1])

    def inicio_do_item(self, i):
        """Onde o item i comeca na linha do tempo da playlist (ticks)."""
        return sum(it.duracao for it in self.itens[:i])

    def faixas(self):
        """Faixas do primeiro item (os itens de uma playlist normalmente tem a mesma tabela)."""
        return list(self.itens[0].faixas) if self.itens else []

    def clipes(self, angulo=1):
        """Nomes dos .m2ts na ordem (no angulo pedido, quando o item tem angulos)."""
        nomes = []
        for it in self.itens:
            if angulo > 1 and len(it.angulos) >= angulo - 1:
                nomes.append(it.angulos[angulo - 2])
            else:
                nomes.append(it.clipe)
        return nomes

    def assinatura(self):
        return tuple((it.clipe, it.entrada, it.saida, tuple(it.angulos)) for it in self.itens)

    def capitulos(self, distancia_min=TICKS // 4, folga_fim=TICKS // 2):
        """
        Inicio de cada capitulo (ticks na linha do tempo da playlist), como um player calcula:
        inicio do item + (tempo da marca - IN do item). Sem repetidos (< 0,25 s um do outro) e sem a marca
        que alguns discos poem no finalzinho (< 0,5 s antes do fim). O primeiro sempre e 0.
        """
        tempos = []
        total = self.duracao
        for m in self.marcas:
            if m.tipo != 1 or not (0 <= m.item < len(self.itens)):
                continue
            it = self.itens[m.item]
            t = self.inicio_do_item(m.item) + max(0, min(m.tempo, it.saida) - it.entrada)
            if t < total - folga_fim or t == 0:
                tempos.append(t)
        tempos.sort()
        limpos = []
        for t in tempos:
            if not limpos or t - limpos[-1] >= distancia_min:
                limpos.append(t)
        if limpos and limpos[0] != 0:
            if limpos[0] < distancia_min:
                limpos[0] = 0
            else:
                limpos.insert(0, 0)
        return limpos

    def resumo_faixas(self):
        """Texto curto das faixas (do jeito que o disco descreve)."""
        fx = self.faixas()
        grupos = []
        for nome, g in (("V", "video"), ("A", "audio"), ("L", "legenda")):
            sel = [f for f in fx if f.grupo == g]
            if sel:
                grupos.append("%s: %s" % (nome, ", ".join(f.descricao() for f in sel)))
        return " | ".join(grupos)


# ----------------------------------------------------------------- leitura do MPLS
class _Leitor:
    def __init__(self, dados, nome):
        self.d = dados
        self.nome = nome

    def _falta(self, pos, n):
        if pos < 0 or pos + n > len(self.d):
            raise ErroMPLS("%s: arquivo cortado ou corrompido (posição %d, tamanho %d)" % (self.nome, pos,
                                                                                        len(self.d)))

    def u8(self, pos):
        self._falta(pos, 1)
        return self.d[pos]

    def u16(self, pos):
        self._falta(pos, 2)
        return struct.unpack_from(">H", self.d, pos)[0]

    def u32(self, pos):
        self._falta(pos, 4)
        return struct.unpack_from(">I", self.d, pos)[0]

    def texto(self, pos, n):
        self._falta(pos, n)
        return self.d[pos:pos + n].decode("ascii", "replace")


def _idioma(txt):
    txt = "".join(c for c in txt.lower() if "a" <= c <= "z")
    return txt if len(txt) == 3 else ""


def _ler_faixa(r, pos, grupo):
    """stream_entry + stream_attributes. Devolve (Faixa, posicao seguinte)."""
    n = r.u8(pos)
    tipo = r.u8(pos + 1)
    sub = -1
    if tipo == 1:
        pid = r.u16(pos + 2)
    elif tipo == 2:
        sub, pid = r.u8(pos + 2), r.u16(pos + 4)
    elif tipo in (3, 4):
        sub, pid = r.u8(pos + 2), r.u16(pos + 3)
    else:
        pid = 0
    pos += 1 + n
    n = r.u8(pos)
    a = pos + 1
    ct = r.u8(a) if n else 0
    formato = taxa = 0
    idioma = ""
    if ct in _VIDEO_CT:
        formato, taxa = r.u8(a + 1) >> 4, r.u8(a + 1) & 0x0F
    elif ct in _AUDIO_CT:
        formato, taxa = r.u8(a + 1) >> 4, r.u8(a + 1) & 0x0F
        idioma = _idioma(r.texto(a + 2, 3))
    elif ct in (0x90, 0x91):
        idioma = _idioma(r.texto(a + 1, 3))
    elif ct == 0x92:
        idioma = _idioma(r.texto(a + 2, 3))
    return Faixa(grupo, pid, ct, formato, taxa, idioma, tipo, sub), pos + 1 + n


def _ler_stn(r, pos):
    """Tabela de faixas (STN_table) na ordem do disco."""
    n = r.u16(pos)
    fim = pos + 2 + n
    if n < 14:
        return [], fim
    nv, na, npg, nig, nsa, nsv, npip, ndv = (r.u8(pos + 4 + i) for i in range(8))
    p = pos + 16
    faixas = []
    for grupo, qtd in (("video", nv), ("audio", na), ("legenda", npg), ("legenda_pip", npip), ("menu", nig)):
        for _ in range(qtd):
            f, p = _ler_faixa(r, p, grupo)
            faixas.append(f)
    for _ in range(nsa):
        f, p = _ler_faixa(r, p, "audio_sec")
        faixas.append(f)
        k = r.u8(p)
        p += 2 + k + (k & 1)
    for _ in range(nsv):
        f, p = _ler_faixa(r, p, "video_sec")
        faixas.append(f)
        k = r.u8(p)
        p += 2 + k + (k & 1)
        k = r.u8(p)
        p += 2 + k + (k & 1)
    for _ in range(ndv):
        f, p = _ler_faixa(r, p, "dolby_vision")
        faixas.append(f)
    return faixas, fim


def ler_mpls(dados, nome="playlist"):
    """Le um .mpls (bytes) -> Playlist. Levanta ErroMPLS se o arquivo nao for valido."""
    r = _Leitor(dados, nome)
    if r.texto(0, 4) != "MPLS":
        raise ErroMPLS("%s: não é uma playlist de Blu-ray (MPLS)" % nome)
    versao = r.texto(4, 4)
    pos_lista, pos_marcas = r.u32(8), r.u32(12)
    tipo_reproducao = r.u8(40 + 5) if len(dados) > 46 else 1
    if pos_lista < 40 or pos_lista + 10 > len(dados):
        raise ErroMPLS("%s: endereço da lista inválido" % nome)
    n_itens, n_sub = r.u16(pos_lista + 6), r.u16(pos_lista + 8)
    p = pos_lista + 10
    itens = []
    for _ in range(n_itens):
        tam = r.u16(p)
        ini = p + 2
        fim = ini + tam
        clipe, codec_id = r.texto(ini, 5), r.texto(ini + 5, 4)
        bandeiras = r.u16(ini + 9)
        multi = (bandeiras >> 4) & 1
        conexao = bandeiras & 0x0F
        stc = r.u8(ini + 11)
        entrada, saida = r.u32(ini + 12), r.u32(ini + 16)
        q = ini + 32                            # pula UO mask (8), flags (1), still (3)
        angulos = []
        if multi:
            n_ang = max(1, r.u8(q))
            q += 2
            for _a in range(n_ang - 1):
                angulos.append(r.texto(q, 5))
                q += 10
        faixas, _ = _ler_stn(r, q)
        if saida < entrada:
            raise ErroMPLS("%s: item %d com fim antes do começo" % (nome, len(itens)))
        itens.append(Item(clipe, codec_id, entrada, saida, conexao, stc, angulos, faixas))
        p = fim
    marcas = []
    if pos_marcas and pos_marcas + 6 <= len(dados):
        n_marcas = r.u16(pos_marcas + 4)
        q = pos_marcas + 6
        for _ in range(n_marcas):
            marcas.append(Marca(r.u8(q + 1), r.u16(q + 2), r.u32(q + 4), r.u32(q + 10)))
            q += 14
    return Playlist(Path(nome).stem, nome, versao, tipo_reproducao, itens, marcas, n_sub)


def ler_mpls_arquivo(caminho):
    caminho = Path(caminho)
    return ler_mpls(caminho.read_bytes(), str(caminho))


# ----------------------------------------------------------------- de onde vem os arquivos
def _filho(pasta, nome):
    """Subpasta/arquivo pelo nome, sem ligar para maiusculas (o Linux diferencia, o disco nao)."""
    pasta = Path(pasta)
    direto = pasta / nome
    if direto.exists():
        return direto
    try:
        for p in pasta.iterdir():
            if p.name.lower() == nome.lower():
                return p
    except OSError:
        pass
    return None


class FontePasta:
    """Disco numa pasta ou unidade (ou ISO montada / extraida)."""
    tipo = "pasta"
    precisa_subfile = False

    def __init__(self, raiz):
        self.raiz = Path(raiz)

    def _real(self, rel):
        atual = self.raiz
        for parte in [x for x in str(rel).replace("\\", "/").split("/") if x]:
            atual = _filho(atual, parte)
            if atual is None:
                return None
        return atual

    def existe(self, rel):
        return self._real(rel) is not None

    def eh_pasta(self, rel):
        r = self._real(rel)
        return bool(r and r.is_dir())

    def listar(self, rel=""):
        r = self._real(rel)
        try:
            return sorted(p.name for p in r.iterdir()) if r and r.is_dir() else []
        except OSError:
            return []

    def ler(self, rel):
        r = self._real(rel)
        if r is None or not r.is_file():
            raise FileNotFoundError(rel)
        return r.read_bytes()

    def tamanho(self, rel):
        r = self._real(rel)
        return r.stat().st_size if r else 0

    def ler_trecho(self, rel, pos, n):
        r = self._real(rel)
        if r is None or not r.is_file():
            raise FileNotFoundError(rel)
        with open(r, "rb") as fh:
            fh.seek(pos)
            return fh.read(n)

    def caminho_ffmpeg(self, rel):
        r = self._real(rel)
        return os.path.abspath(str(r)) if r and r.is_file() else None

    def mostrar(self, rel=""):
        r = self._real(rel)
        return str(r if r else self.raiz / rel)

    def fechar(self):
        pass


class FonteISO:
    """
    ISO lida direto pelo EternalRemux_udf (sem montar, sem extrair). O FFmpeg le cada .m2ts de dentro da ISO
    pelo protocolo subfile (o mesmo trecho de bytes que o Windows mostraria montando a ISO).
    """
    tipo = "iso"
    precisa_subfile = True

    def __init__(self, iso):
        import EternalRemux_udf as udf
        self._udf = udf
        self.caminho = os.path.abspath(str(iso))
        self.iso = udf.ISO(self.caminho)

    def existe(self, rel):
        return self.iso.existe(rel)

    def eh_pasta(self, rel):
        return self.iso.eh_pasta(rel)

    def listar(self, rel=""):
        return self.iso.listar(rel)

    def ler(self, rel):
        return self.iso.ler(rel)

    def tamanho(self, rel):
        return self.iso.tamanho(rel)

    def ler_trecho(self, rel, pos, n):
        return self.iso.ler_trecho(rel, pos, n)

    def picado(self, rel):
        t = self.iso.trechos(rel)
        return t is None or len(t) != 1 or t[0][0] is None

    def caminho_ffmpeg(self, rel):
        if not self.iso.existe(rel):
            return None
        return self._udf.url_ffmpeg(self.caminho, self.iso.trechos(rel))

    def mostrar(self, rel=""):
        return "%s › %s" % (os.path.basename(self.caminho), rel) if rel else os.path.basename(self.caminho)

    def fechar(self):
        self.iso.fechar()


def _base_bd(fonte, profundidade=3, base=""):
    """Caminho (dentro da fonte) da pasta que contem BDMV/PLAYLIST, ou None."""
    def junta(*p):
        return "/".join(x for x in (base,) + p if x)
    if base.split("/")[-1].lower() == "bdmv" and fonte.eh_pasta(junta("PLAYLIST")):
        return "/".join(base.split("/")[:-1])
    if fonte.eh_pasta(junta("BDMV", "PLAYLIST")):
        return base
    if profundidade > 0:
        for nome in fonte.listar(base):
            if fonte.eh_pasta(junta(nome)):
                achado = _base_bd(fonte, profundidade - 1, junta(nome))
                if achado is not None:
                    return achado
    return None


def achar_raiz(caminho, profundidade=3):
    """Pasta que contem BDMV/ (aceita a propria BDMV, a pasta do disco ou ate 3 niveis acima)."""
    caminho = Path(caminho)
    if not caminho.is_dir():
        return None
    base = _base_bd(FontePasta(caminho), profundidade)
    if base is None:
        return None
    real = FontePasta(caminho)._real(base) if base else caminho
    return real


def titulo_do_disco(fonte, base=""):
    """Nome do disco gravado em BDMV/META/DL/bdmt_*.xml (portugues, ingles ou o que houver)."""
    pasta = "/".join(x for x in (base, "BDMV", "META", "DL") if x)
    nomes = [n for n in fonte.listar(pasta) if n.lower().endswith(".xml")]
    nomes.sort(key=lambda n: (0 if "por" in n.lower() else 1 if "eng" in n.lower() else 2, n))
    for n in nomes:
        try:
            texto = fonte.ler(pasta + "/" + n).decode("utf-8", "replace")
        except OSError:
            continue
        m = re.search(r"<di:name>(.*?)</di:name>", texto, re.S)
        if m and m.group(1).strip():
            return re.sub(r"\s+", " ", m.group(1)).strip()
    return ""


class Disco:
    """Um Blu-ray aberto (pasta, unidade, ISO lida direto ou montada): playlists e caminho dos clipes."""

    def __init__(self, fonte, nome="", montagem=None, base=None):
        if isinstance(fonte, (str, Path)):
            fonte = FontePasta(fonte)
        self.fonte = fonte
        self.montagem = montagem
        self.base = _base_bd(fonte) if base is None else base
        if self.base is None:
            raise ErroDisco("Não achei a pasta BDMV em %s" % fonte.mostrar())
        self.titulo = titulo_do_disco(fonte, self.base)
        self.nome = nome or self.titulo or "Blu-ray"
        self.playlists = []
        self.erros = []
        self._clipes = {}
        self._ler_playlists()

    def rel(self, *partes):
        return "/".join(x for x in (self.base,) + partes if x)

    @property
    def raiz(self):
        return self.fonte.mostrar(self.base)

    def _ler_playlists(self):
        pasta = self.rel("BDMV", "PLAYLIST")
        reserva = self.rel("BDMV", "BACKUP", "PLAYLIST")
        nomes_reserva = {n.lower(): n for n in self.fonte.listar(reserva)}
        for nome in [n for n in self.fonte.listar(pasta) if n.lower().endswith(".mpls")]:
            try:
                self.playlists.append(ler_mpls(self.fonte.ler(pasta + "/" + nome), nome))
                continue
            except (ErroMPLS, OSError) as e:
                erro = str(e)
            if nome.lower() in nomes_reserva:
                try:
                    copia = reserva + "/" + nomes_reserva[nome.lower()]
                    self.playlists.append(ler_mpls(self.fonte.ler(copia), nome))
                    self.erros.append("%s estava com problema; usei a cópia de BACKUP (%s)" % (nome, erro))
                    continue
                except (ErroMPLS, OSError):
                    pass
            self.erros.append(erro)
        self.playlists.sort(key=lambda p: p.nome)

    def playlist(self, nome):
        nome = Path(str(nome)).stem.zfill(5)
        return next((p for p in self.playlists if p.nome == nome), None)

    def _rel_clipe(self, nome):
        if nome not in self._clipes:
            achado = None
            pasta = self.rel("BDMV", "STREAM")
            for n in self.fonte.listar(pasta):
                base, ext = os.path.splitext(n)
                if base.lower() == nome.lower() and ext.lower() in (".m2ts", ".mts"):
                    achado = pasta + "/" + n
                    break
            self._clipes[nome] = achado
        return self._clipes[nome]

    def caminho_clipe(self, nome):
        """O que passar ao FFmpeg para ler o clipe (caminho ou URL subfile), ou None se nao existe."""
        r = self._rel_clipe(nome)
        return self.fonte.caminho_ffmpeg(r) if r else None

    def tem_clipe(self, nome):
        return self._rel_clipe(nome) is not None

    def tamanho_clipe(self, nome):
        r = self._rel_clipe(nome)
        try:
            return self.fonte.tamanho(r) if r else 0
        except OSError:
            return 0

    def _assinatura_conteudo(self, nome, amostras=12, bloco=1 << 16):
        """(tamanho, MD5 de 12 pedacos de 64 kB espalhados pelo arquivo): dois .m2ts com a mesma assinatura sao o
        mesmo arquivo gravado duas vezes no disco."""
        r = self._rel_clipe(nome)
        tam = self.tamanho_clipe(nome)
        h = hashlib.md5()
        for i in range(amostras):
            pos = 0 if amostras == 1 else (max(0, tam - bloco) * i) // (amostras - 1)
            h.update(self.fonte.ler_trecho(r, pos, bloco))
        return tam, h.hexdigest()

    def canonico(self, nome):
        """O nome do primeiro .m2ts com o mesmo conteudo (ou o proprio nome)."""
        if not hasattr(self, "_canon"):
            self._canon = {}
            pasta = self.rel("BDMV", "STREAM")
            por_tamanho = {}
            for n in self.fonte.listar(pasta):
                base, ext = os.path.splitext(n)
                if ext.lower() in (".m2ts", ".mts"):
                    try:
                        por_tamanho.setdefault(self.tamanho_clipe(base), []).append(base)
                    except OSError:
                        pass
            for tam, nomes in por_tamanho.items():
                if len(nomes) < 2 or tam <= 0:
                    continue
                vistos = {}
                for n in sorted(nomes):
                    try:
                        ass = self._assinatura_conteudo(n)
                    except (OSError, ValueError):
                        continue
                    if ass in vistos and self._iguais(vistos[ass], n, tam):
                        self._canon[n] = vistos[ass]
                    elif ass not in vistos:
                        vistos[ass] = n
        return self._canon.get(nome, nome)

    def _iguais(self, a, b, tam, limite=2 << 30, bloco=8 << 20):
        """Confere byte a byte (ate 2 GB; acima disso as 12 amostras ja bastam: videos diferentes nunca batem)."""
        if tam > limite:
            return True
        ra, rb = self._rel_clipe(a), self._rel_clipe(b)
        pos = 0
        while pos < tam:
            if self.fonte.ler_trecho(ra, pos, bloco) != self.fonte.ler_trecho(rb, pos, bloco):
                return False
            pos += bloco
        return True

    def clipes_ausentes(self, pl, angulo=1):
        return [c for c in dict.fromkeys(pl.clipes(angulo)) if not self.tem_clipe(c)]

    def clipes_picados(self):
        """(Leitura direta da ISO) clipes gravados em pedacos separados: o FFmpeg nao le direto."""
        if not hasattr(self.fonte, "picado"):
            return []
        pasta = self.rel("BDMV", "STREAM")
        return [n for n in self.fonte.listar(pasta) if n.lower().endswith((".m2ts", ".mts"))
                and self.fonte.picado(pasta + "/" + n)]

    def tamanho(self, pl, angulo=1):
        return sum(self.tamanho_clipe(c) for c in dict.fromkeys(pl.clipes(angulo)))

    def fechar(self):
        try:
            self.fonte.fechar()
        finally:
            if self.montagem:
                self.montagem.desmontar()


# ----------------------------------------------------------------- escolha das playlists
@dataclass
class Analise:
    playlist: Playlist
    recomendada: bool = False
    nota: str = ""
    repetida_de: str = ""
    conteudo_novo: int = 0          # ticks que nenhuma playlist recomendada antes dela tinha


def _subtrair(intervalo, cobertos):
    """Quanto de [a, b) fica fora da uniao dos intervalos cobertos."""
    a, b = intervalo
    livre = b - a
    for c, d in cobertos:
        livre -= max(0, min(b, d) - max(a, c))
    return max(0, livre)


def _juntar(lista):
    lista = sorted(lista)
    juntos = []
    for a, b in lista:
        if juntos and a <= juntos[-1][1]:
            juntos[-1] = (juntos[-1][0], max(juntos[-1][1], b))
        else:
            juntos.append((a, b))
    return juntos


def analisar(disco_ou_playlists, minimo_s=30.0, ausentes=None):
    """
    Marca as playlists recomendadas: da mais longa para a mais curta, entra quem traz pelo menos `minimo_s`
    de conteudo que ainda nao estava nas escolhidas (assim o "Assistir tudo" entra e as faixas soltas que
    ja estao nele nao se repetem; extras com conteudo proprio tambem entram). Repetidas e curtas nao entram.
    `ausentes`: funcao playlist -> lista de clipes que faltam (o Disco sabe; nos testes pode faltar).
    """
    canon = lambda n: n                                   # noqa: E731
    if isinstance(disco_ou_playlists, Disco):
        playlists = disco_ou_playlists.playlists
        ausentes = ausentes or disco_ou_playlists.clipes_ausentes
        canon = disco_ou_playlists.canonico
    else:
        playlists = list(disco_ou_playlists)
    minimo = int(minimo_s * TICKS)
    res = {p.nome: Analise(p) for p in playlists}
    vistas = {}
    for p in sorted(playlists, key=lambda x: x.nome):
        a = res[p.nome]
        if not p.itens:
            a.nota = "vazia"
            continue
        ass = tuple((canon(it.clipe), it.entrada, it.saida, tuple(canon(x) for x in it.angulos)) for it in p.itens)
        if ass in vistas:
            a.repetida_de = vistas[ass][0]
            a.nota = "igual à %s" % vistas[ass][0]
            if vistas[ass][1] != p.assinatura():
                a.nota += " (o mesmo vídeo gravado em outro arquivo: %s)" % ", ".join(
                    "%s.m2ts = %s.m2ts" % (it.clipe, canon(it.clipe)) for it in p.itens if canon(it.clipe) != it.clipe)
            continue
        vistas[ass] = (p.nome, p.assinatura())
        falta = ausentes(p) if ausentes else []
        if falta:
            a.nota = "falta o arquivo %s.m2ts" % falta[0]
        elif p.duracao < minimo:
            a.nota = "curta (menu, aviso ou vinheta?)"
    cobertura = {}
    escolhidas = []
    candidatas = [res[p.nome] for p in playlists if not res[p.nome].nota]
    candidatas.sort(key=lambda a: (-a.playlist.duracao, a.playlist.nome))
    for a in candidatas:
        p = a.playlist
        novo = sum(_subtrair((it.entrada, it.saida), cobertura.get(canon(it.clipe), [])) for it in p.itens)
        a.conteudo_novo = novo
        if novo >= min(minimo, p.duracao // 2) and novo > 0:
            a.recomendada = True
            escolhidas.append(p)
            for it in p.itens:
                cobertura[canon(it.clipe)] = _juntar(cobertura.get(canon(it.clipe), []) + [(it.entrada, it.saida)])
        else:
            def sobreposto(e):
                return sum(it.duracao - _subtrair((it.entrada, it.saida), [(x.entrada, x.saida) for x in e.itens
                                                                           if canon(x.clipe) == canon(it.clipe)])
                           for it in p.itens)
            dentro = max(escolhidas, key=sobreposto, default=None)
            a.nota = "já está na %s" % dentro.nome if dentro else "conteúdo repetido"
    if not any(a.recomendada for a in res.values()):         # disco so com coisas curtas: a mais longa
        resto = [a for a in res.values() if a.playlist.itens and not a.repetida_de
                 and not (ausentes and ausentes(a.playlist))]
        if resto:
            max(resto, key=lambda a: (a.playlist.duracao, a.playlist.nome)).recomendada = True
    for a in res.values():
        if a.playlist.angulos > 1:
            extra = "%d ângulos" % a.playlist.angulos
            a.nota = "%s; %s" % (a.nota, extra) if a.nota else extra
    return [res[p.nome] for p in sorted(playlists, key=lambda x: x.nome)]


# ----------------------------------------------------------------- ISO: conferencia e montagem
def md5_esperado(iso):
    """(hash, arquivo .md5) do arquivo .md5 ao lado da ISO, ou (None, None)."""
    iso = Path(iso)
    candidatos = [iso.with_suffix(".md5"), Path(str(iso) + ".md5"), iso.with_suffix(".MD5")]
    try:
        candidatos += sorted(p for p in iso.parent.iterdir() if p.suffix.lower() == ".md5")
    except OSError:
        pass
    vistos = set()
    soltos = []
    for c in candidatos:
        if c in vistos or not c.is_file():
            continue
        vistos.add(c)
        try:
            texto = c.read_text("utf-8", "replace")
        except OSError:
            continue
        linhas = [l for l in texto.splitlines() if re.search(r"\b[0-9a-fA-F]{32}\b", l)]
        for l in linhas:                                   # formato md5sum: "hash *nome.iso"
            if iso.name.lower() in l.lower():
                return re.search(r"\b([0-9a-fA-F]{32})\b", l).group(1).lower(), c
        if len(linhas) == 1 and (c.stem.lower() == iso.stem.lower() or c.name.lower() == iso.name.lower() + ".md5"):
            return re.search(r"\b([0-9a-fA-F]{32})\b", linhas[0]).group(1).lower(), c
        if len(linhas) == 1:
            soltos.append((re.search(r"\b([0-9a-fA-F]{32})\b", linhas[0]).group(1).lower(), c))
    if len(soltos) == 1:
        return soltos[0]
    return None, None


def calcular_md5(caminho, prog=None, cancelar=None, bloco=8 << 20):
    """MD5 do arquivo inteiro. prog(fracao); cancelar: threading.Event."""
    h = hashlib.md5()
    total = max(1, os.path.getsize(caminho))
    lido = 0
    ultimo = 0.0
    with open(caminho, "rb", buffering=0) as f:
        while True:
            if cancelar is not None and cancelar.is_set():
                raise InterruptedError("cancelado")
            b = f.read(bloco)
            if not b:
                break
            h.update(b)
            lido += len(b)
            agora = time.monotonic()
            if prog and agora - ultimo > 0.2:
                ultimo = agora
                prog(lido / total)
    if prog:
        prog(1.0)
    return h.hexdigest()


def _rodar(cmd, timeout=120):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                       creationflags=CRIAR_SEM_JANELA, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def _ps(texto):
    return "'" + str(texto).replace("'", "''") + "'"


class Montagem:
    """
    Plano B quando a ISO nao pode ser lida direto: a ISO aberta como pasta pelo proprio sistema (somente
    leitura). Se ja estava montada, usa sem mexer. desmontar() desfaz so o que foi feito aqui.
    """

    def __init__(self, iso, msg=None):
        self.iso = Path(iso).resolve()
        self.msg = msg or (lambda t: None)
        self.raiz = None
        self.modo = ""
        self.nossa = False
        self._dispositivo = None
        if not self.iso.is_file():
            raise ErroDisco("Arquivo não encontrado: %s" % self.iso)
        erros = []
        tentativas = {"win32": [self._windows], "darwin": [self._macos]}.get(sys.platform, [self._linux])
        for t in tentativas:
            try:
                if t():
                    return
            except Exception as e:                          # tenta o proximo jeito
                erros.append("%s: %s" % (t.__name__.strip("_"), e))
        raise ErroDisco("Não consegui abrir a ISO %s.\n%s\nDica: monte a ISO com dois cliques e abra a "
                        "unidade que aparecer." % (self.iso.name, "\n".join(erros)))

    # --- Windows
    def _windows(self):
        cmd = ("$ErrorActionPreference='Stop'; $p=%s; $i=Get-DiskImage -ImagePath $p; $novo=0;"
               "if(-not $i.Attached){ $i=Mount-DiskImage -ImagePath $p -Access ReadOnly -PassThru; $novo=1 };"
               "$v=$null; for($k=0; $k -lt 60; $k++){ $v=Get-Volume -DiskImage $i -ErrorAction SilentlyContinue;"
               " if($v -and $v.DriveLetter){ break }; Start-Sleep -Milliseconds 250 };"
               "$l=''; if($v){ $l=[string]$v.DriveLetter }; $c=''; if($v){ $c=[string]$v.Path };"
               "Write-Output ('ETERNAL|' + $l + '|' + $novo + '|' + $c)") % _ps(self.iso)
        rc, out, err = _rodar(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               "-Command", cmd], timeout=90)
        linha = next((l for l in out.splitlines() if l.startswith("ETERNAL|")), "")
        if rc != 0 or not linha:
            raise ErroDisco((err or out).strip()[-400:] or "Mount-DiskImage falhou")
        _, letra, novo, caminho = (linha.split("|") + ["", "", ""])[:4]
        self.nossa = novo.strip() == "1"
        self.modo = "windows"
        candidatos = ([letra.strip() + ":\\"] if letra.strip() else []) + ([caminho.strip()] if caminho.strip()
                                                                           else [])
        for c in candidatos:
            raiz = achar_raiz(c, 1)
            if raiz:
                self.raiz = raiz
                self.msg("ISO montada em %s (somente leitura)%s" % (c, "" if self.nossa else " — já estava montada"))
                return True
        self.desmontar()
        raise ErroDisco("a ISO montou, mas não tem pasta BDMV (%s)" % ", ".join(candidatos))

    # --- macOS
    def _macos(self):
        rc, out, err = _rodar(["hdiutil", "attach", "-readonly", "-nobrowse", "-plist", str(self.iso)], 120)
        if rc != 0:
            raise ErroDisco(err.strip() or "hdiutil falhou")
        pontos = re.findall(r"<key>mount-point</key>\s*<string>(.*?)</string>", out)
        self._dispositivo = (re.findall(r"<key>dev-entry</key>\s*<string>(/dev/disk\d+)", out) or [None])[0]
        self.nossa, self.modo = True, "macos"
        for p in pontos:
            raiz = achar_raiz(p, 1)
            if raiz:
                self.raiz = raiz
                self.msg("ISO montada em %s" % p)
                return True
        self.desmontar()
        raise ErroDisco("a ISO montou, mas não tem pasta BDMV")

    # --- Linux (udisks, sem precisar de root)
    def _linux(self):
        if not shutil.which("udisksctl"):
            raise ErroDisco("udisksctl não encontrado")
        rc, out, err = _rodar(["udisksctl", "loop-setup", "-r", "-f", str(self.iso), "--no-user-interaction"])
        m = re.search(r"(/dev/loop\d+)", out)
        if rc != 0 or not m:
            raise ErroDisco((err or out).strip() or "udisksctl loop-setup falhou")
        self._dispositivo, self.nossa, self.modo = m.group(1), True, "linux"
        ponto = None
        for _ in range(20):
            rc, out, err = _rodar(["udisksctl", "mount", "-b", self._dispositivo, "-o", "ro",
                                   "--no-user-interaction"])
            m = re.search(r" at (.+?)\.?\s*$", out.strip())
            if m:
                ponto = m.group(1)
                break
            if "AlreadyMounted" in err:
                m = re.search(r"mounted at [`'\"]?(.+?)[`'\"]?\.?$", err.strip())
                ponto = m.group(1) if m else None
                break
            time.sleep(0.25)
        raiz = achar_raiz(ponto, 1) if ponto else None
        if not raiz:
            self.desmontar()
            raise ErroDisco("não consegui montar %s" % self._dispositivo)
        self.raiz = raiz
        self.msg("ISO montada em %s" % ponto)
        return True

    def desmontar(self):
        try:
            if self.modo == "windows" and self.nossa:
                _rodar(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "Dismount-DiskImage -ImagePath %s | Out-Null" % _ps(self.iso)], 60)
            elif self.modo == "macos" and self._dispositivo:
                _rodar(["hdiutil", "detach", self._dispositivo], 60)
            elif self.modo == "linux" and self._dispositivo:
                _rodar(["udisksctl", "unmount", "-b", self._dispositivo, "--no-user-interaction"])
                _rodar(["udisksctl", "loop-delete", "-b", self._dispositivo, "--no-user-interaction"])
        except Exception:
            pass
        self.modo, self.nossa, self._dispositivo = "", False, None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.desmontar()


def abrir(caminho, msg=None, ler_direto=True):
    """
    Abre uma ISO, uma pasta (com BDMV dentro, em ate 3 niveis) ou uma unidade. Devolve Disco.
    ISO: le direto (sem montar); se nao der (ISO sem UDF, ou .m2ts gravado em pedacos), monta.
    """
    msg = msg or (lambda t: None)
    caminho = Path(caminho)
    nome = caminho.stem
    if caminho.is_file() and caminho.suffix.lower() in (".iso", ".img", ".udf", ".bin"):
        motivo = ""
        if ler_direto:
            fonte = None
            try:
                fonte = FonteISO(caminho)
                d = Disco(fonte, nome)
                picados = d.clipes_picados()
                if not picados:
                    msg("ISO lida direto, sem montar (%s)" % caminho.name)
                    return d
                motivo = "%d vídeo(s) gravados em pedaços na ISO (ex.: %s)" % (len(picados), picados[0])
                d.fonte.fechar()
            except Exception as e:                  # UDF diferente do esperado: monta
                motivo = str(e)
                if fonte is not None:
                    fonte.fechar()
            msg("Não deu para ler a ISO direto (%s); montando..." % motivo)
        m = Montagem(caminho, msg)
        try:
            return Disco(FontePasta(m.raiz), nome, montagem=m)
        except Exception:
            m.desmontar()
            raise
    if caminho.is_file() and caminho.suffix.lower() == ".mpls":
        caminho = caminho.parent
    if not caminho.is_dir():
        raise ErroDisco("Não encontrei %s" % caminho)
    fonte = FontePasta(caminho)
    base = _base_bd(fonte)
    if base is None:
        raise ErroDisco("Não achei um Blu-ray (pasta BDMV com PLAYLIST) em %s" % caminho)
    pasta = fonte._real(base) if base else caminho
    nome = pasta.name if pasta.name and pasta.name.lower() != "bdmv" else ""
    if re.fullmatch(r"[A-Za-z]:\\?", str(pasta)):
        nome = ""                                   # unidade (E:\): o nome vem do titulo do disco
    return Disco(fonte, nome, base=base)


def para_json(pl):
    """Playlist -> dict (para o registro e para os testes)."""
    return {"nome": pl.nome, "duracao": pl.duracao, "itens": [
        {"clipe": it.clipe, "entrada": it.entrada, "saida": it.saida, "conexao": it.conexao,
         "angulos": it.angulos, "faixas": [[f.grupo, f.pid, f.codificacao, f.idioma] for f in it.faixas]}
        for it in pl.itens], "capitulos": pl.capitulos()}


if __name__ == "__main__":
    for a in sys.argv[1:]:
        print(json.dumps(para_json(ler_mpls_arquivo(a)), ensure_ascii=False, indent=1))
