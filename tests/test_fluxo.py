# SPDX-License-Identifier: MIT
"""
1.6: OS DOIS FLUXOS (EternalDub_fluxo): dublagem / voiceover e musica / track musical.

Quem decide o fluxo de um audio e a pessoa, no assistente de entrada; o programa nao adivinha. Daqui para a frente
o nucleo so deixa cada faixa usar as operacoes do fluxo dela: nenhuma regra de corte de dublagem roda numa musica,
nenhuma medida de fita roda numa dublagem, e o resultado de uma medicao so entra numa faixa do mesmo fluxo.
Nada aqui precisa de FFmpeg: as operacoes proibidas levantam ANTES de abrir qualquer arquivo.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import EternalDub_core as core
import EternalDub_fluxo as fluxo

DUB, MUS = fluxo.DUBLAGEM, fluxo.MUSICA


def faixa(tipo, **kw):
    base = dict(arquivo="nao_existe.flac", faixa=0, nome="Faixa de teste", idioma="por", tipo=tipo)
    base.update(kw)
    return core.Dublagem(**base)


class TestMaquinaDeEstados(unittest.TestCase):
    def test_cada_operacao_tem_dono(self):
        so_dublagem = ("detectar_dublagem", "detectar_video", "mapa_trechos", "velocidade_tempo", "montar_dublagem")
        so_musica = ("alinhar_referencia", "seguir_fita", "pontas", "camadas", "montar_musica")
        # (1.7: o som original nos buracos vale tambem num show, que e do fluxo de musica)
        dos_dois = ("velocidade_fita", "atraso_manual", "emendas_manuais", "preservar_original")
        self.assertEqual(sorted(fluxo.OPERACOES), sorted(so_dublagem + so_musica + dos_dois))
        for op in so_dublagem:
            self.assertTrue(fluxo.permitido(DUB, op), op)
            self.assertFalse(fluxo.permitido(MUS, op), op)
        for op in so_musica:
            self.assertTrue(fluxo.permitido(MUS, op), op)
            self.assertFalse(fluxo.permitido(DUB, op), op)
        for op in dos_dois:
            self.assertTrue(fluxo.permitido(DUB, op) and fluxo.permitido(MUS, op), op)

    def test_exigir_levanta_em_vez_de_rodar(self):
        fluxo.exigir(DUB, "mapa_trechos")
        fluxo.exigir(MUS, "alinhar_referencia")
        with self.assertRaises(fluxo.FluxoInvalido) as erro:
            fluxo.exigir(MUS, "mapa_trechos")
        self.assertIn(fluxo.nome(MUS), str(erro.exception))           # diz de qual fluxo a faixa e
        with self.assertRaises(fluxo.FluxoInvalido):
            fluxo.exigir(DUB, "seguir_fita")
        for sem_fluxo in (None, "", "video", "Musica"):                # sem fluxo escolhido nada roda
            with self.assertRaises(fluxo.FluxoInvalido):
                fluxo.exigir(sem_fluxo, "atraso_manual")
        with self.assertRaises(fluxo.FluxoInvalido):                   # operacao que nao existe
            fluxo.exigir(DUB, "adivinhar")
        self.assertTrue(issubclass(fluxo.FluxoInvalido, RuntimeError))

    def test_estados(self):
        d = faixa(DUB)
        self.assertEqual(fluxo.estado(d), fluxo.IMPORTADA)
        d.atraso_ms, d.status = 250, "ok"
        self.assertEqual(fluxo.estado(d), fluxo.SINCRONIZADA)
        d.trechos = [[0.0, 10.0, 0.0], [10.0, 20.0, 12.0]]
        self.assertEqual(fluxo.estado(d), fluxo.EM_TRECHOS)
        self.assertIn("mapa_trechos", fluxo.operacoes_permitidas(d))
        self.assertNotIn("seguir_fita", fluxo.operacoes_permitidas(d))
        self.assertIn("seguir_fita", fluxo.operacoes_permitidas(faixa(MUS)))

    def test_trocar_de_fluxo_apaga_a_sincronia(self):
        d = faixa(MUS, atraso_ms=1500, atempo=0.9992, modo_velocidade="fita", status="ok",
                  trechos=[[0.0, 10.0, 0.0], [10.0, 20.0, 12.0]], fade_saida=[18.0, 20.0, "lin"], pontas_sinc="x",
                  deriva={"t0": 0.0, "passo": 1.0, "d": [0.0, 0.004]}, fita_sinc="y", relatorio={"cortes": []})
        self.assertFalse(fluxo.trocar(d, MUS))                         # o mesmo fluxo: nada muda
        self.assertEqual(d.atraso_ms, 1500)
        self.assertTrue(fluxo.trocar(d, DUB))
        self.assertEqual(d.tipo, DUB)
        self.assertEqual((d.atraso_ms, d.atempo, d.trechos, d.status), (0, 1.0, None, ""))
        self.assertEqual((d.fade_entrada, d.fade_saida, d.pontas_sinc, d.deriva, d.fita_sinc, d.relatorio),
                         (None, None, "", None, "", None))
        self.assertEqual(d.modo_velocidade, "tempo")                   # o modo de velocidade do fluxo novo
        self.assertEqual(fluxo.estado(d), fluxo.IMPORTADA)
        self.assertEqual(fluxo.problemas(d), [])
        self.assertTrue(fluxo.trocar(d, MUS))
        self.assertEqual(d.modo_velocidade, "fita")
        with self.assertRaises(fluxo.FluxoInvalido):
            fluxo.trocar(d, "video")

    def test_resultado_so_entra_em_faixa_do_mesmo_fluxo(self):
        fluxo.conferir_resultado(faixa(MUS), {"fluxo": MUS, "status": "OK"})
        fluxo.conferir_resultado(faixa(DUB), {"fluxo": DUB, "status": "OK"})
        with self.assertRaises(fluxo.FluxoInvalido):
            fluxo.conferir_resultado(faixa(DUB), {"fluxo": MUS, "status": "CORTES"})
        with self.assertRaises(fluxo.FluxoInvalido):
            fluxo.conferir_resultado(faixa(MUS), {"fluxo": DUB, "status": "OK"})
        with self.assertRaises(fluxo.FluxoInvalido):                   # resultado sem fluxo (de uma versao antiga)
            fluxo.conferir_resultado(faixa(MUS), {"status": "OK"})

    def test_dados_do_fluxo_errado_sao_recusados_ao_gerar(self):
        self.assertEqual(fluxo.problemas(faixa(DUB, atraso_ms=100)), [])
        self.assertEqual(fluxo.problemas(faixa(MUS, atraso_ms=100, atempo=0.999, modo_velocidade="fita")), [])
        casos = (faixa(DUB, deriva={"t0": 0.0, "passo": 1.0, "d": [0.0, 0.004]}),      # curva de fita numa dublagem
                 faixa(DUB, fade_saida=[10.0, 12.0, "lin"]),                           # fade de clipe numa dublagem
                 faixa(MUS, atempo=0.999, modo_velocidade="tempo"),                    # musica com "manter o tom"
                 faixa("video"))                                                       # fluxo desconhecido
        for d in casos:
            self.assertTrue(fluxo.problemas(d), d)
            with self.assertRaises(fluxo.FluxoInvalido):
                core.validar(None, [d])


class TestNucleoRecusaAntesDeLer(unittest.TestCase):
    """As portas do nucleo: a operacao do outro fluxo levanta antes de qualquer arquivo ser aberto."""

    def test_musica_nao_usa_as_regras_de_dublagem(self):
        with self.assertRaises(fluxo.FluxoInvalido):                   # "detectar pelo video": so dublagem
            core.detectar_video("nao_existe.mkv", "nao_existe.flac", fluxo_da_faixa=MUS)
        with self.assertRaises(fluxo.FluxoInvalido):
            core.detectar("nao_existe.mkv", 0, "nao_existe.flac", 0, fluxo_da_faixa="video")
        # o mapa por trechos das dublagens nao roda numa musica: ela vai para o alinhamento guiado por referencia
        # (que aqui falha so porque o arquivo nao existe, e nao por FluxoInvalido)
        with self.assertRaises(OSError):
            core.mapear("nao_existe.mkv", 0, "nao_existe.flac", 0, fluxo_da_faixa=MUS)

    def test_dublagem_nao_usa_as_regras_de_musica(self):
        d = faixa(DUB, atraso_ms=100)
        with self.assertRaises(fluxo.FluxoInvalido):
            core.medir_fita(None, 0, d)
        with self.assertRaises(fluxo.FluxoInvalido):
            core.medir_pontas(None, 0, d)
        with self.assertRaises(fluxo.FluxoInvalido):                   # cortes provados de musica numa dublagem
            core.aplicar_alinhamento(d, {"fluxo": MUS, "status": "CORTES", "atraso_ms": 0, "pedacos": []})
        self.assertEqual((d.atraso_ms, d.trechos), (100, None))        # e a faixa fica como estava

    def test_resultado_de_dublagem_nao_entra_numa_musica(self):
        m = faixa(MUS, modo_velocidade="fita")
        with self.assertRaises(fluxo.FluxoInvalido):
            core.aplicar_alinhamento(m, {"fluxo": DUB, "status": "OK", "atraso_ms": 300})
        self.assertEqual(m.atraso_ms, 0)

    def test_musica_nova_nasce_no_fluxo_certo(self):
        m = faixa(MUS)
        self.assertEqual((m.pontas_modo, m.seguir_pontas), ("auto", True))
        self.assertTrue(m.eh_musica())
        self.assertFalse(faixa(DUB).eh_musica())


if __name__ == "__main__":
    unittest.main(verbosity=2)
