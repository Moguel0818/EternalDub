# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub_fluxo.py - os DOIS FLUXOS do EternalDub e a maquina de estados que os mantem separados (1.6).

Um audio adicionado e sempre uma de duas coisas, e quem decide e a PESSOA, no assistente de entrada (nunca o
programa, por heuristica):

  [A] DUBLAGEM / VOICEOVER  fala por cima do filme. As vozes sao outras: so a musica e os efeitos batem com o som do
      filme. Medicao por caracteristicas do som (tolerancia de 80 ms), mapa por trechos com emendas postas em PAUSAS
      da fala, velocidade corrigida mantendo o tom (atempo) ou como fita.

  [B] MUSICA / TRACK MUSICAL  a MESMA gravacao do clipe, em alta qualidade (a master). Alinhamento guiado por
      referencia, amostra a amostra: cortes so com prova dos dois lados, defeitos da fita ignorados, velocidade
      corrigida so como fita (reamostragem: o tempo fica exato), curva lenta da fita, comeco e fim do clipe.

Na 1.4 e na 1.5 o tipo era adivinhado ao arrastar (tags de artista, extensao, duracao do video), podia ser trocado
depois sem que a sincronia ja medida fosse refeita, e o resultado de uma medicao de um tipo podia ser aplicado a uma
faixa do outro. Aqui cada OPERACAO do nucleo pertence a um fluxo (OPERACOES); o nucleo chama exigir() antes de
executar, e uma operacao do outro fluxo levanta FluxoInvalido em vez de rodar. Trocar o fluxo de uma faixa
(trocar()) apaga tudo que foi medido pelo fluxo antigo.

O estado de uma faixa e DERIVADO do que ela tem (estado()), entao nunca fica fora de sincronia com os dados:

    IMPORTADA -> SINCRONIZADA -> EM_TRECHOS
        ^------- trocar() / limpar_sincronia() -------'

