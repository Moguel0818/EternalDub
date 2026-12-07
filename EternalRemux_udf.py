# SPDX-License-Identifier: MIT
# EternalRemux - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalRemux_udf.py - le uma ISO de Blu-ray direto, sem montar e sem extrair (so leitura, nada e escrito).

Blu-ray usa o sistema de arquivos UDF 2.50 (com "particao de metadados"), que o 7-Zip muitas vezes nao abre
("Unsupported feature"). Aqui o UDF e lido pelos descritores do padrao ECMA-167 / OSTA UDF:
  ancora (setor 256) -> sequencia de volume (particao, volume logico, mapas de particao)
  -> arquivo de metadados (UDF 2.50) -> conjunto de arquivos -> diretorios -> entradas de arquivo -> extensoes.

Cada arquivo vira uma lista de trechos (inicio, tamanho) em bytes DENTRO da ISO. Um .m2ts gravado num trecho
continuo (o normal) e lido pelo FFmpeg direto da ISO com o protocolo "subfile" (em pedacos de ate 1 GiB juntados
pelo protocolo "concat": veja PEDACO_MAX) — os bytes sao exatamente os mesmos que o Windows mostraria montando a ISO. Se algum arquivo estiver picado em pedacos separados, quem usa
este modulo cai para montar a ISO.
"""
import re
import struct
from pathlib import PurePosixPath

VERSAO_UDF = "1.1.3"
SETOR = 2048

# O protocolo subfile do FFmpeg 8.0 a 9.0.x erra a conta ao pular (seek) dentro de um trecho maior que 2 GiB:
# ele limita a posicao com av_clip, que e de 32 bits. Resultado: o FFmpeg le do lugar errado sem avisar (perde o
# comeco do clipe, ou as buscas nunca acham o horario). Trechos maiores que PEDACO_MAX vao em pedacos menores,
# juntados pelo protocolo concat do proprio FFmpeg (que soma os pedacos com contas de 64 bits).
PEDACO_MAX = 1 << 30
_SUBFILE = re.compile(r"^subfile,,start,(\d+),end,(\d+),,:(.*)$", re.S)


class ErroUDF(ValueError):
    pass


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def _tag_ok(b):
    if len(b) < 16:
        return False
    soma = (sum(b[0:4]) + sum(b[5:16])) & 0xFF
    return soma == b[4]


def _nome(b):
    """d-string/identificador OSTA: 1o byte 8 = latin-1, 16 = UTF-16 big endian."""
    if not b:
        return ""
    if b[0] == 8:
        return b[1:].decode("latin-1")
    if b[0] == 16:
        return b[1:len(b) - ((len(b) - 1) % 2)].decode("utf-16-be", "replace")
    return b[1:].decode("latin-1", "replace")


class Arquivo:
    __slots__ = ("nome", "diretorio", "tamanho", "trechos", "dados", "_icb")

    def __init__(self, nome, diretorio, icb):
        self.nome, self.diretorio, self._icb = nome, diretorio, icb
        self.tamanho, self.trechos, self.dados = 0, None, None

    def __repr__(self):
        return "<%s %s %d>" % ("dir" if self.diretorio else "arq", self.nome, self.tamanho)


class ISO:
    """
    ISO UDF aberta para leitura.
        iso = ISO("disco.iso")
        iso.listar("BDMV/PLAYLIST") -> ["00000.mpls", ...]
        iso.ler("BDMV/PLAYLIST/00000.mpls") -> bytes
        iso.trechos("BDMV/STREAM/00001.m2ts") -> [(inicio_em_bytes, tamanho), ...] (contiguos ja juntados)
    Nomes sem diferenca de maiusculas (como no Windows).
    """

    def __init__(self, caminho):
        self.caminho = str(caminho)
        self.f = open(self.caminho, "rb")
        try:
            self.tamanho_iso = self.f.seek(0, 2)
            self._abrir()
        except Exception:
            self.f.close()
            raise

    # ------------------------------------------------- leitura crua
    def _ler(self, pos, n):
        self.f.seek(pos)
        b = self.f.read(n)
        if len(b) < n:
            raise ErroUDF("a ISO acaba antes do esperado (posição %d)" % pos)
        return b

    def _setor(self, lba, n=1):
        return self._ler(lba * SETOR, n * SETOR)

    def _descritor(self, lba, tipos):
        b = self._setor(lba)
        if not _tag_ok(b) or _u16(b, 0) not in tipos:
            raise ErroUDF("descritor UDF inválido no setor %d" % lba)
        return b

    # ------------------------------------------------- volume
    def _abrir(self):
        ancora = None
        for lba in (256, self.tamanho_iso // SETOR - 256, self.tamanho_iso // SETOR - 1):
            try:
                ancora = self._descritor(lba, (2,))
                break
            except (ErroUDF, OSError):
                continue
        if ancora is None:
            raise ErroUDF("não é uma ISO UDF (sem âncora no setor 256)")
        tam_vds, loc_vds = _u32(ancora, 16), _u32(ancora, 20)
        self.particoes = {}             # numero -> setor inicial
        lvd = None
        for i in range(max(1, tam_vds // SETOR)):
            b = self._setor(loc_vds + i)
            if not _tag_ok(b):
                continue
            t = _u16(b, 0)
            if t == 5:                  # descritor de particao
                self.particoes[_u16(b, 22)] = _u32(b, 188)
            elif t == 6:                # descritor do volume logico
                lvd = b
            elif t == 8:                # fim da sequencia
                break
        if lvd is None or not self.particoes:
            raise ErroUDF("ISO sem volume lógico UDF")
        if _u32(lvd, 212) != SETOR:
            raise ErroUDF("bloco UDF de %d bytes (esperado 2048)" % _u32(lvd, 212))
        fsd_lbn, fsd_ref = _u32(lvd, 252), _u16(lvd, 256)
        n_mapas = _u32(lvd, 268)
        pos = 440
        self.mapas = []                 # por referencia: ("fisica", numero) ou ("metadados", numero, extensoes)
        metadados = []
        for _ in range(n_mapas):
            tipo, tam = lvd[pos], lvd[pos + 1]
            if tipo == 1:
                self.mapas.append(["fisica", _u16(lvd, pos + 4)])
            elif tipo == 2:
                ident = lvd[pos + 5:pos + 28].rstrip(b"\0").decode("latin-1", "replace")
                num = _u16(lvd, pos + 38)
                if "Metadata" in ident:
                    m = ["metadados", num, None, _u32(lvd, pos + 40), _u32(lvd, pos + 44)]
                    self.mapas.append(m)
                    metadados.append(m)
                else:                   # particao "sparable"/virtual: os dados estao na particao fisica
                    self.mapas.append(["fisica", num])
            else:
                raise ErroUDF("mapa de partição UDF desconhecido (tipo %d)" % tipo)
            pos += tam
        for m in metadados:            # arquivo de metadados (ou o espelho, se o principal estiver ruim)
            for loc in (m[3], m[4]):
                try:
                    fe = self._descritor(self.particoes[m[1]] + loc, (261, 266))
                    tam, ext, _ = self._extensoes(fe, ("fisica", m[1]))
                    m[2] = ext
                    break
                except (ErroUDF, KeyError):
                    continue
            if m[2] is None:
                raise ErroUDF("arquivo de metadados UDF ilegível")
        fsd = self._descritor_logico(fsd_lbn, fsd_ref, (256,))
        raiz_lbn, raiz_ref = _u32(fsd, 404), _u16(fsd, 408)
        self.raiz = Arquivo("", True, (raiz_lbn, raiz_ref))
        self._carregar(self.raiz)
        self._filhos = {}

    def _setor_fisico(self, lbn, ref):
        mapa = self.mapas[ref]
        if mapa[0] == "fisica":
            return self.particoes[mapa[1]] + lbn
        pos = lbn * SETOR                       # dentro do arquivo de metadados
        for ini, tam in mapa[2]:
            if pos < tam:
                return (ini + pos) // SETOR
            pos -= tam
        raise ErroUDF("bloco %d fora do arquivo de metadados" % lbn)

    def _descritor_logico(self, lbn, ref, tipos):
        return self._descritor(self._setor_fisico(lbn, ref), tipos)

    # ------------------------------------------------- arquivos
    def _extensoes(self, fe, ref):
        """
        Entrada de arquivo (FE 261 ou EFE 266) -> (tamanho, [(inicio_em_bytes, tamanho)], dados_embutidos).
        ref: referencia de particao da propria entrada (para os short_ad).
        """
        tipo = _u16(fe, 0)
        tamanho = _u64(fe, 56)
        if tipo == 261:
            l_ea, l_ad, base = _u32(fe, 168), _u32(fe, 172), 176
        else:
            l_ea, l_ad, base = _u32(fe, 208), _u32(fe, 212), 216
        forma = _u16(fe, 34) & 7
        ad = fe[base + l_ea: base + l_ea + l_ad]
        if forma == 3:                          # dados dentro da propria entrada
            return tamanho, [], bytes(ad[:tamanho])
        extensoes = []
        ref_mapa = ref if isinstance(ref, int) else None
        pendentes = [(ad, ref_mapa)]
        limite = 10000
        while pendentes and limite:
            limite -= 1
            bloco, rf = pendentes.pop(0)
            passo = {0: 8, 1: 16, 2: 20}.get(forma)
            if passo is None:
                raise ErroUDF("forma de alocação UDF desconhecida (%d)" % forma)
            for o in range(0, len(bloco) - passo + 1, passo):
                bruto = _u32(bloco, o)
                tam, tipo_ext = bruto & 0x3FFFFFFF, bruto >> 30
                if tam == 0:
                    break
                if forma == 0:
                    lbn, r = _u32(bloco, o + 4), rf
                elif forma == 1:
                    lbn, r = _u32(bloco, o + 4), _u16(bloco, o + 8)
                else:
                    lbn, r = _u32(bloco, o + 12), _u16(bloco, o + 16)
                if tipo_ext == 3:               # continua em outro bloco de descritores
                    cont = self._setor(self._fisico(lbn, r, ref))
                    pendentes.append((cont[24:24 + _u32(cont, 20)], r))
                    continue
                if tipo_ext in (1, 2):          # reservado sem dados gravados: vira zeros
                    extensoes.append((None, tam))
                    continue
                extensoes.append((self._fisico(lbn, r, ref) * SETOR, tam))
        # junta trechos continuos; corta no tamanho do arquivo
        juntos, resta = [], tamanho
        for ini, tam in extensoes:
            if resta <= 0:
                break
            tam = min(tam, resta)
            resta -= tam
            if juntos and ini is not None and juntos[-1][0] is not None and juntos[-1][0] + juntos[-1][1] == ini:
                juntos[-1] = (juntos[-1][0], juntos[-1][1] + tam)
            else:
                juntos.append((ini, tam))
        return tamanho, juntos, None

    def _fisico(self, lbn, r, ref):
        if r is None:                           # short_ad: mesma particao da entrada
            if isinstance(ref, tuple):          # ("fisica", numero da particao)
                return self.particoes[ref[1]] + lbn
            r = ref
        return self._setor_fisico(lbn, r)

    def _carregar(self, arq):
        lbn, ref = arq._icb
        fe = self._descritor_logico(lbn, ref, (261, 266))
        arq.tamanho, arq.trechos, arq.dados = self._extensoes(fe, ref)

    def _conteudo(self, arq, limite=64 << 20):
        if arq.dados is not None:
            return arq.dados
        if arq.tamanho > limite:
            raise ErroUDF("arquivo grande demais para ler inteiro: %s" % arq.nome)
        partes = []
        for ini, tam in arq.trechos:
            partes.append(b"\0" * tam if ini is None else self._ler(ini, tam))
        return b"".join(partes)

    def _listar_dir(self, d):
        if id(d) in self._filhos:
            return self._filhos[id(d)]
        dados = self._conteudo(d)
        itens = {}
        o = 0
        while o + 38 <= len(dados):
            if _u16(dados, o) != 257:
                break
            carac, l_fi = dados[o + 18], dados[o + 19]
            lbn, ref = _u32(dados, o + 24), _u16(dados, o + 28)
            l_iu = _u16(dados, o + 36)
            nome = _nome(dados[o + 38 + l_iu: o + 38 + l_iu + l_fi])
            o += (38 + l_iu + l_fi + 3) & ~3
            if carac & 0x08 or carac & 0x04:   # pai ("..") ou apagado
                continue
            a = Arquivo(nome, bool(carac & 0x02), (lbn, ref))
            itens[nome.lower()] = a
        self._filhos[id(d)] = itens
        return itens

    def _achar(self, caminho):
        atual = self.raiz
        for parte in PurePosixPath(str(caminho).replace("\\", "/")).parts:
            if parte in ("/", ""):
                continue
            if not atual.diretorio:
                return None
            filho = self._listar_dir(atual).get(parte.lower())
            if filho is None:
                return None
            if filho.trechos is None and filho.dados is None:
                self._carregar(filho)
            atual = filho
        return atual

    # ------------------------------------------------- uso
    def existe(self, caminho):
        return self._achar(caminho) is not None

    def eh_pasta(self, caminho):
        a = self._achar(caminho)
        return bool(a and a.diretorio)

    def listar(self, caminho=""):
        a = self._achar(caminho)
        if not a or not a.diretorio:
            return []
        return sorted(x.nome for x in self._listar_dir(a).values())

    def ler(self, caminho, limite=64 << 20):
        a = self._achar(caminho)
        if not a or a.diretorio:
            raise FileNotFoundError(caminho)
        return self._conteudo(a, limite)

    def ler_trecho(self, caminho, pos, n):
        """Bytes [pos, pos+n) de um arquivo de dentro da ISO."""
        a = self._achar(caminho)
        if not a or a.diretorio:
            raise FileNotFoundError(caminho)
        if a.dados is not None:
            return a.dados[pos:pos + n]
        partes, base = [], 0
        for ini, tam in a.trechos:
            if n <= 0:
                break
            if pos < base + tam:
                desl = max(0, pos - base)
                quanto = min(tam - desl, n)
                partes.append(b"\0" * quanto if ini is None else self._ler(ini + desl, quanto))
                pos += quanto
                n -= quanto
            base += tam
        return b"".join(partes)

    def tamanho(self, caminho):
        a = self._achar(caminho)
        if not a:
            raise FileNotFoundError(caminho)
        return a.tamanho

    def trechos(self, caminho):
        a = self._achar(caminho)
        if not a or a.diretorio:
            raise FileNotFoundError(caminho)
        if a.dados is not None:
            return None                         # dados embutidos (arquivo minusculo)
        return list(a.trechos)

    def nome_real(self, caminho):
        """Caminho com as maiusculas como estao gravadas na ISO."""
        atual, partes = self.raiz, []
        for parte in PurePosixPath(str(caminho).replace("\\", "/")).parts:
            filho = self._listar_dir(atual).get(parte.lower())
            if filho is None:
                return None
            partes.append(filho.nome)
            atual = filho
        return "/".join(partes)

    def fechar(self):
        try:
            self.f.close()
        except Exception:
            pass


def url_trecho(caminho, ini, fim):
    """
    URL para o FFmpeg ler os bytes [ini, fim) de um arquivo (a ISO, ou um .m2ts), pelo protocolo subfile.
    Mais que PEDACO_MAX: varios subfile seguidos dentro de um concat (veja PEDACO_MAX). Para o FFmpeg e um
    arquivo so, com as posicoes contadas do comeco do trecho.
    """
    base = str(caminho).replace("\\", "/")
    if fim <= ini:
        raise ValueError("trecho vazio: %d a %d" % (ini, fim))
    if fim - ini <= PEDACO_MAX or "|" in base:
        return "subfile,,start,%d,end,%d,,:%s" % (ini, fim, base)
    pedacos = []
    while ini < fim:
        b = min(fim, ini + PEDACO_MAX)
        pedacos.append("subfile,,start,%d,end,%d,,:%s" % (ini, b, base))
        ini = b
    return "concat:" + "|".join(pedacos)


def trecho_da_url(url):
    """(caminho, ini, fim) de uma URL feita por url_trecho, ou None se for um caminho comum."""
    url = str(url)
    partes = url[len("concat:"):].split("|") if url.startswith("concat:") else [url]
    ms = [_SUBFILE.match(p) for p in partes]
    if not all(ms):
        return None
    for a, b in zip(ms, ms[1:]):
        if a.group(3) != b.group(3) or a.group(2) != b.group(1):
            return None                      # pedacos que nao sao um trecho continuo do mesmo arquivo
    return ms[0].group(3), int(ms[0].group(1)), int(ms[-1].group(2))


def url_ffmpeg(iso_caminho, trechos):
    """URL para o FFmpeg ler um arquivo de dentro da ISO (um trecho continuo), ou None."""
    if not trechos or len(trechos) != 1 or trechos[0][0] is None:
        return None
    ini, tam = trechos[0]
    return url_trecho(iso_caminho, ini, ini + tam)
