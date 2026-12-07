# SPDX-License-Identifier: MIT
"""
Um gravador minimo de Matroska para os testes (sem depender do mkvmerge): uma faixa de audio PCM e faixas de
legenda (PGS e/ou texto), com o que um MKV do mkvmerge traz e a leitura pelo indice (1.6.10) usa:
  * SeekHead apontando Info, Tracks, Tags e Cues (o indice e as tags ficam no FIM, como no mkvmerge);
  * Cues com a posicao de CADA bloco de legenda (CueClusterPosition + CueRelativePosition);
  * tags de estatistica com NUMBER_OF_FRAMES de cada faixa;
  * opcional: compressao zlib ou "header stripping" no conteudo da legenda, um bloco faltando no indice, sem tags,
    o arquivo comecando depois do zero.
"""
import struct
import zlib


def _id(v):
    n = 1 if v < 0x100 else 2 if v < 0x10000 else 3 if v < 0x1000000 else 4
    return v.to_bytes(n, "big")


def _tam(n, largura=None):
    if largura is None:
        largura = 1
        while n >= (1 << (7 * largura)) - 1:
            largura += 1
    return ((1 << (7 * largura)) | n).to_bytes(largura, "big")


def el(i, dados, largura=None):
    return _id(i) + _tam(len(dados), largura) + dados