Nada aqui depende da interface grafica, do FFmpeg nem do numpy.
"""
from EternalDub_i18n import tr

VERSAO_FLUXO = "1.7.0"

DUBLAGEM = "dublagem"
MUSICA = "musica"
FLUXOS = (DUBLAGEM, MUSICA)

# ---- estados de uma faixa adicionada
IMPORTADA = "importada"            # entrou pelo assistente; a sincronia ainda nao foi medida nem ajustada
SINCRONIZADA = "sincronizada"      # um atraso (e, se preciso, uma velocidade) para a faixa inteira
EM_TRECHOS = "em_trechos"          # montada por pedacos (dublagem: mapa por trechos; musica: cortes do clipe)

# ---- operacoes do nucleo e os fluxos que podem usa-las
OPERACOES = {
    # medicao
    "detectar_dublagem": (DUBLAGEM,),      # analise rapida/completa por caracteristicas do som (80 ms)
    "detectar_video": (DUBLAGEM,),         # cortes de cena do video da fonte da dublagem
    "mapa_trechos": (DUBLAGEM,),           # mapa por trechos (emendas em pausas da fala)
    "alinhar_referencia": (MUSICA,),       # alinhamento guiado por referencia (cortes provados dos dois lados)
    "seguir_fita": (MUSICA,),              # curva lenta da velocidade da fita
    "pontas": (MUSICA,),                   # fade-in / fade-out do clipe
    "camadas": (MUSICA,),                  # 1.6.3: falas e sons do clipe por cima da master (EternalDub_camadas)
    # correcao de velocidade
    "velocidade_tempo": (DUBLAGEM,),       # atempo: o tom nao muda (o tempo de cada som varia alguns ms)
    "velocidade_fita": (DUBLAGEM, MUSICA),  # reamostragem: o tom acompanha, o tempo fica exato
    # montagem
    "montar_dublagem": (DUBLAGEM,),        # copia exata ou FLAC por pedacos, com cruzamentos nas emendas
    "montar_musica": (MUSICA,),            # copia exata ou FLAC a partir da master inteira na memoria
    "preservar_original": (DUBLAGEM, MUSICA),  # 1.6.8: o audio original do filme onde a dublagem nao tem o trecho;
    #                                              1.7: num show (musica ao vivo), o som do proprio video
    # edicao a mao (vale para os dois)
    "atraso_manual": (DUBLAGEM, MUSICA),
    "emendas_manuais": (DUBLAGEM, MUSICA),
}

# o que cada fluxo mede e guarda na faixa (apagado ao trocar de fluxo)
CAMPOS_DE_SINCRONIA = {"atraso_ms": 0, "atempo": 1.0, "trechos": None, "status": "", "fade_entrada": None,
                       "fade_saida": None, "pontas_sinc": "", "deriva": None, "fita_sinc": "", "relatorio": None,
                       "camadas": None, "original_ganho_db": None, "original_sinc": ""}
MODO_VELOCIDADE = {DUBLAGEM: "tempo", MUSICA: "fita"}


class FluxoInvalido(RuntimeError):
    """Uma operacao de um fluxo foi pedida para uma faixa do outro (ou a faixa nao tem fluxo definido)."""


def nome(fluxo):
    return {DUBLAGEM: tr("Dublagem / Voiceover"), MUSICA: tr("Música / Track musical")}.get(fluxo, str(fluxo))


SHOW = "show"         # 1.7: so um ROTULO (a faixa e do fluxo MUSICA com ao_vivo=True), para listas e textos


def nome_da_faixa(d):
    """O nome do fluxo da faixa, com o show (musica ao vivo) a parte."""
    if getattr(d, "tipo", None) == MUSICA and getattr(d, "ao_vivo", False):
        return tr("Show / Ao vivo")
    return nome(getattr(d, "tipo", None))


def rotulo_da_faixa(d):
    """'dublagem', 'musica' ou 'show' (o item da lista de fluxos no painel)."""
    if getattr(d, "tipo", None) == MUSICA and getattr(d, "ao_vivo", False):
        return SHOW
    return getattr(d, "tipo", None)


def permitido(fluxo, operacao):
    """A operacao existe e pertence ao fluxo?"""
    return fluxo in OPERACOES.get(operacao, ())


def exigir(fluxo, operacao):
    """Levanta FluxoInvalido se `operacao` nao pertence a `fluxo`. O nucleo chama isto antes de executar."""
    if fluxo not in FLUXOS:
        raise FluxoInvalido(tr("Esta faixa não tem um fluxo definido (Dublagem ou Música). Adicione-a de novo pelo "
                               "assistente de entrada."))
    if operacao not in OPERACOES:
        raise FluxoInvalido("operacao desconhecida: %s" % operacao)
    if fluxo not in OPERACOES[operacao]:
        raise FluxoInvalido(tr("Operação do fluxo errado: \"%s\" não vale para uma faixa de %s.")
                            % (operacao, nome(fluxo)))


def estado(d):
    """IMPORTADA, SINCRONIZADA ou EM_TRECHOS, pelo que a faixa `d` tem agora."""
    if getattr(d, "trechos", None):
        return EM_TRECHOS
    if int(getattr(d, "atraso_ms", 0) or 0) != 0 or abs(float(getattr(d, "atempo", 1.0) or 1.0) - 1.0) > 1e-9 \
            or getattr(d, "status", ""):
        return SINCRONIZADA
    return IMPORTADA


def operacoes_permitidas(d):
    """As operacoes que valem para a faixa `d` (as do fluxo dela)."""
    fluxo = getattr(d, "tipo", None)
    return {o for o, f in OPERACOES.items() if fluxo in f}


def problemas(d):
    """
    O que ha de errado com a faixa `d` em relacao ao fluxo dela (lista de textos; vazia = tudo certo). O nucleo
    confere isto antes de montar: uma dublagem nunca leva pontas nem curva de fita; uma musica nunca usa atempo.
    """
    fluxo = getattr(d, "tipo", None)
    if fluxo not in FLUXOS:
        return [tr("sem fluxo definido (Dublagem ou Música)")]
    achados = []
    if fluxo == DUBLAGEM:
        if getattr(d, "deriva", None):
            achados.append(tr("uma dublagem não segue a curva da fita (isso é do fluxo de Música)"))
        if getattr(d, "fade_entrada", None) or getattr(d, "fade_saida", None):
            achados.append(tr("uma dublagem não copia o fade do clipe (isso é do fluxo de Música)"))
    else:
        if abs(float(getattr(d, "atempo", 1.0) or 1.0) - 1.0) > 1e-9 and getattr(d, "modo_velocidade", "") != "fita":
            achados.append(tr("uma música só corrige a velocidade como fita (o filtro que mantém o tom é do fluxo de "
                              "Dublagem)"))
    return achados


def limpar_sincronia(d):
    """Volta a faixa ao estado IMPORTADA: apaga tudo que foi medido ou ajustado (atraso, velocidade, trechos...)."""
    for campo, valor in CAMPOS_DE_SINCRONIA.items():
        if hasattr(d, campo):
            setattr(d, campo, valor)
    if getattr(d, "tipo", None) in MODO_VELOCIDADE and hasattr(d, "modo_velocidade"):
        d.modo_velocidade = MODO_VELOCIDADE[d.tipo]


def trocar(d, novo):
    """
    Passa a faixa `d` para o fluxo `novo`. O que o fluxo antigo mediu NAO vale no novo (as regras sao outras):
    a sincronia e apagada e a faixa volta ao estado IMPORTADA. Devolve True se o fluxo mudou.
    """
    if novo not in FLUXOS:
        raise FluxoInvalido("fluxo desconhecido: %s" % novo)
    if getattr(d, "tipo", None) == novo:
        return False
    d.tipo = novo
    limpar_sincronia(d)
    return True


def conferir_resultado(d, resultado):
    """
    O resultado de uma medicao (deteccao, mapa) so pode ser aplicado a uma faixa do MESMO fluxo que o mediu.
    `resultado["fluxo"]` e posto pelo nucleo. Levanta FluxoInvalido se nao combinar.
    """
    medido = (resultado or {}).get("fluxo")
    if medido not in FLUXOS:
        raise FluxoInvalido(tr("Este resultado não diz de qual fluxo veio; meça de novo."))
    if getattr(d, "tipo", None) != medido:
        raise FluxoInvalido(tr("Este resultado foi medido pelo fluxo de %s e a faixa \"%s\" é de %s: meça de novo.")
                            % (nome(medido), getattr(d, "nome", "?"), nome(getattr(d, "tipo", None))))
