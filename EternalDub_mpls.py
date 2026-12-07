# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_mpls.py - BLU-RAY: abrir uma versao do disco (playlist) como o filme. 1.6.6; refeito na 1.6.7.

Um Blu-ray guarda o filme em pedacos (BDMV/STREAM/*.m2ts) e cada versao (cinema, do diretor, estendida) e uma
PLAYLIST (BDMV/PLAYLIST/*.mpls): a lista de pedacos, com o ponto de entrada e de saida de cada um, as faixas e os
capitulos. Duas versoes no mesmo disco usam os mesmos pedacos em ordens diferentes.

1.6.7: o trabalho de verdade e feito pelo motor do EternalRemux (EternalRemux_bd.py, EternalRemux_udf.py,
EternalRemux_core.py, da mesma familia, com os arquivos sem nenhuma mudanca; 1.7.0: o motor 1.1.3, que ja le os dois
formatos do `streamhash` - a ponte nao troca mais nenhuma funcao dele), que ja foi usado nos discos do autor:
  * abre uma PASTA de Blu-ray, uma UNIDADE ou uma ISO direto, sem montar nem extrair (leitor UDF proprio; se nao der,
    monta a ISO somente leitura e desmonta no fim);
  * le todas as playlists e recomenda as que tem conteudo proprio (as repetidas e as curtas, como menus e avisos,
    ficam marcadas), com a copia de BACKUP quando uma playlist esta estragada;
  * junta os pedacos SEM RECODIFICAR, cortando no quadro-chave quando a playlist usa so parte de um pedaco, com os
    horarios do disco (emendas perfeitas continuam perfeitas), os idiomas e a ordem das faixas do disco e os
    capitulos. O LPCM do disco (que o MKV nao aceita como esta) vira FLAC com as mesmas amostras; o Dolby TrueHD
    vai com o nucleo AC-3 como faixa separada; legendas PGS passam byte a byte;
  * CONFERE o MKV com o disco, faixa a faixa (video decodificado quadro a quadro, PCM amostra a amostra, o resto
    byte a byte). So recebe o nome final se passar; senao fica "_NAO_CONFERIDO".
A 1.6.6 juntava com um concat simples: um disco com LPCM (comum em shows e coletaneas de videoclipes) falhava, o
TrueHD virava duas faixas sem aviso, a segunda camada do Dolby Vision entrava como outro video, e os tempos de um
pedaco usado pela metade podiam trazer quadros a mais.

Aqui ficam so a ponte com a janela: abrir, listar as playlists, sugerir o nome do arquivo e gerar o MKV.
"""
import os
import re
from pathlib import Path

import detectar_atraso as da
import EternalRemux_bd as bd
import EternalRemux_core as rx

try:
    from EternalDub_i18n import N_, tr
except ImportError:                                          # pragma: no cover
    def tr(t):
        return t

    def N_(t):
        return t

VERSAO_MPLS = "1.7.0"
EXT_DISCO = (".iso", ".img", ".mpls")
MINIMO_S = 30.0                    # playlist mais curta que isto (menu, aviso, vinheta) nao e recomendada


class ErroBluRay(RuntimeError):
    """Problema para abrir ou juntar o disco, com uma mensagem para a pessoa."""


# ----------------------------------------------------------------- o que o motor escreve, na lingua da janela
# O EternalRemux escreve em portugues. Cada modelo abaixo (N_) e uma chave de traducao; os pedacos variaveis (nomes
# de arquivo, tempos, codecs) passam como estao. Os grupos marcados em `de_novo` sao traduzidos tambem (um aviso
# dentro de "aviso: %s"). O que nao casar com nenhum modelo aparece como o motor escreveu.
_MODELOS = [
    # mensagens do andamento
    (r"ISO lida direto, sem montar \((.+)\)", N_("ISO lida direto, sem montar (%s)"), ()),
    (r"Não deu para ler a ISO direto \((.+)\); montando\.\.\.", N_("Não deu para ler a ISO direto (%s); montando..."),
     (0,)),
    (r"ISO montada em (.+) \(somente leitura\) — já estava montada",
     N_("ISO montada em %s (somente leitura; ela já estava montada)"), ()),
    (r"ISO montada em (.+) \(somente leitura\)", N_("ISO montada em %s (somente leitura)"), ()),
    (r"ISO montada em (.+)", N_("ISO montada em %s"), ()),
    (r"Lendo (.+) do começo ao fim para achar os quadros-chave \(uma vez só, (.+)\)\.\.\.",
     N_("Lendo %s do começo ao fim para achar os quadros-chave (uma vez só, %s)..."), ()),
    (r"Lendo (.+) do começo ao fim para achar os quadros-chave \(uma vez só\)\.\.\.",
     N_("Lendo %s do começo ao fim para achar os quadros-chave (uma vez só)..."), ()),
    (r"(.+): (\d+) pacotes lidos em (\d+) s", N_("%s: %s pacotes lidos em %s s"), ()),
    (r"Lendo as faixas de (.+)\.\.\.", N_("Lendo as faixas de %s..."), ()),
    (r"Montando (.+) \((.+), (.+)\)\.\.\.", N_("Montando %s (%s, %s)..."), ()),
    (None, N_("Conferindo: lendo o disco de novo (vídeo decodificado quadro a quadro)..."), ()),
    (None, N_("Conferindo: lendo o MKV..."), ()),
    (r"Pronto: (.+)", N_("Pronto: %s"), ()),
    (r"Terminou com problemas: (.+)", N_("Terminou com problemas: %s"), ()),
    (r"Cancelado durante a conferência: (.+) ficou com _NAO_CONFERIDO no nome\.",
     N_("Cancelado durante a conferência: %s ficou com _NAO_CONFERIDO no nome."), ()),
    (r"aviso: (.+)", N_("aviso: %s"), (0,)),
    (r"PROBLEMA: (.+)", N_("PROBLEMA: %s"), (0,)),
    # avisos (o que o MKV leva diferente do disco, e por que)
    (r"LPCM de (\d+) bits ficou em PCM \(o FLAC guardaria em outro tamanho de amostra\)",
     N_("LPCM de %s bits ficou em PCM (o FLAC guardaria em outro tamanho de amostra)"), ()),
    (r"a playlist lista (.+) \(PID (0x[0-9A-F]+)\), mas o \.m2ts não tem essa faixa",
     N_("a playlist lista %s (PID %s), mas o .m2ts não tem essa faixa"), ()),
    (None, N_("camada extra do Dolby Vision (PID 0x1015) ficou de fora: o MKV leva a camada principal (HDR10)"), ()),
    (None, N_("segunda vista do 3D (PID 0x1012) ficou de fora: o MKV sai em 2D"), ()),
    (r"faixa (.+) PID (0x[0-9A-F]+) não está na playlist: ficou de fora",
     N_("faixa %s PID %s não está na playlist: ficou de fora"), ()),
    (r"(.+)\.m2ts: a playlist começa ([\d.]+) s depois do início do clipe \(lido a partir do quadro-chave desse ponto\)",
     N_("%s.m2ts: a playlist começa %s s depois do início do clipe (lido a partir do quadro-chave desse ponto)"), ()),
    (r"(.+)\.m2ts: a playlist começa no meio do clipe e não achei o quadro-chave; cortado por tempo",
     N_("%s.m2ts: a playlist começa no meio do clipe e não achei o quadro-chave; cortado por tempo"), ()),
    (r"(.+)\.m2ts: a playlist termina no meio do clipe; cortado no ponto OUT",
     N_("%s.m2ts: a playlist termina no meio do clipe; cortado no ponto OUT"), ()),
    (r"(.+)\.m2ts: a playlist termina antes do fim do clipe \(cortado ([\d.]+) s depois do ponto OUT, para não "
     r"perder áudio\)",
     N_("%s.m2ts: a playlist termina antes do fim do clipe (cortado %s s depois do ponto OUT, para não perder áudio)"),
     ()),
    (r"playlist com (\d+) ângulos: usando o ângulo (\d+)", N_("playlist com %s ângulos: usando o ângulo %s"), ()),
    (None, N_("os clipes têm as faixas em ordens diferentes: casando pelo PID"), ()),
    (r"os cortes no meio de clipes deixaram ([\d.]+) s a mais no total \(nada do disco foi perdido\)",
     N_("os cortes no meio de clipes deixaram %s s a mais no total (nada do disco foi perdido)"), ()),
    (None, N_("o vídeo do disco não começa num quadro-chave: os primeiros quadros podem aparecer quebrados no "
              "player (estão assim no disco)"), ()),
    # erros
    (r"(.+\.mpls) estava com problema; usei a cópia de BACKUP \((.+)\)",
     N_("%s estava com problema; usei a cópia de BACKUP (%s)"), (1,)),
    (r"(.+\.mpls): não é uma playlist de Blu-ray \(MPLS\)", N_("%s: não é uma playlist de Blu-ray (MPLS)"), ()),
    (r"(.+\.mpls): endereço da lista inválido", N_("%s: endereço da lista inválido"), ()),
    (r"(.+\.mpls): item (\d+) com fim antes do começo", N_("%s: item %s com fim antes do começo"), ()),
    (r"(.+\.mpls): arquivo cortado ou corrompido \(posição (\d+), tamanho (\d+)\)",
     N_("%s: arquivo cortado ou corrompido (posição %s, tamanho %s)"), ()),
    (r"Não achei um Blu-ray \(pasta BDMV com PLAYLIST\) em (.+)", N_("Não achei um Blu-ray (pasta BDMV com PLAYLIST) em %s"),
     ()),
    (r"Não achei a pasta BDMV em (.+)", N_("Não achei a pasta BDMV em %s"), ()),
    (r"Arquivo não encontrado: (.+)", N_("Arquivo não encontrado: %s"), ()),
    (r"Não encontrei (.+)", N_("Não encontrei %s"), ()),
    (r"Nenhuma faixa de vídeo, áudio ou legenda que dê para ler em (.+)\.m2ts\. Se a ISO foi copiada de um disco "
     r"comprado sem tirar a proteção \(AACS\), os vídeos estão criptografados e nenhum programa consegue ler assim\.",
     N_("Nenhuma faixa de vídeo, áudio ou legenda que dê para ler em %s.m2ts. Se a ISO foi copiada de um disco "
        "comprado sem tirar a proteção (AACS), os vídeos estão criptografados e nenhum programa consegue ler assim."),
     ()),
    (r"Pouco espaço em (.+): precisa de uns ([\d.]+) GB, tem ([\d.]+) GB livres\.",
     N_("Pouco espaço em %s: precisa de uns %s GB, tem %s GB livres."), ()),
    (r"ERRO em (.+?): (.+)", N_("ERRO em %s: %s"), (1,)),
    (r"(\S+\.(?:mpls|m2ts)): (.+)", N_("%s: %s"), (1,)),
]
_MODELOS = [(re.compile((p if p is not None else re.escape(m)) + r"$", re.S), m, d) for p, m, d in _MODELOS]
# a conferencia: "OK  video h264 [und] PID 0x1011 — quadros: idênticos" (1.7.0: o motor 1.1.3 diz "não deu para
# conferir" quando o FFmpeg nao devolve o MD5 de um lado, em vez de "DIFERENTES (None / None)"; o LPCM que vira FLAC
# diz "amostras: idênticas")
_SEM_MD5 = "não deu para conferir: o FFmpeg não devolveu o MD5 %s (veja a versão do FFmpeg no registro)"
_CONFERE = re.compile(r"(OK |ERRO) (vídeo|áudio|legenda) (.+) — (quadros|amostras|bytes): (idênticos|idênticas|"
                      r"DIFERENTES|" + re.escape(_SEM_MD5).replace("%s", "(?:de nenhum dos dois lados|do disco|do MKV)")
                      + r")(.*)$", re.S)
_PALAVRAS = {"vídeo": N_("vídeo"), "áudio": N_("áudio"), "legenda": N_("legenda"), "quadros": N_("quadros"),
             "amostras": N_("amostras"), "bytes": N_("bytes"), "idênticos": N_("idênticos"),
             "idênticas": N_("idênticas"), "DIFERENTES": N_("DIFERENTES"), "ERRO": N_("ERRO"),
             _SEM_MD5 % "de nenhum dos dois lados": N_("não deu para conferir: o FFmpeg não devolveu o MD5 de nenhum "
                                                       "dos dois lados (veja a versão do FFmpeg no registro)"),
             _SEM_MD5 % "do disco": N_("não deu para conferir: o FFmpeg não devolveu o MD5 do disco (veja a versão "
                                       "do FFmpeg no registro)"),
             _SEM_MD5 % "do MKV": N_("não deu para conferir: o FFmpeg não devolveu o MD5 do MKV (veja a versão do "
                                     "FFmpeg no registro)")}


def traduzir(texto):
    """Uma linha (ou mensagem) do EternalRemux na lingua da janela. Os espacos do comeco ficam (sao o recuo)."""
    texto = str(texto)
    recuo = texto[:len(texto) - len(texto.lstrip(" "))]
    resto = texto[len(recuo):]
    primeira, sep, depois = resto.partition("\n")             # erro com a saida do FFmpeg: so a 1a linha
    m = _CONFERE.match(primeira)
    if m:
        ok, tipo, faixa, como, estado, extra = m.groups()
        return recuo + "%s %s %s — %s: %s%s" % ("OK " if ok == "OK " else tr(_PALAVRAS["ERRO"]),
                                                tr(_PALAVRAS[tipo]), faixa, tr(_PALAVRAS[como]),
                                                tr(_PALAVRAS[estado]), extra) + sep + depois
    for padrao, modelo, de_novo in _MODELOS:
        m = padrao.match(primeira)
        if not m:
            continue
        grupos = [traduzir(g) if i in de_novo else g for i, g in enumerate(m.groups())]
        try:
            return recuo + tr(modelo) % tuple(grupos) + sep + depois
        except (TypeError, ValueError):                          # traducao com %s a mais ou a menos
            return texto
    return texto


# ----------------------------------------------------------------- o formato do `streamhash`
# 1.7.0: o motor 1.1.3 le os dois formatos do `streamhash` (o "0,v,MD5=<hash>" do FFmpeg ate o 9.0.x e o com cabecalho
# "#" e "0,   <tamanho>, <hash>" das versoes em desenvolvimento). Na 1.6.7 a 1.6.10 a ponte trocava o _hashes do
# motor 1.1.2 por um que lia os dois; agora o motor ja faz isso, e os arquivos dele vao iguais aos do EternalRemux.
if not hasattr(rx, "ler_streamhash"):
    raise ImportError("EternalRemux_core.py %s: o EternalDub precisa do motor 1.1.3 ou mais novo (o que le os dois "
                      "formatos do streamhash do FFmpeg)." % getattr(rx, "VERSAO", "?"))
ler_streamhash = rx.ler_streamhash


def _msg_traduzida(msg):
    msg = msg or (lambda m: None)
    return lambda m: msg(traduzir(m))


def _pasta_do_disco(p):
    """
    A pasta escolhida e a propria BDMV (ou uma das de dentro dela: PLAYLIST, STREAM...)? Entao o disco e a pasta de
    cima. (O motor procura a BDMV DENTRO da pasta; escolher a BDMV no "Abrir Blu-ray" e o mais natural.)
    """
    try:
        if p.name.lower() == "bdmv" and any(q.name.lower() == "playlist" and q.is_dir() for q in p.iterdir()):
            return p.parent
        if p.parent.name.lower() == "bdmv" and p.name.lower() in ("playlist", "stream", "clipinf", "backup", "meta"):
            return p.parent.parent
    except OSError:
        pass
    return p


def eh_blu_ray(caminho):
    """Uma ISO, uma playlist (.mpls) ou uma pasta/unidade com BDMV dentro (ate 3 niveis), ou a propria BDMV?"""
    p = Path(str(caminho))
    try:
        if p.is_file():
            return p.suffix.lower() in EXT_DISCO
        if p.is_dir():
            return bd.achar_raiz(_pasta_do_disco(p)) is not None
    except OSError:
        return False
    return False


def abrir(caminho, msg=None):
    """
    Abre o disco. Devolve (disco, playlist_pedida): quem abriu um .mpls pediu aquela playlist (o disco inteiro e aberto,
    para conferir os pedacos e mostrar as outras versoes). Erros viram ErroBluRay.
    """
    msg = _msg_traduzida(msg)
    p = Path(str(caminho))
    pedida = None
    if p.is_file() and p.suffix.lower() == ".mpls":
        pedida = p.stem
        raiz = p.parent.parent.parent                       # DISCO/BDMV/PLAYLIST/x.mpls -> DISCO
        if p.parent.name.lower() != "playlist" or p.parent.parent.name.lower() != "bdmv":
            raise ErroBluRay(tr("A playlist %s não está dentro de BDMV/PLAYLIST de um disco.") % p.name)
        p = raiz
    elif p.is_dir():
        p = _pasta_do_disco(p)
    try:
        disco = bd.abrir(p, msg)
    except (bd.ErroDisco, bd.ErroMPLS, OSError) as e:
        raise ErroBluRay(traduzir(e))
    for erro in disco.erros:                                # playlist estragada (com ou sem a copia de BACKUP)
        msg("   " + tr("aviso: %s") % traduzir(erro))
    if not disco.playlists:
        erros = disco.erros
        disco.fechar()
        raise ErroBluRay(tr("O disco não tem nenhuma playlist que dê para ler.") +
                         ("\n" + "\n".join(traduzir(e) for e in erros[:5]) if erros else ""))
    if pedida is not None and disco.playlist(pedida) is None:
        disco.fechar()
        raise ErroBluRay(tr("A playlist %s não está no disco (ou está estragada).") % pedida)
    return disco, pedida


def fechar(disco):
    """Fecha o disco (e desmonta a ISO, se ela teve de ser montada)."""
    try:
        if disco is not None:
            disco.fechar()
    except Exception:                                       # pragma: no cover
        pass


# as observacoes da analise do EternalRemux (em portugues) -> texto traduzivel (o resto e nome de arquivo)
_NOTAS = [(r"igual à (\S+) \(o mesmo vídeo gravado em outro arquivo: (.+)\)",
           N_("igual à %s (o mesmo vídeo gravado em outro arquivo: %s)")),
          (r"igual à (\S+)", N_("igual à %s")),
          (r"já está na (\S+)", N_("já está na %s")),
          (r"falta o arquivo (\S+)", N_("falta o arquivo %s")),
          (None, N_("curta (menu, aviso ou vinheta?)")),
          (None, N_("vazia")),
          (None, N_("conteúdo repetido"))]
_NOTAS = [(re.compile((p if p is not None else re.escape(m)) + r"$"), m) for p, m in _NOTAS]


def _nota(texto):
    for padrao, modelo in _NOTAS:
        m = padrao.match(texto or "")
        if m:
            try:
                return tr(modelo) % m.groups()
            except (TypeError, ValueError):                  # traducao com %s a mais ou a menos
                break
    return texto or ""


def _faixas(texto):
    """O resumo das faixas do disco ("V: H.264 1080p 23,976 | A: LPCM multicanal por"), com as palavras traduzidas."""
    for pt, modelo in (("multicanal", N_("multicanal")), ("MPEG áudio", N_("MPEG áudio"))):
        texto = texto.replace(pt, tr(modelo))
    return texto


def playlists(disco, minimo_s=MINIMO_S):
    """
    As playlists do disco para a janela de escolha: as recomendadas primeiro (da mais longa para a mais curta),
    depois as outras, e por ultimo as que tem pedaco faltando:
    [{nome, duracao_s, itens, capitulos, angulos, faixas, recomendada, nota, falta}].
    """
    out = []
    for a in bd.analisar(disco, minimo_s):
        pl = a.playlist
        out.append({"nome": pl.nome, "duracao_s": pl.duracao / float(bd.TICKS), "itens": len(pl.itens),
                    "capitulos": len(pl.capitulos()), "angulos": pl.angulos, "faixas": _faixas(pl.resumo_faixas()),
                    "recomendada": bool(a.recomendada), "nota": _nota(a.nota),
                    "falta": bool(disco.clipes_ausentes(pl))})
    out.sort(key=lambda x: (x["falta"], not x["recomendada"], -x["duracao_s"], x["nome"]))
    return out


def escolha_padrao(lista, pedida=None):
    """A playlist que ja vem escolhida: a que a pessoa abriu; senao a recomendada mais longa."""
    nomes = [x["nome"] for x in lista]
    if pedida and pedida in nomes:
        return pedida
    rec = [x for x in lista if x["recomendada"] and not x["falta"]]
    return (rec or lista)[0]["nome"] if lista else None


def nome_sugerido(disco, nome_pl, pasta_preferida="", origem=""):
    """
    Onde salvar o MKV, por padrao: "<disco> - <playlist>.mkv" na ultima pasta usada (se nao for dentro do disco);
    senao ao lado da pasta do disco ou da ISO (se nao for a raiz de um drive, que costuma ser so leitura); senao na
    pasta do usuario. origem: o que a pessoa abriu (ISO, pasta ou .mpls).
    """
    nome = rx.nome_de_arquivo("%s - %s" % (disco.nome or "Blu-ray", nome_pl)).strip() + ".mkv"
    raiz = Path(str(disco.raiz)) if getattr(disco, "raiz", None) else None
    try:                                  # so para comparar (o caminho sugerido fica do jeito que a pessoa conhece)
        raiz_real = raiz.resolve() if raiz is not None and raiz.exists() else raiz
    except OSError:
        raiz_real = raiz

    def dentro_do_disco(p):
        if raiz_real is None:
            return False
        try:
            p = Path(p).resolve()
            return p == raiz_real or raiz_real in p.parents
        except OSError:
            return False
    if pasta_preferida and os.path.isdir(pasta_preferida) and not dentro_do_disco(pasta_preferida):
        return os.path.join(pasta_preferida, nome)
    o = Path(str(origem)) if origem else None
    if o is not None and o.is_file() and o.suffix.lower() in (".iso", ".img"):
        return str(o.parent / nome)
    if raiz is not None and raiz.parent != raiz and raiz.parent.is_dir():
        return str(raiz.parent / nome)
    return os.path.join(os.path.expanduser("~"), nome)


def gerar_mkv(disco, nome_pl, saida, ferr, msg=None, prog=None, cancelar=None, conferir=True):
    """
    Junta a playlist `nome_pl` num MKV em `saida` (pelo motor do EternalRemux: sem recodificar, LPCM -> FLAC com as
    mesmas amostras) e, com conferir=True, confere o MKV com o disco faixa a faixa. Devolve um relatorio:
    saida (o arquivo final: o nome pedido se conferido, senao com _NAO_CONFERIDO), ok, conferido, conferencia
    ([(faixa, ok, detalhe)]), avisos, fluxos (descricao de cada faixa), duracao_s, capitulos.
    """
    msg = _msg_traduzida(msg)
    prog = prog or (lambda v: None)
    f = rx.Ferramentas(ffmpeg=ferr.ffmpeg, ffprobe=ferr.ffprobe)
    if not rx.ffmpeg_ok(f):
        raise ErroBluRay(tr("FFmpeg não encontrado: sem ele não dá para juntar o Blu-ray (use Opções > Localizar FFmpeg)."))
    if rx.versao_numero(f) < (5, 0):
        raise ErroBluRay(tr("Para juntar um Blu-ray, o FFmpeg precisa ser a versão 5 ou mais nova (este é o %s).")
                         % rx.versao_texto(f))
    pl = disco.playlist(nome_pl)
    if pl is None:
        raise ErroBluRay(tr("A playlist %s não está no disco (ou está estragada).") % nome_pl)
    falta = disco.clipes_ausentes(pl)
    if falta:
        raise ErroBluRay(tr("Faltam pedaços do filme na pasta STREAM: %s") % ", ".join(c + ".m2ts" for c in falta))
    saida = Path(str(saida))
    op = rx.Opcoes(lpcm="flac", conferir=bool(conferir), nucleo_ac3=True, faixas_fora=False, angulo=1,
                   por_capitulo=False)

    def andamento(x, _texto=""):
        prog(int(round(100 * max(0.0, min(1.0, x)))))
    try:
        res = rx.executar(disco, [pl], saida.parent, op, f, msg, andamento, cancelar, None, {pl.nome: saida.stem})
    except rx.Cancelado:
        raise da.Cancelado()
    plano, final, ok, conf, erro = res[0]
    if erro or final is None or plano is None:
        raise ErroBluRay(traduzir(erro) if erro else tr("O MKV da playlist não foi criado."))
    prog(100)
    return {"saida": str(final), "ok": bool(ok), "conferido": bool(conferir),
            "conferencia": [(r, bool(b), d) for r, b, d in conf], "avisos": [traduzir(a) for a in plano.avisos],
            "fluxos": [fl.rotulo() for fl in plano.fluxos], "duracao_s": plano.duracao_us / 1e6,
            "capitulos": len(plano.capitulos_us), "playlist": pl.nome, "itens": len(pl.itens)}