def uint(i, v):
    n = max(1, (v.bit_length() + 7) // 8)
    return el(i, v.to_bytes(n, "big"))


def texto(i, s):
    return el(i, s.encode("utf-8"))


def flutuante(i, v):
    return el(i, struct.pack(">d", v))


def pgs_em_blocos(sup):
    """Os conjuntos de um .sup como blocos do Matroska: [(pts em ms, segmentos sem o cabecalho "PG")]."""
    blocos, atual, i = [], None, 0
    while i + 13 <= len(sup):
        pts, _dts, tipo, tam = struct.unpack(">IIBH", sup[i + 2:i + 13])
        seg = sup[i + 10:i + 13 + tam]
        if tipo == 0x16:
            atual = [int(round(pts / 90.0)), b""]
            blocos.append(atual)
        atual[1] += seg
        i += 13 + tam
    return [(t, d) for t, d in blocos]


def gravar(caminho, legendas, dur_s=60.0, inicio_ms=0, tags=True, falta_no_indice=None, sr=8000):
    """
    legendas: [{"codec": "S_HDMV/PGS"|"S_TEXT/UTF8", "blocos": [(ms, dados, duracao_ms ou None)],
                "compressao": None|"zlib"|("cabecalho", bytes), "idioma": "eng"}]
    falta_no_indice: (k_faixa, k_bloco) cujo indice nao e gravado. A faixa 1 e o audio (PCM 16 bits mono).
    """
    escala = 1000000
    faixas = [{"num": 1, "uid": 1001, "tipo": 2, "codec": "A_PCM/INT/LIT"}]
    for k, lg in enumerate(legendas):
        faixas.append({"num": 2 + k, "uid": 2001 + k, "tipo": 0x11, "codec": lg["codec"], "lg": lg})
    # o que vai em cada cluster (1 s cada): audio + legendas daquele segundo
    eventos = []
    amostras = bytes(int(sr * 0.25) * 2)                  # silencio de 250 ms por bloco
    t = inicio_ms
    while t < inicio_ms + dur_s * 1000:
        eventos.append((t, 1, amostras, None, None))
        t += 250
    for k, fx in enumerate(faixas[1:]):
        for j, (ms, dados, dur) in enumerate(fx["lg"]["blocos"]):
            comp = fx["lg"].get("compressao")
            if comp == "zlib":
                dados = zlib.compress(dados)
            elif comp:
                assert dados.startswith(comp[1])
                dados = dados[len(comp[1]):]
            eventos.append((ms + inicio_ms, fx["num"], dados, dur, (k, j)))
    eventos.sort(key=lambda e: (e[0], e[1]))
    contagem = {fx["num"]: 0 for fx in faixas}
    # ---- cabecalhos (tamanhos fixos para as posicoes nao mudarem)
    ebml = el(0x1A45DFA3, uint(0x4286, 1) + uint(0x42F7, 1) + uint(0x42F2, 4) + uint(0x42F3, 8) +
              texto(0x4282, "matroska") + uint(0x4287, 4) + uint(0x4285, 2))
    info = el(0x1549A966, uint(0x2AD7B1, escala) + texto(0x4D80, "teste") + texto(0x5741, "teste") +
              flutuante(0x4489, dur_s * 1000.0))
    entradas = b""
    for fx in faixas:
        corpo = uint(0xD7, fx["num"]) + uint(0x73C5, fx["uid"]) + uint(0x83, fx["tipo"]) + texto(0x86, fx["codec"])
        if fx["tipo"] == 2:
            corpo += el(0xE1, flutuante(0xB5, float(sr)) + uint(0x9F, 1) + uint(0x6264, 16))
        else:
            corpo += texto(0x22B59C, fx["lg"].get("idioma", "eng"))
            comp = fx["lg"].get("compressao")
            if comp == "zlib":
                corpo += el(0x6D80, el(0x6240, uint(0x5032, 1) + el(0x5034, uint(0x4254, 0))))
            elif comp:
                corpo += el(0x6D80, el(0x6240, uint(0x5032, 1) + el(0x5034, uint(0x4254, 3) +
                                                                       el(0x4255, comp[1]))))
        entradas += el(0xAE, corpo)
    tracks = el(0x1654AE6B, entradas)
    # SeekHead com posicoes de 8 bytes (preenchidas depois)
    def seekhead(pos):
        return el(0x114D9B74, b"".join(el(0x4DBB, el(0x53AB, _id(alvo)) + el(0x53AC, p.to_bytes(8, "big")))
                                       for alvo, p in pos), largura=2)
    alvos = [0x1549A966, 0x1654AE6B, 0x1254C367, 0x1C53BB6B]
    sh = seekhead([(a, 0) for a in alvos])
    pos_info = len(sh)
    pos_tracks = pos_info + len(info)
    corpo = bytearray(sh + info + tracks)
    # ---- clusters
    cues = []
    i = 0
    while i < len(eventos):
        t0 = eventos[i][0] // 1000 * 1000
        j = i
        while j < len(eventos) and eventos[j][0] < t0 + 1000:
            j += 1
        pos_cluster = len(corpo)
        filhos = bytearray(uint(0xE7, t0))
        for tempo, num, dados, dur, ref in eventos[i:j]:
            rel = len(filhos)
            cab = _tam(num) + struct.pack(">hB", tempo - t0, 0x80)
            if dur is None:
                filhos += el(0xA3, cab + dados)
            else:
                filhos += el(0xA0, el(0xA1, cab[:-1] + b"\x00" + dados) + uint(0x9B, dur))
            contagem[num] += 1
            if num != 1 and ref != falta_no_indice:
                cues.append((tempo, num, pos_cluster, rel))
        corpo += el(0x1F43B675, bytes(filhos), largura=8)
        i = j
    pos_cues = len(corpo)
    corpo += el(0x1C53BB6B, b"".join(
        el(0xBB, uint(0xB3, t) + el(0xB7, uint(0xF7, n) + uint(0xF1, cl) + uint(0xF0, rel)))
        for t, n, cl, rel in sorted(cues)))
    pos_tags = len(corpo)
    if tags:
        corpo += el(0x1254C367, b"".join(
            el(0x7373, el(0x63C0, uint(0x63C5, fx["uid"])) +
               el(0x67C8, texto(0x45A3, "NUMBER_OF_FRAMES") + texto(0x4487, str(contagem[fx["num"]]))))
            for fx in faixas))
    else:
        corpo += el(0x1254C367, b"")
    corpo[:len(sh)] = seekhead(list(zip(alvos, [pos_info, pos_tracks, pos_tags, pos_cues])))
    with open(caminho, "wb") as f:
        f.write(ebml + el(0x18538067, bytes(corpo), largura=8))
    return contagem
