# SPDX-License-Identifier: MIT
# EternalDub - Copyright (C) 2026 Moguel0818 e colaboradores / and contributors
# -*- coding: utf-8 -*-
"""
EternalDub - interface grafica (inspirada no Subtitle Edit).

Janela:
  * esquerda ...... lista das dublagens (nome, origem, atraso, padrao) + editor da selecionada
  * direita ....... faixas do filme (o que entra no arquivo final) / emendas / registro (log)
  * embaixo ....... ondas sonoras: filme (verde) e dublagem (laranja) na mesma linha do tempo.
                    Roda do mouse = zoom; arraste a faixa laranja = muda o atraso; as emendas (linhas
                    vermelhas) se arrastam; clique na regua e aperte F8 para OUVIR dali.

O filme e montado SEM recodificar (copia dos fluxos).  Veja EternalDub_core.py.
Edicao das emendas: EternalDub_emendas.py. Previa de audio: EternalDub_audio.py.
Videoclipes (a musica em alta qualidade no lugar do som ruim do clipe): EternalDub_musica.py.
Os dois fluxos (Dublagem / Musica) e o assistente de entrada: EternalDub_fluxo.py. Alinhamento guiado pelo som do
clipe: EternalDub_alinhamento.py. Leitura e montagem da master amostra a amostra: EternalDub_master.py.
Idiomas da interface: um arquivo .json por idioma na pasta idiomas/. Veja EternalDub_i18n.py.
Requisitos: Python 3.9+, numpy, PySide6, FFmpeg.
"""
import copy
import math
import os
import queue
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

try:
    from PySide6.QtCore import (Qt, QObject, QPoint, QThread, QTimer, Signal, QSettings, QUrl, QLocale, QTranslator,
                                QLibraryInfo)
    from PySide6.QtGui import (QAction, QActionGroup, QColor, QIcon, QImage, QPainter, QPalette, QPixmap, QPolygon,
                               QDesktopServices, QKeySequence)
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
                                   QDialogButtonBox, QDoubleSpinBox, QFileDialog, QGridLayout, QGroupBox,
                                   QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                                   QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                                   QProgressBar, QPushButton, QRadioButton, QSlider, QSpinBox, QSplitter, QStyle,
                                   QTabWidget, QTableWidget, QTableWidgetItem, QToolBar,
                                   QVBoxLayout, QWidget)
except ImportError:
    print("Falta o PySide6 / PySide6 is missing:   python -m pip install PySide6 numpy")
    sys.exit(1)

try:                                    # tocar a previa (se este Qt nao tiver audio, o resto do programa funciona)
    from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
    TEM_AUDIO = True
except Exception:
    TEM_AUDIO = False

import numpy as np

try:
    import EternalDub_i18n as i18n
    from EternalDub_i18n import tr, N_, rot_conf, rot_metodo, rot_tipo
except ImportError:                     # sem o arquivo de idiomas: avisa (em portugues) em vez de quebrar
    i18n = None

    def tr(texto):
        return texto
    rot_conf = rot_metodo = rot_tipo = N_ = tr

# Os arquivos .py do EternalDub precisam ser da MESMA versao. Se a pasta tiver arquivos misturados
# (ex.: "EternalDub_core (1).py" baixado ao lado do antigo), o programa avisa logo ao abrir.
VERSAO_ARQUIVOS = "1.7.0"
ARQUIVOS = ("EternalDub_gui.py", "EternalDub_core.py", "EternalDub_emendas.py", "EternalDub_audio.py",
            "EternalDub_musica.py", "EternalDub_alinhamento.py", "EternalDub_master.py", "EternalDub_fluxo.py",
            "EternalDub_camadas.py", "EternalDub_mpls.py", "EternalDub_video.py", "EternalDub_legendas.py",
            "EternalDub_i18n.py", "detectar_atraso.py",
            "EternalRemux_bd.py", "EternalRemux_udf.py", "EternalRemux_core.py")
core = emendas = previa_audio = musica = fluxo = mpls = legendas_mod = None
try:
    if i18n is None:
        raise ModuleNotFoundError("EternalDub_i18n", name="EternalDub_i18n")
    if getattr(i18n, "VERSAO_IDIOMAS", None) != VERSAO_ARQUIVOS:
        raise ImportError("EternalDub_i18n.py (%s) / EternalDub_gui.py (%s): %s" % (
            getattr(i18n, "VERSAO_IDIOMAS", "?"), VERSAO_ARQUIVOS, getattr(i18n, "__file__", "?")))
    import EternalDub_musica as musica
    import EternalDub_core as core
    import EternalDub_emendas as emendas
    import EternalDub_audio as previa_audio
    import EternalDub_fluxo as fluxo
    import EternalDub_mpls as mpls
    import EternalDub_legendas as legendas_mod
    ERRO_ARQUIVOS = None
    for _mod, _attr in ((core, "VERSAO_NUCLEO"), (emendas, "VERSAO_EMENDAS"), (previa_audio, "VERSAO_AUDIO"),
                        (musica, "VERSAO_MUSICA"), (fluxo, "VERSAO_FLUXO"), (mpls, "VERSAO_MPLS"),
                        (legendas_mod, "VERSAO_LEGENDAS")):
        if getattr(_mod, _attr, None) != VERSAO_ARQUIVOS:
            ERRO_ARQUIVOS = "%s (%s) / EternalDub_gui.py (%s): %s" % (
                os.path.basename(getattr(_mod, "__file__", "?")), getattr(_mod, _attr, "?"), VERSAO_ARQUIVOS,
                getattr(_mod, "__file__", "?"))
            break
except ModuleNotFoundError as _e:
    core = None
    ERRO_ARQUIVOS = ("falta o arquivo %s.py nesta pasta / missing file %s.py" % (_e.name, _e.name)
                     if _e.name in ("EternalDub_core", "EternalDub_emendas", "EternalDub_audio", "detectar_atraso",
                                    "EternalDub_i18n", "EternalDub_musica", "EternalDub_alinhamento",
                                    "EternalDub_master", "EternalDub_fluxo", "EternalDub_camadas",
                                    "EternalDub_mpls", "EternalDub_video", "EternalDub_legendas", "EternalRemux_bd",
                                    "EternalRemux_udf",
                                    "EternalRemux_core") else str(_e))
except Exception as _e:
    core = None
    ERRO_ARQUIVOS = str(_e)

NOME_APP = "EternalDub"
VERSAO = VERSAO_ARQUIVOS
URL_PROJETO = "https://github.com/Moguel0818/EternalDub"
AUTOR = "Moguel0818"
LICENCA = "MIT"


# o que a musica faz no comeco e no fim (Dublagem.pontas_modo); os textos sao traduzidos na hora de mostrar
MODOS_PONTAS = (("auto", N_("Preservar a master: seguir o clipe só onde o vídeo corta a música (recomendado)")),
                ("sempre", N_("Seguir sempre o clipe (fade-in / fade-out como no clipe)")),
                ("nunca", N_("Nunca mexer no volume da música")))


def fmt_tempo(t):
    sinal = "-" if t < 0 else ""
    t = abs(t)
    m, s = divmod(t, 60)
    return "%s%d:%05.2f" % (sinal, int(m), s) if t < 10 else "%s%d:%02d" % (sinal, int(m), int(s))


def fmt_falta(seg):
    return tr("%d min") % math.ceil(seg / 60) if seg >= 60 else tr("%d s") % max(1, seg)


def fmt_tempo_ms(t):
    """h:mm:ss.mmm (ou m:ss.mmm abaixo de uma hora): as emendas precisam de precisao de milissegundo."""
    sinal = "-" if t < 0 else ""
    ms = int(round(abs(t) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return "%s%d:%02d:%02d.%03d" % (sinal, h, m, sec, ms) if h else "%s%d:%02d.%03d" % (sinal, m, sec, ms)


def fmt_quantia(q):
    """+2500 ms / -1200 ms (quantia de uma emenda, em segundos)."""
    return "%+d ms" % int(round(q * 1000))


# ============================================================ tarefas em segundo plano
class Tarefa(QThread):
    ok = Signal(object)
    erro = Signal(str)
    msg = Signal(str)
    prog = Signal(int)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.cancelar = threading.Event()

    def run(self):
        try:
            self.ok.emit(self.fn(self.msg.emit, self.prog.emit, self.cancelar))
        except core.Cancelado:
            self.erro.emit("__cancelado__")
        except Exception:
            self.erro.emit(traceback.format_exc())


class CarregadorOnda(QObject):
    """
    Le o audio COMPLETO das faixas (so para desenhar a onda) em SEGUNDO PLANO, um arquivo por vez.
      * varias faixas do mesmo arquivo saem numa leitura so;
      * PAUSA sozinho enquanto outra tarefa (detectar, gerar...) usa o disco, e depois CONTINUA de
        onde parou (um HD fica muito lento atendendo duas leituras ao mesmo tempo);
      * pedidos urgentes (a dublagem selecionada) passam na frente: o filme pausa e continua depois.
    """
    progresso = Signal(str, float, float)     # caminho, fracao 0..1, segundos ja lidos do arquivo
    parcial = Signal(str, int, object)        # caminho, faixa, onda ate agora
    pronto = Signal(str, int, object)         # caminho, faixa, onda completa
    falhou = Signal(str, str)                 # caminho, erro
    ocioso = Signal()

    def __init__(self):
        super().__init__()
        self._cond = threading.Condition()
        self._fila = []
        self._atual = None
        self._thread = None
        self._pausado = False
        self._encerrar = False

    # ---- consultas
    def ocupado(self):
        with self._cond:
            return self._atual is not None or bool(self._fila)

    def pausado(self):
        with self._cond:
            return self._pausado and (self._atual is not None or bool(self._fila))

    def lendo(self):
        with self._cond:
            return self._atual["caminho"] if self._atual else None

    # ---- pedidos
    def pedir(self, caminho, posicoes, codecs, duracao, urgente=False):
        posicoes = {int(p) for p in posicoes}
        with self._cond:
            if self._encerrar:
                return
            atual = self._atual
            if atual and atual["caminho"] == caminho:
                posicoes -= set(atual["leitura"].posicoes)
            for j in self._fila:                 # ja pedido? junta (se ainda nao comecou)
                if j["caminho"] == caminho:
                    novas = posicoes - set(j["leitura"].posicoes)
                    if novas and j["leitura"].amostras == 0:
                        j["leitura"] = core.LeituraCompleta(caminho, set(j["leitura"].posicoes) | novas,
                                                            codecs, duracao)
                        j["envs"].update({p: core.EnvelopeIncremental() for p in novas})
                        novas = set()
                    posicoes = novas
                    if urgente:
                        self._fila.remove(j)
                        self._fila.insert(0, j)
                    break
            if posicoes:
                j = {"caminho": caminho, "leitura": core.LeituraCompleta(caminho, posicoes, codecs, duracao),
                     "envs": {p: core.EnvelopeIncremental() for p in posicoes}}
                self._fila.insert(0, j) if urgente else self._fila.append(j)
            if urgente and atual and atual["caminho"] != caminho and self._fila and \
                    self._fila[0]["caminho"] == caminho:
                atual["ceder"] = True            # o que esta lendo pausa e volta logo depois
                atual["parar"].set()
            self._iniciar()

    def _iniciar(self):
        if self._thread is None and self._fila and not self._encerrar:
            self._thread = threading.Thread(target=self._trabalhar, daemon=True)
            self._thread.start()

    # ---- controle
    def pausar(self):
        """Outra tarefa vai usar o disco: para de ler (guardando o que ja leu)."""
        with self._cond:
            self._pausado = True
            if self._atual:
                self._atual["parar"].set()

    def retomar(self):
        with self._cond:
            self._pausado = False
            self._cond.notify_all()
            self._iniciar()

    def _remover(self, filtro):
        with self._cond:
            fica = []
            for j in self._fila:
                if filtro(j):
                    j["leitura"].descartar()
                else:
                    fica.append(j)
            self._fila = fica
            if self._atual and filtro(self._atual):
                self._atual["descartar"] = True
                self._atual["parar"].set()

    def cancelar_arquivo(self, caminho):
        self._remover(lambda j: j["caminho"] == caminho)

    def cancelar_tudo(self):
        self._remover(lambda j: True)

    def encerrar(self, espera=5.0):
        with self._cond:
            self._encerrar = True
            self._cond.notify_all()
            t = self._thread
        self.cancelar_tudo()
        if t is not None:
            t.join(espera)

    # ---- trabalho (linha de execucao propria)
    def _trabalhar(self):
        while True:
            with self._cond:
                while self._pausado and self._fila and not self._encerrar:
                    self._cond.wait(0.5)
                if not self._fila or self._encerrar:
                    self._thread = None
                    self._atual = None
                    break
                job = self._fila.pop(0)
                job["parar"] = threading.Event()
                job["ceder"] = False
                job["descartar"] = False
                self._atual = job
            caminho, envs = job["caminho"], job["envs"]

            def parcial(p, amostras, envs=envs, caminho=caminho):
                envs[p].adicionar(amostras)
                self.parcial.emit(caminho, p, envs[p].valor())

            def cortar(n, envs=envs, caminho=caminho):
                for p, e in envs.items():
                    e.truncar(n)
                    self.parcial.emit(caminho, p, e.valor())
            try:
                job["leitura"].rodar(job["parar"],
                                     ao_progresso=lambda f, seg, caminho=caminho: self.progresso.emit(caminho, f, seg),
                                     ao_parcial=parcial, ao_cortar=cortar)
                for p in job["leitura"].posicoes:
                    self.pronto.emit(caminho, p, core.envelope_do_cache(caminho, p))
            except core.Cancelado:
                with self._cond:
                    if job["descartar"] or self._encerrar:
                        job["leitura"].descartar()
                    else:                        # pausa ou cedeu a vez: volta para a fila e continua depois
                        self._fila.insert(1 if job["ceder"] and self._fila else 0, job)
            except Exception:
                job["leitura"].descartar()
                self.falhou.emit(caminho, traceback.format_exc())
            with self._cond:
                self._atual = None
        self.ocioso.emit()


# ============================================================ onda sonora
class OndaWidget(QWidget):
    """
    Ondas do filme (verde, em cima) e da dublagem (laranja, embaixo) na mesma linha do tempo.
      * arrastar a faixa laranja ........ muda o atraso (Ctrl+arrastar: so o trecho sob o mouse;
                                           Ctrl+Shift+arrastar: este trecho e os seguintes);
      * arrastar o resto ................. move a visao; roda do mouse: zoom;
      * linhas vermelhas ................ emendas da sincronia por trechos: clique para escolher, arraste para
                                           mover; setas movem 10 ms (Shift: 100 ms; Ctrl: 1 ms);
      * clique na regua ................. posiciona o ponto de onde se ouve (linha azul);
      * botao direito ................... menu (ouvir daqui, adicionar ou remover emenda...).
    """
    atraso_arrastado = Signal(int)              # novo atraso em ms enquanto arrasta a faixa laranja
    arraste_comecou = Signal()                  # (para o "desfazer": um passo por arraste)
    arraste_terminou = Signal(str)              # 'dub', 'emenda', 'segmento', 'cabeca' ou 'pan'
    emenda_selecionada = Signal(int)            # indice da emenda escolhida
    emenda_arrastada = Signal(int, float)       # indice, novo tempo (s) do filme
    emenda_empurrada = Signal(int, float)       # indice, deslocamento (s) pelas setas do teclado
    segmento_arrastado = Signal(float, float, bool)   # tempo do filme (s) do clique, deslocamento (s), so_este
    cabeca_movida = Signal(float)               # tempo (s) escolhido na regua
    tocar_pedido = Signal()                     # tecla Espaco na onda
    menu_pedido = Signal(float, int, object)    # tempo (s), emenda mais perto (-1 = nenhuma), posicao na tela
    TOPO = 20
    MARGEM_CLIQUE = 6                           # px

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(180)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.ref = None
        self.dub = None
        self.escala_ref = 1.0
        self.escala_dub = 1.0
        self.atraso = 0.0           # segundos
        self.atempo = 1.0
        self.trechos = None         # [[ini_filme, fim_filme, ini_dub], ...] (sincronia por trechos)
        self.deriva = None          # a curva da fita de uma musica (EternalDub_musica.CurvaFita)
        self.fades = (None, None)   # (fade_entrada, fade_saida) de uma musica: a onda laranja mostra o volume
        self.limite_dub = None      # a musica para aqui (fim do video): depois disso a onda laranja some
        self.emendas = []           # [{"t", "silencio", "remocao", "som"}] ja com o ajuste fino somado
        self.originais = []         # 1.6.8: [(t0, t1)] do filme em que vai o audio original (a dublagem nao tem)
        self.emenda_sel = -1
        self.cabeca = None          # ponto de onde se ouve (s do filme)
        self.t0 = -2.0              # tempo (s) na borda esquerda
        self.pps = 12.0             # pixels por segundo
        self.rot_ref = tr("Filme (referência)")
        self.rot_dub = tr("Dublagem")
        self._arraste = None
        self._mouse_x = None

    # ---- dados
    @staticmethod
    def _preparar(env):
        if env is None or len(env) == 0:
            return None, None, 1.0
        p = float(np.percentile(np.abs(env), 99.5))
        escala = 0.95 / p if p > 0 else 1.0
        return (np.append(env[:, 0], env[-1, 0]).astype(np.float32),
                np.append(env[:, 1], env[-1, 1]).astype(np.float32), min(escala, 40.0))

    def set_ref(self, env, rotulo=None):
        vmin, vmax, esc = self._preparar(env)
        self.ref = None if vmin is None else (vmin, vmax, len(env))
        self.escala_ref = esc
        self.rot_ref = rotulo or tr("Filme (referência)")
        self.update()

    def set_dub(self, env, rotulo=None):
        vmin, vmax, esc = self._preparar(env)
        self.dub = None if vmin is None else (vmin, vmax, len(env))
        self.escala_dub = esc
        self.rot_dub = rotulo or tr("Dublagem")
        self.update()

    def set_atraso(self, ms, atempo=1.0, trechos=None, deriva=None):
        self.atraso = ms / 1000.0
        self.atempo = atempo
        self.deriva = deriva        # CurvaFita (musica que segue a fita) ou None
        if trechos:
            t = np.asarray(trechos, dtype=np.float64)
            self.trechos = (t[:, 0], t[:, 1], t[:, 2])
        else:
            self.trechos = None
        self.update()

    def set_originais(self, lista):
        """1.6.8: trechos do filme (s) em que a dublagem nao tem som e vai o audio original (aparecem em azul)."""
        self.originais = [(float(a), float(b)) for a, b in (lista or ())]
        self.update()

    def _desenhar_originais(self, p, w, fh):
        y0 = self.TOPO + fh
        for t0, t1 in self.originais:
            x1, x2 = self._x_de(t0), self._x_de(t1)
            if x2 < 0 or x1 > w:
                continue
            x1, x2 = max(-2, int(x1)), min(w + 2, int(x2))
            p.fillRect(x1, y0, max(1, x2 - x1), fh, QColor(60, 140, 235, 70))
            if x2 - x1 >= 60:
                p.setPen(QColor(150, 200, 255))
                p.drawText(max(x1, 0) + 4, y0 + 30, tr("original"))

    def set_pontas(self, entrada=None, saida=None, limite=None):
        """Fade-in/fade-out (tempo do filme) e o fim de uma musica: a onda laranja mostra o volume que vai ficar."""
        self.fades = (entrada, saida)
        self.limite_dub = limite
        self.update()

    def set_emendas(self, lista, selecionada=None):
        self.emendas = list(lista)
        if selecionada is not None:
            self.emenda_sel = selecionada
        if self.emenda_sel >= len(self.emendas):
            self.emenda_sel = -1
        self.update()

    def set_cabeca(self, t, seguir=False):
        self.cabeca = None if t is None else max(0.0, float(t))
        if seguir and self.cabeca is not None:
            x = self._x_de(self.cabeca)
            if x < 0 or x > self.width() * 0.92:        # a leitura saiu da tela: a visao acompanha
                self.t0 = self.cabeca - 0.08 * self.width() / self.pps
        self.update()

    def centralizar(self, t):
        self.t0 = t - 0.5 * self.width() / self.pps
        self.update()

    def ver_inicio(self):
        self.pps = max(self.width(), 200) / 60.0
        self.t0 = -2.0
        self.update()

    def _x_de(self, t):
        return (t - self.t0) * self.pps

    def _t_de(self, x):
        return self.t0 + x / self.pps

    def _altura_faixa(self):
        return max(20, (self.height() - self.TOPO) // 2)

    # ---- desenho
    def _extremos(self, vmin, vmax, n, atraso, atempo, w, trechos=None, deriva=None):
        xs = np.arange(w + 1, dtype=np.float64)
        tt = self.t0 + xs / self.pps
        if deriva is not None and trechos is None:   # musica seguindo a fita: o mesmo tempo da montagem
            tt = tt + deriva(tt)
        dentro = np.ones(w + 1, bool)
        if trechos is not None:                     # sincronia por trechos: cada pedaco tem seu atraso
            fi, ff, di = trechos
            tt = tt - atraso                        # atraso = ajuste fino somado ao mapa
            k = np.clip(np.searchsorted(fi, tt, side="right") - 1, 0, len(fi) - 1)
            dentro = (tt >= fi[k]) & (tt < ff[k])
            s = (di[k] + (tt - fi[k]) * atempo) * core.ENV_RATE
        else:
            s = (tt - atraso) * atempo * core.ENV_RATE
        idx = np.floor(s).astype(np.int64)
        a = idx[:-1]
        b = np.maximum(idx[1:], a + 1)
        ok = (b > 0) & (a < n) & dentro[:-1] & dentro[1:]
        a = np.clip(a, 0, n - 1)
        b = np.clip(b, 1, n)
        b = np.maximum(b, a + 1)
        inter = np.empty(2 * w, np.int64)
        inter[0::2] = a
        inter[1::2] = b
        mn = np.minimum.reduceat(vmin, inter)[0::2]
        mx = np.maximum.reduceat(vmax, inter)[0::2]
        return mn, mx, ok

    def _faixa(self, p, dados, escala, atraso, atempo, y0, h, cor, rotulo, trechos=None, fades=None, limite=None,
               deriva=None):
        w = self.width()
        p.fillRect(0, y0, w, h, QColor(22, 22, 22))
        p.setPen(QColor(50, 50, 50))
        p.drawLine(0, y0, w, y0)
        meio = y0 + h / 2.0
        amp = h / 2.0 - 4
        if dados is None:
            p.setPen(QColor(120, 120, 120))
            p.drawText(10, int(meio), tr("(sem onda - %s)") % rotulo)
            return
        vmin, vmax, n = dados
        mn, mx, ok = self._extremos(vmin, vmax, n, atraso, atempo, w, trechos, deriva)
        g = None
        if fades and (fades[0] or fades[1]) or limite:          # musica: o volume das pontas e o fim do video
            tt = self.t0 + (np.arange(w) + 0.5) / self.pps
            g = musica.ganho_fades(tt, *(fades or (None, None)))
            if limite:
                g = np.where(tt < limite, g, 0.0)
            ok = ok & (g > 0.002)
        p.setPen(cor)
        for x in range(w):
            if not ok[x]:
                continue
            k = float(g[x]) if g is not None else 1.0
            ya = int(meio - float(mx[x]) * k * escala * amp)
            yb = int(meio - float(mn[x]) * k * escala * amp)
            p.drawLine(x, ya, x, max(yb, ya + 1))
        p.setPen(QColor(220, 220, 220))
        p.drawText(8, y0 + 14, rotulo)

    def _regua(self, p, w):
        p.fillRect(0, 0, w, self.TOPO, QColor(36, 36, 36))
        passos = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
        alvo = 90.0 / self.pps
        passo = next((x for x in passos if x >= alvo), passos[-1])
        t = math.floor(self.t0 / passo) * passo
        fim = self.t0 + w / self.pps + passo
        while t <= fim:
            x = int((t - self.t0) * self.pps)
            p.setPen(QColor(110, 110, 110))
            p.drawLine(x, self.TOPO - 6, x, self.TOPO)
            p.setPen(QColor(200, 200, 200))
            p.drawText(x + 3, self.TOPO - 7, fmt_tempo(t))
            t += passo

    def _desenhar_emendas(self, p, w, fh):
        y0 = self.TOPO + fh                                    # faixa da dublagem
        for i, e in enumerate(self.emendas):
            x1, x2 = self._x_de(e["t"]), self._x_de(e["t"] + e["silencio"])
            if x2 < -40 or x1 > w + 40:
                continue
            sel = i == self.emenda_sel
            alto = e.get("som") == "alto"
            if x2 - x1 >= 1 and not self.originais:            # o silencio inserido aparece como uma faixa
                p.fillRect(int(x1), y0, max(1, int(x2 - x1)), fh, QColor(230, 70, 70, 60))   # (1.6.8: ou azul)
            cor = QColor(255, 215, 60) if sel else (QColor(255, 130, 40) if alto else QColor(230, 70, 70))
            p.setPen(cor)
            for x in {int(x1), int(x2)}:
                p.drawLine(x, y0 + 2, x, y0 + fh - 2)
                if sel:
                    p.drawLine(x + 1, y0 + 2, x + 1, y0 + fh - 2)
            quantia = e["silencio"] - e["remocao"]
            texto = ("! " if alto else "") + fmt_quantia(quantia)
            p.drawText(int(x1) + 4, y0 + fh - 8, texto)
            if sel:                                            # alca no topo para mostrar que se pode arrastar
                p.fillRect(int(x1) - 3, y0 + 2, 7, 5, cor)

    def _desenhar_cabeca(self, p, w, h):
        if self.cabeca is None:
            return
        x = int(self._x_de(self.cabeca))
        if not -10 <= x <= w + 10:
            return
        p.setPen(QColor(0, 200, 255))
        p.drawLine(x, 0, x, h)
        p.setBrush(QColor(0, 200, 255))
        p.drawPolygon(QPolygon([QPoint(x - 5, 0), QPoint(x + 5, 0), QPoint(x, 8)]))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def paintEvent(self, ev):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor(18, 18, 18))
        fh = self._altura_faixa()
        self._faixa(p, self.ref, self.escala_ref, 0.0, 1.0, self.TOPO, fh, QColor(70, 190, 110), self.rot_ref)
        if self.trechos is not None:
            rot = tr("%s   (sincronia por trechos: %d trechos, ajuste %+d ms)") % (
                self.rot_dub, len(self.trechos[0]), int(round(self.atraso * 1000)))
        else:
            rot = tr("%s   (atraso %+d ms)") % (self.rot_dub, int(round(self.atraso * 1000)))
        self._faixa(p, self.dub, self.escala_dub, self.atraso, self.atempo, self.TOPO + fh, fh,
                    QColor(240, 160, 60), rot, self.trechos, self.fades, self.limite_dub, self.deriva)
        self._desenhar_originais(p, w, fh)
        self._regua(p, w)
        x0 = int((0 - self.t0) * self.pps)         # marca do tempo zero
        if 0 <= x0 < w:
            p.setPen(QColor(90, 90, 160))
            p.drawLine(x0, self.TOPO, x0, h)
        self._desenhar_emendas(p, w, fh)
        if self._mouse_x is not None:
            p.setPen(QColor(255, 255, 255))
            x = int(self._mouse_x)
            p.drawLine(x, self.TOPO, x, h)
            p.drawText(min(x + 6, w - 70), h - 6, fmt_tempo(self.t0 + self._mouse_x / self.pps))
        self._desenhar_cabeca(p, w, h)
        p.end()

    # ---- mouse
    def _emenda_em(self, x):
        """Indice da emenda cuja linha esta a poucos pixels de x (-1 = nenhuma)."""
        melhor, dist = -1, self.MARGEM_CLIQUE + 1.0
        for i, e in enumerate(self.emendas):
            for t in (e["t"], e["t"] + e["silencio"]):
                d = abs(self._x_de(t) - x)
                if d < dist:
                    melhor, dist = i, d
        return melhor

    def _posicionar_cabeca(self, x):
        self.cabeca = max(0.0, self._t_de(x))
        self.cabeca_movida.emit(self.cabeca)

    def mousePressEvent(self, ev):
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        x, y = ev.position().x(), ev.position().y()
        if y <= self.TOPO:                                    # regua: de onde se ouve
            self._arraste = {"modo": "cabeca"}
            self._posicionar_cabeca(x)
            self.update()
            return
        i = self._emenda_em(x)
        if i >= 0:
            self.emenda_sel = i
            self.emenda_selecionada.emit(i)
            self._arraste = {"modo": "emenda", "i": i, "dt": self._t_de(x) - self.emendas[i]["t"]}
            self.arraste_comecou.emit()
            self.update()
            return
        em_dub = self.dub is not None and y > self.TOPO + self._altura_faixa()
        mods = ev.modifiers()
        if em_dub and self.emendas and mods & Qt.KeyboardModifier.ControlModifier:
            self._arraste = {"modo": "segmento", "x0": x, "t_clique": self._t_de(x),
                             "so_este": not mods & Qt.KeyboardModifier.ShiftModifier}
            self.arraste_comecou.emit()
        elif em_dub:
            self._arraste = {"modo": "dub", "x0": x, "t0": self.t0, "atraso0": self.atraso}
            self.arraste_comecou.emit()
        else:
            self._arraste = {"modo": "pan", "x0": x, "t0": self.t0, "atraso0": self.atraso}

    def mouseMoveEvent(self, ev):
        x, y = ev.position().x(), ev.position().y()
        self._mouse_x = x
        a = self._arraste
        if a:
            modo, dx = a["modo"], (x - a.get("x0", x)) / self.pps
            if modo == "pan":
                self.t0 = a["t0"] - dx
            elif modo == "dub":
                self.atraso_arrastado.emit(int(round((a["atraso0"] + dx) * 1000)))
            elif modo == "emenda":
                self.emenda_arrastada.emit(a["i"], self._t_de(x) - a["dt"])
            elif modo == "segmento":
                self.segmento_arrastado.emit(a["t_clique"], dx, a["so_este"])
            elif modo == "cabeca":
                self._posicionar_cabeca(x)
        else:
            i = self._emenda_em(x) if y > self.TOPO else -1
            self.setCursor(Qt.CursorShape.SplitHCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            if i >= 0:
                e = self.emendas[i]
                self.setToolTip(tr("Emenda %d em %s: %s") % (i + 1, fmt_tempo_ms(e["t"]),
                                                             fmt_quantia(e["silencio"] - e["remocao"])))
            else:
                self.setToolTip("")
        self.update()

    def mouseReleaseEvent(self, ev):
        a, self._arraste = self._arraste, None
        if a:
            self.arraste_terminou.emit(a["modo"])

    def leaveEvent(self, ev):
        self._mouse_x = None
        self.update()

    def wheelEvent(self, ev):
        x = ev.position().x()
        f = 1.25 if ev.angleDelta().y() > 0 else 0.8
        tx = self.t0 + x / self.pps
        self.pps = min(800.0, max(0.02, self.pps * f))
        self.t0 = tx - x / self.pps
        self.update()

    def keyPressEvent(self, ev):
        mods = ev.modifiers()
        if ev.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.emenda_sel >= 0:
            passo = 0.1 if mods & Qt.KeyboardModifier.ShiftModifier else \
                (0.001 if mods & Qt.KeyboardModifier.ControlModifier else 0.01)
            self.emenda_empurrada.emit(self.emenda_sel, passo if ev.key() == Qt.Key.Key_Right else -passo)
            ev.accept()
            return
        if ev.key() == Qt.Key.Key_Space:
            self.tocar_pedido.emit()
            ev.accept()
            return
        super().keyPressEvent(ev)

    def contextMenuEvent(self, ev):
        x = ev.pos().x()
        self.menu_pedido.emit(self._t_de(x), self._emenda_em(x), ev.globalPos())


# ============================================================ ouvir a previa
class ReprodutorAudio(QObject):
    """
    Toca a previa (EternalDub_audio.Previa) na placa de som, em tempo real.

    Uma linha de execucao propria gera o audio (FFmpeg + montador) e o poe numa fila; um temporizador da
    interface passa os blocos para a placa de som (QAudioSink) conforme ela tem espaco. A posicao que se
    mostra na onda e o que a placa de som JA TOCOU, nao o que foi gerado.

    `fabrica_saida` existe para os testes (uma saida falsa, sem placa de som).
    """
    posicao = Signal(float)         # tempo do filme (s) que esta tocando agora
    terminou = Signal()             # chegou ao fim sozinho
    falhou = Signal(str)
    mudou = Signal(bool)            # True: comecou a tocar; False: parou

    TAXA = 48000
    BYTES_POR_SEGUNDO = TAXA * 2 * 2          # 16 bits, estereo

    def __init__(self, fabrica_saida=None, parent=None):
        super().__init__(parent)
        self._fabrica = fabrica_saida or self._saida_qt
        self._volume = 1.0
        self._saida = self._io = self._thread = self._cancelar = self._fila = None
        self._t_ini = 0.0
        self._gravados = 0
        self._pendente = b""
        self._fim = False
        self._timer = QTimer(self)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self._bombear)

    def _saida_qt(self):
        if not TEM_AUDIO:
            raise RuntimeError(tr("Esta instalação do Qt não tem suporte a áudio (QtMultimedia)."))
        dispositivo = QMediaDevices.defaultAudioOutput()
        if dispositivo.isNull():
            raise RuntimeError(tr("Não encontrei nenhuma saída de áudio."))
        formato = QAudioFormat()
        formato.setSampleRate(self.TAXA)
        formato.setChannelCount(2)
        formato.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not dispositivo.isFormatSupported(formato):
            raise RuntimeError(tr("A saída de áudio não aceita 48 kHz estéreo de 16 bits."))
        saida = QAudioSink(dispositivo, formato)
        saida.setBufferSize(self.BYTES_POR_SEGUNDO // 2)          # 0,5 s: pouca demora ao parar ou mudar o ponto
        return saida

    def tocando(self):
        return self._saida is not None

    def tempo_atual(self):
        """Tempo do filme (s) que esta tocando (o ponto de partida, se nao estiver tocando)."""
        if self._saida is None:
            return self._t_ini
        return self._t_ini + self._saida.processedUSecs() / 1e6

    def definir_volume(self, v):
        self._volume = max(0.0, min(1.0, float(v)))
        if self._saida is not None:
            self._saida.setVolume(self._volume)

    def tocar(self, fabrica_previa, t_ini):
        """fabrica_previa(cancelar) -> previa_audio.Previa. Comeca do tempo t_ini do filme."""
        self.parar(silencioso=True)
        self._t_ini, self._gravados, self._pendente, self._fim = float(t_ini), 0, b"", False
        try:
            self._saida = self._fabrica()
            self._saida.setVolume(self._volume)
            self._io = self._saida.start()
        except Exception as e:
            self._saida = self._io = None
            self.falhou.emit(str(e))
            return False
        cancelar, fila = threading.Event(), queue.Queue(maxsize=24)        # 24 x 0,25 s = 6 s de folga
        self._cancelar, self._fila = cancelar, fila

        def produzir():
            def colocar(item):
                while not cancelar.is_set():
                    try:
                        fila.put(item, timeout=0.1)
                        return
                    except queue.Full:
                        continue
            try:
                fabrica_previa(cancelar).executar(lambda x: colocar(("pcm", previa_audio.para_pcm16_estereo(x))))
                colocar(("fim", None))
            except core.Cancelado:
                pass
            except Exception:
                colocar(("erro", traceback.format_exc()))
        self._thread = threading.Thread(target=produzir, daemon=True)
        self._thread.start()
        self._timer.start()
        self.mudou.emit(True)
        return True

    def parar(self, silencioso=False):
        """Para e devolve o tempo do filme em que parou."""
        t = self.tempo_atual()
        self._timer.stop()
        if self._cancelar is not None:
            self._cancelar.set()
        if self._saida is not None:
            try:
                self._saida.stop()
            except Exception:
                pass
        estava = self._saida is not None
        self._saida = self._io = self._fila = self._cancelar = None
        self._t_ini = t
        if estava and not silencioso:
            self.mudou.emit(False)
        return t

    def _bombear(self):
        if self._saida is None:
            return
        while True:                                               # fila -> placa de som, enquanto couber
            if not self._pendente:
                try:
                    tipo, dado = self._fila.get_nowait()
                except queue.Empty:
                    break
                if tipo == "erro":
                    self.parar()
                    linhas = dado.strip().splitlines()
                    self.falhou.emit(linhas[-1] if linhas else tr("Erro ao tocar."))
                    return
                if tipo == "fim":
                    self._fim = True
                    break
                self._pendente = dado
            livre = int(self._saida.bytesFree())
            livre -= livre % 4                     # so quadros inteiros (16 bits x 2 canais = 4 bytes)
            if livre <= 0:
                break
            n = self._io.write(self._pendente[:livre])
            n = int(n) if n and n > 0 else 0
            self._gravados += n
            self._pendente = self._pendente[n:]
            if n == 0:
                break
        processado = self._saida.processedUSecs() / 1e6
        self.posicao.emit(self._t_ini + processado)
        if self._fim and not self._pendente and self._fila.empty():
            tocado_tudo = processado >= self._gravados / self.BYTES_POR_SEGUNDO - 0.02
            if tocado_tudo or self._saida.state() == QAudio.State.IdleState:
                self.parar(silencioso=True)
                self.mudou.emit(False)
                self.terminou.emit()


# ============================================================ desfazer / refazer
class Historico:
    """
    Pilha de estados de sincronia (atraso, velocidade, trechos e, numa musica, as pontas e a fita medidas) de uma
    dublagem, para Desfazer e Refazer.
    """
    LIMITE = 100

    def __init__(self):
        self.passado, self.futuro = [], []

    @staticmethod
    def estado(d):
        return (d.atraso_ms, d.atempo, copy.deepcopy(d.trechos), d.status, d.modo_velocidade,
                copy.deepcopy(d.fade_entrada), copy.deepcopy(d.fade_saida), d.pontas_sinc,
                d.seguir_fita, copy.deepcopy(d.deriva), d.fita_sinc,
                d.tipo, d.seguir_pontas, d.pontas_modo, copy.deepcopy(d.relatorio), copy.deepcopy(d.pontas_info),
                bool(getattr(d, "ao_vivo", False)))

    @staticmethod
    def aplicar(d, e):
        d.atraso_ms, d.atempo, d.trechos, d.status = e[0], e[1], copy.deepcopy(e[2]), e[3]
        if len(e) > 4:
            d.modo_velocidade, d.fade_entrada, d.fade_saida, d.pontas_sinc = \
                e[4], copy.deepcopy(e[5]), copy.deepcopy(e[6]), e[7]
        if len(e) > 8:
            d.seguir_fita, d.deriva, d.fita_sinc = e[8], copy.deepcopy(e[9]), e[10]
        if len(e) > 11:                              # 1.6
            d.tipo, d.seguir_pontas, d.pontas_modo, d.relatorio = e[11], e[12], e[13], copy.deepcopy(e[14])
        if len(e) > 15:                              # 1.6.7
            d.pontas_info = copy.deepcopy(e[15])
        if len(e) > 16:                              # 1.7
            d.ao_vivo = bool(e[16])

    def guardar(self, d):
        self.passado.append(self.estado(d))
        del self.passado[:-self.LIMITE]
        self.futuro.clear()

    def desfazer(self, d):
        if not self.passado:
            return False
        self.futuro.append(self.estado(d))
        self.aplicar(d, self.passado.pop())
        return True

    def refazer(self, d):
        if not self.futuro:
            return False
        self.passado.append(self.estado(d))
        self.aplicar(d, self.futuro.pop())
        return True


# ============================================================ escolher quais faixas adicionar
class EscolherFaixas(QDialog):
    """Lista as faixas de audio (dublagens) ou de legenda de um arquivo para a pessoa marcar quais quer."""

    def __init__(self, arquivo, idiomas_filme=(), parent=None, tipo="audio"):
        super().__init__(parent)
        legenda = tipo == "subtitle"
        self.setWindowTitle(tr("Quais legendas deste arquivo você quer adicionar?") if legenda else
                            tr("Quais faixas deste arquivo você quer usar como música?") if tipo == "musica" else
                            tr("Quais faixas deste arquivo são dublagens?"))
        self.resize(560, 300)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(os.path.basename(arquivo.caminho) + "\n" +
                             (tr("Marque as legendas que você quer adicionar:") if legenda else
                              tr("Marque as faixas de áudio que você quer adicionar:"))))
        self.lista = QListWidget()
        faixas = arquivo.legendas if legenda else arquivo.audios
        if legenda:     # pre-marca as legendas PT-BR
            marcar = {f.pos for f in faixas if core.eh_ptbr(f.idioma, f.titulo)} or {0}
        else:           # pre-marca os idiomas que o filme ainda nao tem (ex.: as faixas em portugues da fonte antiga)
            marcar = {f.pos for f in faixas if f.idioma and f.idioma not in idiomas_filme} or {0}
        for f in faixas:
            texto = tr("faixa %d:  %s") % (f.pos, f.rotulo())
            if legenda and f.forcada():
                texto += "  [" + tr("forçada") + "]"
            it = QListWidgetItem(texto)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if f.pos in marcar else Qt.CheckState.Unchecked)
            it.setData(Qt.ItemDataRole.UserRole, f.pos)
            self.lista.addItem(it)
        lay.addWidget(self.lista)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def escolhidas(self):
        return [self.lista.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lista.count())
                if self.lista.item(i).checkState() == Qt.CheckState.Checked]


# ============================================================ idioma de uma faixa
class CampoIdioma(QComboBox):
    """
    Escolha do idioma de uma faixa: os mais comuns pelo nome, ou qualquer codigo de 3 letras digitado (ISO 639-2).
      vazio:  texto de uma primeira opcao "ainda nao escolhido" (codigo() devolve '' enquanto ela estiver escolhida);
      manter: texto de uma opcao "manter o idioma que cada faixa ja tem" (codigo() devolve '*').
    """
    mudou = Signal(str)

    def __init__(self, codigo="", parent=None, vazio=None, manter=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setMinimumWidth(230)
        if vazio:
            self.addItem(vazio, "")
        if manter:
            self.addItem(manter, "*")
        for c, n in core.IDIOMAS:
            self.addItem("%s — %s" % (c, tr(n)), c)
        self.setToolTip(tr("Idioma gravado na faixa (o player mostra o nome e escolhe a faixa por ele). Escolha na "
                           "lista ou digite um código de 3 letras: por, eng, spa..."))
        self.definir(codigo)
        self.activated.connect(lambda *_: self.mudou.emit(self.codigo()))
        self.lineEdit().editingFinished.connect(lambda: self.mudou.emit(self.codigo()))

    def definir(self, codigo):
        """Mostra o idioma `codigo` ('' = a opcao vazia, se houver; '*' = manter)."""
        self.blockSignals(True)
        c = codigo if codigo in ("", "*") else core.normalizar_idioma(codigo)
        i = self.findData(c)
        if i >= 0:
            self.setCurrentIndex(i)
        else:
            self.setEditText(c)
        self.blockSignals(False)

    def codigo(self):
        """'' se nada foi escolhido, '*' se "manter", senao o codigo de 3 letras."""
        texto = self.currentText().strip()
        i = self.findText(texto)
        if i >= 0:
            return self.itemData(i) or ""
        c = core.normalizar_idioma(texto.split("—")[0].strip())
        return c if c != "und" or texto.lower().startswith("und") else ""


class EscolherIdioma(QDialog):
    """Pergunta o idioma de uma faixa (CampoIdioma)."""

    def __init__(self, codigo, texto, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Idioma"))
        lay = QVBoxLayout(self)
        rotulo = QLabel(texto)
        rotulo.setWordWrap(True)
        lay.addWidget(rotulo)
        self.campo = CampoIdioma(codigo or "und", self)
        lay.addWidget(self.campo)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def codigo(self):
        return self.campo.codigo() or "und"


# ============================================================ assistente de entrada (1.6)
class AssistenteEntrada(QDialog):
    """
    Aparece SEMPRE que um audio e adicionado (botao, menu ou arrastando). A pessoa diz, sem o programa adivinhar:
      [A] Dublagem / Voiceover   ou   [B] Musica / Track musical      (EternalDub_fluxo: cada um tem as suas regras)
      o IDIOMA da faixa (e, numa musica, se o som original do clipe leva o mesmo, quando ele esta sem idioma);
      numa musica, o que fazer no comeco e no fim (preservar a master ou seguir o clipe).
    O botao Adicionar so acende com o fluxo e o idioma escolhidos. escolha() devolve o que foi decidido.
    Nada e lembrado de uma vez para a outra: cada faixa e uma decisao (um idioma "de costume" errado numa musica
    seria tao ruim quanto o und).
    """

    def __init__(self, arquivos, filme=None, parent=None, fluxo_inicial=None, ref_sem_idioma=False):
        super().__init__(parent)
        self.setWindowTitle(tr("Assistente de entrada"))
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        nomes = [os.path.basename(a.caminho) for a in arquivos]
        if len(nomes) > 4:
            nomes = nomes[:4] + [tr("... e mais %d") % (len(arquivos) - 4)]
        cab = QLabel("<b>" + tr("Como este áudio deve ser tratado?") + "</b><br>" + "<br>".join(nomes))
        cab.setTextFormat(Qt.TextFormat.RichText)
        cab.setWordWrap(True)
        lay.addWidget(cab)
        self.grupo = QButtonGroup(self)
        self.opcoes = {}
        textos = (
            (fluxo.DUBLAGEM, tr("[A]  Dublagem / Voiceover"),
             tr("Fala por cima de um filme: as vozes são outras, só a música e os efeitos são os mesmos. Medição pelo "
                "som em comum, corte por segmentos com as emendas em pausas da fala, ajuste de pausas e de "
                "velocidade (mantendo o tom ou como fita).")),
            (fluxo.MUSICA, tr("[B]  Música / Track musical"),
             tr("A mesma gravação do vídeo, em alta qualidade: a master de CD ou LP de um videoclipe, ou um áudio "
                "melhor de um show. Alinhamento amostra a amostra guiado pelo som do vídeo, cortes só onde o vídeo foi "
                "editado de verdade, velocidade corrigida como fita, e a master copiada sem alterações sempre que "
                "possível.")))
        self.caixa_b = None
        for chave, titulo, descricao in textos:
            caixa = QGroupBox()
            lc = QVBoxLayout(caixa)
            rb = QRadioButton(titulo)
            fonte = rb.font()
            fonte.setBold(True)
            fonte.setPointSize(fonte.pointSize() + 1)
            rb.setFont(fonte)
            texto = QLabel(descricao)
            texto.setWordWrap(True)
            lc.addWidget(rb)
            lc.addWidget(texto)
            if chave == fluxo.MUSICA:                      # 1.7: e um videoclipe ou um show ao vivo?
                self.sub = QWidget()
                ls = QVBoxLayout(self.sub)
                ls.setContentsMargins(24, 4, 0, 0)
                ls.addWidget(QLabel("<b>" + tr("É uma versão ao vivo?") + "</b>"))
                self.grupo_vivo = QButtonGroup(self)
                self.rb_clipe = QRadioButton(tr("Não: videoclipe. A gravação de estúdio (master de CD, LP, FLAC) no "
                                                "lugar do som do clipe."))
                self.rb_vivo = QRadioButton(tr("Sim: show / ao vivo. A MESMA apresentação do vídeo, com um áudio "
                                               "melhor (remasterizado, da mesa de som, do rádio, de um disco ao vivo)."))
                for rb_ in (self.rb_clipe, self.rb_vivo):
                    self.grupo_vivo.addButton(rb_)
                    ls.addWidget(rb_)
                self.lbl_vivo = QLabel(tr("Num show, cada trecho só usa o áudio do show onde a forma de onda prova que "
                                          "ele está ali; onde o vídeo tem outra coisa (abertura da TV, entrevistas, "
                                          "intervalos, músicas que o áudio do show não tem), fica o som do próprio "
                                          "vídeo. Os textos falam de vídeo e de show, não de clipe."))
                self.lbl_vivo.setWordWrap(True)
                self.lbl_vivo.setStyleSheet("color: gray;")
                ls.addWidget(self.lbl_vivo)
                lc.addWidget(self.sub)
                self.grupo_vivo.buttonToggled.connect(lambda *_: self._atualizar())
            lay.addWidget(caixa)
            self.grupo.addButton(rb)
            self.opcoes[chave] = rb
        g = QGridLayout()
        com_idioma = [f.idioma for a in arquivos for f in a.audios]
        todas_tem = bool(com_idioma) and all(core.idioma_definido(c) for c in com_idioma)
        manter = tr("manter o de cada faixa (%s)") % ", ".join(sorted({core.normalizar_idioma(c) for c in com_idioma})) \
            if todas_tem else None
        self.idioma = CampoIdioma("*" if todas_tem else "", self, vazio=None if todas_tem else tr("— escolha o idioma —"),
                                  manter=manter)
        g.addWidget(QLabel(tr("Idioma desta faixa:")), 0, 0)
        g.addWidget(self.idioma, 0, 1)
        self.chk_clipe = QCheckBox(tr("Usar o mesmo idioma no som original do clipe (ele está sem idioma)"))
        self.chk_clipe.setChecked(True)
        self.chk_clipe.setVisible(False)
        self._ref_sem_idioma = bool(ref_sem_idioma)
        g.addWidget(self.chk_clipe, 1, 1)
        self.lbl_pontas = QLabel(tr("Começo e fim da música:"))
        self.pontas = QComboBox()
        for chave, texto in MODOS_PONTAS:
            self.pontas.addItem(tr(texto), chave)
        self.pontas.setToolTip(tr("Preservar a master: ela entra inteira; só onde o VÍDEO a corta (ele começa no meio "
                                  "dela, ou acaba antes) a música aparece ou some como no clipe.\nSeguir sempre: a "
                                  "música aparece e some junto com o clipe, mesmo onde a master continuaria (por "
                                  "exemplo, sob a vinheta da TV)."))
        g.addWidget(self.lbl_pontas, 2, 0)
        g.addWidget(self.pontas, 2, 1)
        self.chk_preservar = QCheckBox(tr("Onde o áudio do show não tem o trecho do vídeo (abertura da TV, entrevistas, "
                                          "intervalos), usar o som do próprio vídeo"))
        self.chk_preservar.setChecked(True)
        self.chk_preservar.setToolTip(tr("Desmarcado, esses trechos ficam em silêncio na faixa do show."))
        g.addWidget(self.chk_preservar, 3, 0, 1, 2)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Adicionar"))
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        self.grupo.buttonToggled.connect(lambda *_: self._atualizar())
        self.idioma.mudou.connect(lambda *_: self._atualizar())
        self.idioma.currentIndexChanged.connect(lambda *_: self._atualizar())
        self.idioma.editTextChanged.connect(lambda *_: self._atualizar())
        if fluxo_inicial in self.opcoes:
            self.opcoes[fluxo_inicial].setChecked(True)
        self._atualizar()

    def fluxo_escolhido(self):
        return next((k for k, rb in self.opcoes.items() if rb.isChecked()), None)

    def ao_vivo(self):
        """True (show), False (videoclipe) ou None (ainda nao respondido)."""
        if self.rb_vivo.isChecked():
            return True
        return False if self.rb_clipe.isChecked() else None

    def _atualizar(self):
        f = self.fluxo_escolhido()
        musica_ = f == fluxo.MUSICA
        vivo = self.ao_vivo() if musica_ else None
        self.sub.setVisible(musica_)
        for w in (self.lbl_pontas, self.pontas):
            w.setVisible(musica_ and vivo is not None)
        self.chk_preservar.setVisible(musica_ and vivo is True)
        self.chk_clipe.setVisible(musica_ and vivo is not None and self._ref_sem_idioma)
        # os textos que dependem de ser videoclipe ou show
        self.lbl_pontas.setText(tr("Começo e fim do show:") if vivo else tr("Começo e fim da música:"))
        self.chk_clipe.setText(tr("Usar o mesmo idioma no som original do vídeo (ele está sem idioma)") if vivo else
                               tr("Usar o mesmo idioma no som original do clipe (ele está sem idioma)"))
        antes = i18n.em_show()
        i18n.definir_show(bool(vivo))
        for k in range(self.pontas.count()):
            self.pontas.setItemText(k, tr(dict(MODOS_PONTAS)[self.pontas.itemData(k)]))
        i18n.definir_show(antes)
        pronto = bool(f) and bool(self.idioma.codigo()) and (not musica_ or vivo is not None)
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setEnabled(pronto)

    def escolha(self):
        """
        {"fluxo", "idioma" ('*' = o de cada faixa), "pontas", "idioma_no_clipe", "ao_vivo" (1.7: show),
         "preservar" (1.7: no show, o som do video onde o audio do show nao tem o trecho)}.
        """
        f = self.fluxo_escolhido()
        vivo = f == fluxo.MUSICA and bool(self.ao_vivo())
        return {"fluxo": f, "idioma": self.idioma.codigo(), "pontas": self.pontas.currentData() or "auto",
                "idioma_no_clipe": f == fluxo.MUSICA and self._ref_sem_idioma and self.chk_clipe.isChecked(),
                "ao_vivo": vivo, "preservar": bool(self.chk_preservar.isChecked()) if vivo else True}


# ============================================================ editar uma legenda externa
class _PreviaCalculada:
    """Uma previa calculada de uma vez (fn() -> mono float32 a 48 kHz), entregue ao ReprodutorAudio em blocos."""

    def __init__(self, fn, cancelar):
        self.fn, self.cancelar = fn, cancelar

    def executar(self, saida):
        x = self.fn()
        passo = int(previa_audio.SR_PREVIA * previa_audio.BLOCO_S)
        for i in range(0, len(x), passo):
            if self.cancelar.is_set():
                raise core.Cancelado()
            saida(x[i:i + passo])


class PerguntarCamadas(QDialog):
    """
    1.6.3: os trechos em que o som do clipe tem algo que a master nao tem (core.falas_da_musica). A pessoa ouve cada
    um (como vai ficar e como e no clipe), marca o que deve ficar na musica e escolhe se a master e abaixada como o
    clipe faz. resultado() -> ({indice: manter}, abaixar).
    """

    def __init__(self, film, d, res, ferr, parent=None):
        super().__init__(parent)
        self.setWindowTitle("%s - %s" % (NOME_APP, tr("Falas e sons do clipe")))
        self.setMinimumWidth(1000)
        self.film, self.res, self.ferr = film, res, ferr
        self.d = core.Dublagem(**vars(d))                       # copia com as camadas achadas (a previa usa)
        self.d.camadas = {k: v for k, v in res.items() if k != "novos"}
        self.d.camadas["trechos"] = [dict(t) for t in res.get("trechos") or []]   # (a previa usa o modo escolhido)
        self.player = ReprodutorAudio(parent=self)
        self.player.falhou.connect(lambda e: self.lbl_estado.setText(tr("Não consegui tocar: %s") % e))
        self.player.mudou.connect(lambda tocando: self.b_parar.setEnabled(tocando))
        lay = QVBoxLayout(self)
        topo = QLabel(tr("\"%s\": o som do clipe tem, nestes trechos, algo que a master não tem (uma fala, um anúncio, "
                         "um efeito...). Marque o que deve ficar na música.\n\nComo camadas: a master continua "
                         "EMBAIXO e só a fala do clipe entra POR CIMA (a música e o chiado do clipe são tirados dela). "
                         "Fora dos trechos marcados, a música continua cópia exata da master.") % d.nome)
        topo.setWordWrap(True)
        lay.addWidget(topo)
        trechos = res.get("trechos") or []
        self.tab = QTableWidget(len(trechos), 6)
        self.tab.setHorizontalHeaderLabels([tr("Manter"), tr("Trecho"), tr("O que tem"), tr("A música no clipe"),
                                            tr("Antes da música"), tr("Ouvir")])
        self.tab.verticalHeader().setVisible(False)
        self.tab.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tab.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.marcas = []
        self.modos = {}                                       # 1.6.5: inteiro / so a voz, antes de a musica entrar
        curto = core.fmt_tempo_curto
        algum_decidido = any(t.get("decidido") for t in trechos)
        for i, t in enumerate(trechos):
            chk = QCheckBox()
            chk.setChecked(bool(t.get("manter")))
            self.marcas.append(chk)
            caixa = QWidget()
            lc = QHBoxLayout(caixa)
            lc.setContentsMargins(8, 0, 0, 0)
            lc.addWidget(chk)
            self.tab.setCellWidget(i, 0, caixa)
            texto = tr("%s a %s (%.1f s)") % (curto(t["ini"]), curto(t["fim"]), t["fim"] - t["ini"])
            if algum_decidido and not t.get("decidido"):
                texto += "  " + tr("[novo]")
            self.tab.setItem(i, 1, QTableWidgetItem(texto))
            if t.get("inteiro_s"):
                oque = tr("o som do clipe antes de a música entrar")
                if not t.get("antes") and t["fim"] > float(t["inteiro_s"]) + 0.5:
                    oque += " " + tr("+ a fala por cima da música depois")
            elif t.get("claro"):
                oque = tr("som forte que a master não tem (provável fala)")
            else:
                oque = tr("som fraco (pode ser ruído, plateia ou outra mixagem)")
            item = QTableWidgetItem(oque)
            item.setToolTip(oque)
            self.tab.setItem(i, 2, item)
            if t.get("curva"):
                vol = tr("abaixada até %.0f dB (%s a %s)") % (t["abaixa_db"], curto(t["ini_r"]), curto(t["fim_r"]))
            else:
                vol = tr("no volume normal")
            self.tab.setItem(i, 3, QTableWidgetItem(vol))
            if t.get("inteiro_s"):
                cmb = QComboBox()
                cmb.addItem(tr("Inteiro"), "inteiro")
                cmb.addItem(tr("Só a voz"), "voz")
                cmb.setCurrentIndex(1 if t.get("modo") == "voz" else 0)
                cmb.setToolTip(tr("Antes de a música entrar (a master ainda não toca): \"Inteiro\" põe o som do clipe "
                                  "como ele é; \"Só a voz\" isola a voz e tira o fundo e o chiado. Ouça os dois em "
                                  "\"Como vai ficar\"."))
                cmb.currentIndexChanged.connect(lambda _x, k=i, c=cmb: self._mudar_modo(k, c.currentData()))
                self.modos[i] = cmb
                self.d.camadas["trechos"][i]["modo"] = cmb.currentData()
                self.tab.setCellWidget(i, 4, cmb)
            else:
                self.tab.setItem(i, 4, QTableWidgetItem("-"))
            botoes = QWidget()
            lb = QHBoxLayout(botoes)
            lb.setContentsMargins(2, 0, 2, 0)
            b1 = QPushButton(tr("Como vai ficar"))
            b1.clicked.connect(lambda *_, k=i: self._ouvir(k, "resultado"))
            b2 = QPushButton(tr("No clipe"))
            b2.clicked.connect(lambda *_, k=i: self._ouvir(k, "clipe"))
            lb.addWidget(b1)
            lb.addWidget(b2)
            self.tab.setCellWidget(i, 5, botoes)
        h = self.tab.horizontalHeader()
        for c in range(6):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tab.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.tab, 1)
        self.chk_abaixar = QCheckBox(tr("Abaixar a master nesses trechos como o clipe faz (soa como na cena original)"))
        self.chk_abaixar.setToolTip(tr("Quando alguém fala, o mixador do filme costuma abaixar a música. Marcado: a "
                                       "master faz o mesmo, pela curva medida no clipe. Desmarcado: a master fica no "
                                       "volume dela e a fala entra por cima."))
        self.chk_abaixar.setChecked(bool(res.get("abaixar", True)))
        self.chk_abaixar.setVisible(any(t.get("curva") for t in trechos))
        lay.addWidget(self.chk_abaixar)
        linha = QHBoxLayout()
        self.b_parar = QPushButton(tr("Parar"))
        self.b_parar.setEnabled(False)
        self.b_parar.clicked.connect(lambda *_: self.player.parar())
        self.lbl_estado = QLabel(tr("Ouça antes de decidir: \"Como vai ficar\" é a master com a fala por cima; \"No "
                                    "clipe\" é o som original."))
        self.lbl_estado.setWordWrap(True)
        linha.addWidget(self.b_parar)
        linha.addWidget(self.lbl_estado, 1)
        lay.addLayout(linha)
        bb = QDialogButtonBox()
        self.b_manter = bb.addButton(tr("Manter os marcados"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.b_nenhum = bb.addButton(tr("Nenhum: só a master"), QDialogButtonBox.ButtonRole.DestructiveRole)
        bb.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.b_manter.clicked.connect(self.accept)
        self.b_nenhum.clicked.connect(self._nenhum)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _mudar_modo(self, i, modo):
        self.d.camadas["trechos"][i]["modo"] = modo
        self.player.parar(silencioso=True)

    def _nenhum(self):
        for chk in self.marcas:
            chk.setChecked(False)
        self.accept()

    def _ouvir(self, i, modo):
        film, d, ferr, abaixar = self.film, self.d, self.ferr, self.chk_abaixar.isChecked()
        self.lbl_estado.setText(tr("Preparando o trecho (separa a fala do clipe; leva alguns segundos)..."))

        def fabrica(cancelar):
            def calcular():
                x, _t0 = core.previa_camada(film, d, i, ferr, modo, previa_audio.SR_PREVIA, cancelar=cancelar,
                                            abaixar=abaixar)
                return x
            return _PreviaCalculada(calcular, cancelar)
        t = d.camadas["trechos"][i]
        if self.player.tocar(fabrica, max(0.0, float(t["ini_r"]) - 2.0)):
            self.lbl_estado.setText((tr("Tocando como vai ficar: %s a %s (com 2 s antes e depois).") if modo == "resultado"
                                     else tr("Tocando o som do clipe: %s a %s (com 2 s antes e depois)."))
                                    % (core.fmt_tempo_curto(t["ini_r"]), core.fmt_tempo_curto(t["fim_r"])))

    def done(self, r):
        self.player.parar(silencioso=True)
        super().done(r)

    def resultado(self):
        return {i: chk.isChecked() for i, chk in enumerate(self.marcas)}, self.chk_abaixar.isChecked()

    def modos_escolhidos(self):
        """{indice: 'inteiro' ou 'voz'} dos trechos que comecam antes de a musica entrar."""
        return {i: c.currentData() for i, c in self.modos.items()}


class EscolherExportacao(QDialog):
    """
    1.6.8: Exportar so o audio: QUAL faixa (uma faixa de audio do proprio filme, ou uma dublagem/musica ja
    sincronizada, como vai no arquivo final) e em que formato. Antes, sem uma dublagem escolhida na lista, a acao ficava
    desligada (e, no tema escuro, parecia ligada: clicava e nada acontecia).
      itens: [(rotulo, chave)];  escolhido: indice ja marcado;  formato: 'flac', 'wav' ou 'original'.
    """
    FORMATOS = (("flac", N_("FLAC (sem perdas)")), ("wav", N_("WAV")),
                ("original", N_("Formato original, cópia exata (MKA)")))

    def __init__(self, parent, itens, escolhido=0, formato="flac"):
        super().__init__(parent)
        self.setWindowTitle(tr("Exportar só o áudio"))
        self.resize(620, 0)
        self.itens = list(itens)
        lay = QVBoxLayout(self)
        texto = QLabel(tr("Grava só o áudio, sem o vídeo. O arquivo começa no instante 0 do filme: uma faixa do filme "
                          "sai como ela é; uma dublagem ou música sai sincronizada, como vai no arquivo final "
                          "(com velocidade, trechos e o áudio original onde ela não tem o trecho)."))
        texto.setWordWrap(True)
        lay.addWidget(texto)
        g = QGridLayout()
        self.cmb_faixa = QComboBox()
        for rotulo, _ in self.itens:
            self.cmb_faixa.addItem(rotulo)
        self.cmb_faixa.setCurrentIndex(max(0, min(int(escolhido), len(self.itens) - 1)))
        self.cmb_formato = QComboBox()
        for chave, rotulo in self.FORMATOS:
            self.cmb_formato.addItem(tr(rotulo), chave)
        self.cmb_formato.setCurrentIndex(max(0, self.cmb_formato.findData(formato)))
        self.lbl_formato = QLabel()
        self.lbl_formato.setWordWrap(True)
        self.lbl_formato.setStyleSheet("color: #aaa;")
        self.cmb_formato.currentIndexChanged.connect(self._explicar)
        g.addWidget(QLabel(tr("Faixa:")), 0, 0)
        g.addWidget(self.cmb_faixa, 0, 1)
        g.addWidget(QLabel(tr("Formato:")), 1, 0)
        g.addWidget(self.cmb_formato, 1, 1)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)
        lay.addWidget(self.lbl_formato)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Escolher onde salvar..."))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._explicar()

    def _explicar(self, *_):
        f = self.cmb_formato.currentData()
        self.lbl_formato.setText({
            "flac": tr("FLAC: as mesmas amostras da faixa (de uma fonte com perdas, como AC-3 ou DTS, as amostras "
                       "decodificadas dela), conferidas uma a uma."),
            "wav": tr("WAV: as mesmas amostras do FLAC, sem compressão (arquivo maior)."),
            "original": tr("Formato original: os pacotes da faixa copiados sem mudar nada (AC-3 continua AC-3). O LPCM "
                           "de DVD/Blu-ray, que o MKA não aceita como ele está, vai em FLAC com as mesmas amostras."),
        }.get(f, ""))

    def escolha(self):
        return self.itens[self.cmb_faixa.currentIndex()][1], self.cmb_formato.currentData()


class EditarLegenda(QDialog):
    """Nome, idioma, atraso e 'forcada' de uma legenda externa (o arquivo da legenda nunca e alterado)."""

    def __init__(self, leg, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Legenda"))
        self.resize(520, 0)
        lay = QVBoxLayout(self)
        origem = os.path.basename(leg.arquivo) + ("  (" + tr("faixa %d") % leg.faixa + ")" if leg.faixa else "")
        info = QLabel(origem + ("\n" + leg.detalhe if leg.detalhe else ""))
        info.setWordWrap(True)
        lay.addWidget(info)
        g = QGridLayout()
        self.nome = QLineEdit(leg.nome)
        self.nome.setPlaceholderText(tr("ex.: Português (Brasil)"))
        self.idioma = CampoIdioma(leg.idioma or "und", self)
        self.atraso = QSpinBox()
        self.atraso.setRange(-3600000, 3600000)
        self.atraso.setSingleStep(10)
        self.atraso.setSuffix(" ms")
        self.atraso.setValue(int(leg.atraso_ms))
        self.atraso.setToolTip(tr("Positivo: a legenda aparece mais tarde. Negativo: aparece mais cedo."))
        self.forcada = QCheckBox(tr("Forçada (só as falas em outro idioma; aparece mesmo com a legenda desligada)"))
        self.forcada.setChecked(bool(leg.forcada))
        g.addWidget(QLabel(tr("Nome:")), 0, 0)
        g.addWidget(self.nome, 0, 1, 1, 3)
        g.addWidget(QLabel(tr("Idioma:")), 1, 0)
        g.addWidget(self.idioma, 1, 1, 1, 2)
        g.addWidget(QLabel(tr("Atraso:")), 2, 0)
        g.addWidget(self.atraso, 2, 1)
        g.setColumnStretch(3, 1)
        lay.addLayout(g)
        lay.addWidget(self.forcada)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def aplicar(self, leg):
        leg.nome = self.nome.text().strip()
        leg.idioma = self.idioma.codigo() or core.normalizar_idioma(leg.idioma)
        leg.atraso_ms = int(self.atraso.value())
        leg.forcada = self.forcada.isChecked()


class LegendaDosTrechos(QDialog):
    """
    1.6.9: a legenda dos trechos sem dublagem. As falas vem de uma legenda que o filme (ou uma legenda externa) ja
    tem; ficam so as que caem onde a dublagem nao tem o trecho do filme (censura, corte diferente), cada uma no seu
    tempo exato. A pessoa traduz cada fala a mao, aqui mesmo (nada e traduzido sozinho).

      fontes:  core.fontes_de_legenda (de onde as falas podem vir)
      previa:  previa(modo, t0, t1) -> fabrica para ReprodutorAudio.tocar (None: sem o botao de ouvir)
      sincrono: le a legenda na hora, sem linha de execucao (testes)

    Depois de aceito: estado() e o novo d.legenda_trechos; itens/tipo/conj sao o que foi lido (para escrever).
    """
    COL_INC, COL_INI, COL_FIM, COL_ORIG, COL_TRAD = range(5)

    def __init__(self, film, d, fontes, ferr, previa=None, parent=None, sincrono=False, fabrica_saida=None):
        super().__init__(parent)
        self.setWindowTitle("%s - %s" % (NOME_APP, tr("Legenda dos trechos sem dublagem")))
        self.resize(1100, 820)
        self.film, self.d, self.ferr, self.previa, self.sincrono = film, d, ferr, previa, sincrono
        e = copy.deepcopy(d.legenda_trechos) if d.legenda_trechos else {}
        self._itens_estado = dict(e.get("itens") or {})        # {chave: {"incluir": None/bool, "traducao": str}}
        self.fontes = list(fontes)
        salva = e.get("fonte")
        if salva and self._achar_fonte(salva) is None and os.path.isfile(salva.get("arquivo") or ""):
            self.fontes.append(dict(salva, suportada=True))       # a legenda de antes saiu da lista: continua lendo
        self.itens, self.tipo, self.conj, self.buracos = [], None, None, []
        self._tarefa = None
        self._geracao = 0
        self._linha = -1
        self._preenchendo = False
        self.player = ReprodutorAudio(fabrica_saida=fabrica_saida, parent=self)
        self.player.falhou.connect(lambda m: self.lbl_estado.setText(tr("Não consegui tocar: %s") % m))

        lay = QVBoxLayout(self)
        topo = QLabel(tr("As falas de uma legenda que você já tem (a do filme, no idioma original) que caem onde "
                         "\"%s\" não tem o trecho do filme: censura, corte diferente, começo ou fim que a dublagem "
                         "não tem. Só elas entram nesta legenda, cada uma no tempo exato do filme; no resto do filme "
                         "a dublagem fala e a legenda fica vazia.\n\nTraduza cada fala à mão (nada é traduzido "
                         "sozinho). Fala marcada sem tradução: a de texto entra como está no original; a em imagem "
                         "(Blu-ray) fica de fora até ser traduzida.") % d.nome)
        topo.setWordWrap(True)
        lay.addWidget(topo)
        g = QGridLayout()
        self.cmb_fonte = QComboBox()
        self.cmb_fonte.setToolTip(tr("A legenda de onde vêm as falas (de preferência a do idioma original, completa, "
                                     "não a forçada)"))
        modelo = self.cmb_fonte.model()
        for i, f in enumerate(self.fontes):
            rot = f.get("rotulo") or os.path.basename(f.get("arquivo") or "")
            if not f.get("suportada"):
                rot += "  —  " + tr("não dá para ler (%s)") % (f.get("codec") or "?")
            self.cmb_fonte.addItem(rot, i)
            if not f.get("suportada"):
                modelo.item(self.cmb_fonte.count() - 1).setEnabled(False)
        escolhida = self._achar_fonte(salva) if salva else None
        if escolhida is None:
            auto = core.fonte_automatica(film, self.fontes, d, parent._ref_pos() if hasattr(parent, "_ref_pos")
                                         else None)
            escolhida = self.fontes.index(auto) if auto is not None else None
        if escolhida is not None:
            self.cmb_fonte.setCurrentIndex(escolhida)
        self.cmb_fonte.currentIndexChanged.connect(lambda *_: self._carregar())
        self.idioma = CampoIdioma(e.get("idioma") or "por", self)
        self.idioma.mudou.connect(lambda *_: self._atualizar_nome())
        self.ed_nome = QLineEdit(e.get("nome") or "")
        self.chk_trad = QCheckBox(tr("Faixa com a tradução: forçada e padrão (aparece sozinha, só nesses trechos)"))
        self.chk_trad.setChecked(bool(e.get("traducao", True)))
        self.chk_orig = QCheckBox(tr("Faixa com o original só nesses trechos (como está na legenda escolhida; "
                                     "imagem continua imagem)"))
        self.chk_orig.setChecked(bool(e.get("original", False)))
        g.addWidget(QLabel(tr("Falas de:")), 0, 0)
        g.addWidget(self.cmb_fonte, 0, 1, 1, 3)
        g.addWidget(QLabel(tr("Traduzir para:")), 1, 0)
        g.addWidget(self.idioma, 1, 1)
        g.addWidget(QLabel(tr("Nome da faixa:")), 1, 2)
        g.addWidget(self.ed_nome, 1, 3)
        g.setColumnStretch(3, 1)
        lay.addLayout(g)
        lay.addWidget(self.chk_trad)
        lay.addWidget(self.chk_orig)
        self.lbl_estado = QLabel("-")
        self.lbl_estado.setWordWrap(True)
        lay.addWidget(self.lbl_estado)
        self.barra = QProgressBar()                     # 1.6.10: so quando o FFmpeg precisa ler o arquivo inteiro
        self.barra.setRange(0, 0)
        self.barra.setMaximumHeight(14)
        self.barra.setTextVisible(False)
        self.barra.setVisible(False)
        lay.addWidget(self.barra)

        div = QSplitter(Qt.Orientation.Vertical)
        self.tab = QTableWidget(0, 5)
        self.tab.setHorizontalHeaderLabels([tr("Entra"), tr("Início"), tr("Fim"), tr("Original"), tr("Tradução")])
        self.tab.verticalHeader().setVisible(False)
        self.tab.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tab.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tab.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.tab.horizontalHeader()
        for c in (self.COL_INC, self.COL_INI, self.COL_FIM):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(self.COL_ORIG, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(self.COL_TRAD, QHeaderView.ResizeMode.Stretch)
        self.tab.currentCellChanged.connect(lambda r, *_: self._mostrar(r))
        div.addWidget(self.tab)

        caixa = QGroupBox(tr("Fala"))
        le = QVBoxLayout(caixa)
        self.lbl_fala = QLabel("-")
        self.lbl_fala.setWordWrap(True)
        le.addWidget(self.lbl_fala)
        self.img_orig = QLabel()
        self.img_orig.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_orig.setMinimumHeight(70)
        self.img_orig.setStyleSheet("background-color: #101010; border: 1px solid #333;")
        self.txt_orig = QPlainTextEdit()
        self.txt_orig.setReadOnly(True)
        self.txt_orig.setMaximumHeight(90)
        le.addWidget(self.img_orig)
        le.addWidget(self.txt_orig)
        le.addWidget(QLabel(tr("Tradução:")))
        self.ed_trad = QPlainTextEdit()
        self.ed_trad.setPlaceholderText(tr("Digite a tradução desta fala (uma ou duas linhas, como na legenda). "
                                           "Ctrl+Enter: guardar e ir para a próxima."))
        self.ed_trad.setMaximumHeight(110)
        self.ed_trad.textChanged.connect(self._ao_editar)
        le.addWidget(self.ed_trad)
        linha = QHBoxLayout()
        self.b_copiar = QPushButton(tr("Copiar o original"))
        self.b_copiar.setToolTip(tr("Põe o texto original no campo da tradução, para editar por cima"))
        self.b_copiar.clicked.connect(self._copiar_original)
        self.b_ouvir = QPushButton(tr("Ouvir o original"))
        self.b_ouvir.setToolTip(tr("Toca esta fala no áudio original do filme (com meio segundo antes e depois)"))
        self.b_ouvir.clicked.connect(lambda *_: self._ouvir("filme"))
        self.b_ouvir_dub = QPushButton(tr("Ouvir como fica"))
        self.b_ouvir_dub.setToolTip(tr("Toca a dublagem montada em volta desta fala (2 s antes e depois): dá para "
                                       "ouvir onde ela some e o trecho começa"))
        self.b_ouvir_dub.clicked.connect(lambda *_: self._ouvir("dub"))
        self.b_parar = QPushButton(tr("Parar"))
        self.b_parar.clicked.connect(lambda *_: self.player.parar())
        self.b_ant = QPushButton("◀ " + tr("Anterior"))
        self.b_ant.clicked.connect(lambda *_: self._andar(-1))
        self.b_prox = QPushButton(tr("Próxima") + " ▶")
        self.b_prox.clicked.connect(lambda *_: self._andar(1))
        for b in (self.b_copiar, self.b_ouvir, self.b_ouvir_dub, self.b_parar):
            linha.addWidget(b)
        linha.addStretch(1)
        linha.addWidget(self.b_ant)
        linha.addWidget(self.b_prox)
        le.addLayout(linha)
        self.lbl_conta = QLabel("-")
        le.addWidget(self.lbl_conta)
        div.addWidget(caixa)
        div.setStretchFactor(0, 3)
        div.setStretchFactor(1, 2)
        lay.addWidget(div, 1)
        a = QAction(self)
        a.setShortcuts([QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter")])
        a.triggered.connect(lambda *_: self._andar(1))
        self.addAction(a)
        a = QAction(self)
        a.setShortcuts([QKeySequence("Ctrl+Shift+Return"), QKeySequence("Ctrl+Shift+Enter")])
        a.triggered.connect(lambda *_: self._andar(-1))
        self.addAction(a)
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.bb.button(QDialogButtonBox.StandardButton.Save).setText(tr("Salvar"))
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        self._atualizar_nome()
        self._mostrar(-1)
        self._carregar()

    # ------------------------------------------------ de onde vem
    def _achar_fonte(self, f):
        if not f:
            return None
        alvo = (os.path.normcase(os.path.abspath(f.get("arquivo") or "")), f.get("idx"))
        for i, x in enumerate(self.fontes):
            if (os.path.normcase(os.path.abspath(x.get("arquivo") or "")), x.get("idx")) == alvo:
                return i
        return None

    def fonte(self):
        i = self.cmb_fonte.currentData()
        if i is None or not (0 <= int(i) < len(self.fontes)) or not self.fontes[int(i)].get("suportada"):
            return None
        return self.fontes[int(i)]

    def _atualizar_nome(self):
        self.ed_nome.setPlaceholderText(core.nome_da_legenda_trechos(self.idioma.codigo() or "por"))

    def _carregar(self):
        """Le a legenda escolhida (numa linha de execucao) e monta a lista das falas perto dos trechos."""
        self._guardar_linha()
        fonte = self.fonte()
        self._geracao += 1
        if self._tarefa is not None:
            self._tarefa.cancelar.set()
        self.itens, self.tipo, self.conj, self.buracos = [], None, None, []
        self._linha = -1
        self._preencher()
        self._mostrar(-1, forcar=True)
        if fonte is None:
            self.lbl_estado.setText(tr("Nenhuma legenda que dê para ler. Use uma de texto (SRT, ASS...) ou a PGS do "
                                       "Blu-ray (.sup); VobSub (DVD) e DVB não dá para ler. Adicione a legenda no "
                                       "idioma original em \"Adicionar legenda...\" e abra de novo."))
            self._atualizar_botoes()
            return
        estado = {"fonte": dict(fonte), "itens": self._itens_estado}
        film, d, ferr = self.film, self.d, self.ferr
        self.lbl_estado.setText(tr("Lendo a legenda (%s)...") % (fonte.get("rotulo") or fonte.get("codec")))
        self._t_leitura = time.monotonic()
        self._atualizar_botoes()

        def trabalho(msg, prog, cancelar):
            return core.itens_da_legenda_trechos(film, d, ferr, cancelar, estado, msg, prog, imagens=True)
        if self.sincrono:
            try:
                self._carregou(trabalho(lambda *_: None, lambda *_: None, threading.Event()), self._geracao)
            except Exception as e:
                self._falhou(str(e), self._geracao)
            return
        t = Tarefa(trabalho)
        g = self._geracao
        t.ok.connect(lambda r, g=g: self._carregou(r, g))
        t.erro.connect(lambda e, g=g: self._falhou(e, g))
        t.msg.connect(lambda m, g=g: self._lendo(m, g))
        t.prog.connect(lambda v, g=g: self._lendo_prog(v, g))
        self._tarefa = t
        t.start()
        QTimer.singleShot(400, lambda g=g: self._barra_se_demorar(g))   # leitura rapida: nem aparece

    def _barra_se_demorar(self, geracao):
        if geracao == self._geracao and self._tarefa is not None:
            self.barra.setVisible(True)

    def _lendo(self, m, geracao):
        if geracao == self._geracao and self._tarefa is not None:
            self.lbl_estado.setText(m)

    def _lendo_prog(self, v, geracao):
        if geracao == self._geracao and self._tarefa is not None:
            self.barra.setRange(0, 100)
            self.barra.setValue(max(0, min(100, int(v))))
            self.barra.setTextVisible(True)
            self.barra.setVisible(True)

    def _parar_barra(self):
        self.barra.setVisible(False)
        self.barra.setRange(0, 0)
        self.barra.setTextVisible(False)

    def _carregou(self, r, geracao):
        if geracao != self._geracao:
            return
        self._tarefa = None
        self._parar_barra()
        self.tipo, self.itens, self.conj, self.buracos = r
        self._preencher()
        dentro = [i for i, it in enumerate(self.itens) if it["incluir"]]
        if not self.buracos:
            txt = tr("Com a sincronia de agora, \"%s\" cobre o filme inteiro: não há trechos sem dublagem.") % \
                self.d.nome
        elif not self.itens:
            txt = tr("Nenhuma fala desta legenda cai nos %d trecho(s) sem dublagem.") % len(self.buracos)
        else:
            txt = tr("%d trecho(s) sem dublagem (%.1f s); %d fala(s) da legenda perto deles, %d marcada(s) para "
                     "entrar (a regra: metade da fala, ou 1 s dela, num trecho sem dublagem; mude a marca se "
                     "precisar).") % (len(self.buracos), sum(b - a for a, b in self.buracos), len(self.itens),
                                       len(dentro))
            if self.tipo == "pgs":
                txt += " " + tr("Esta legenda é em imagem (Blu-ray): leia a fala na imagem e digite a tradução.")
        txt += " " + tr("(lida em %.1f s)") % max(0.0, time.monotonic() - getattr(self, "_t_leitura", time.monotonic()))
        self.lbl_estado.setText(txt)
        if self.itens:
            alvo = dentro[0] if dentro else 0
            self.tab.setCurrentCell(alvo, self.COL_TRAD)
            self._mostrar(alvo, forcar=True)
        self._atualizar_botoes()

    def _falhou(self, e, geracao):
        if geracao != self._geracao:
            return
        self._tarefa = None
        self._parar_barra()
        if e == "__cancelado__":
            return
        ultima = [x for x in str(e).strip().splitlines() if x.strip()]
        self.lbl_estado.setText(tr("Não consegui ler a legenda: %s") % (ultima[-1] if ultima else e))
        self._atualizar_botoes()

    # ------------------------------------------------ a lista
    def _preencher(self):
        self._preenchendo = True
        self.tab.setRowCount(len(self.itens))
        for i, it in enumerate(self.itens):
            f = it["fala"]
            chk = QCheckBox()
            chk.setChecked(bool(it["incluir"]))
            chk.setToolTip(tr("%.1f s desta fala caem num trecho sem dublagem") % it["dentro"])
            chk.toggled.connect(lambda marcado, i=i: self._marcar(i, marcado))
            c = QWidget()
            lc = QHBoxLayout(c)
            lc.setContentsMargins(8, 0, 0, 0)
            lc.addWidget(chk)
            self.tab.setCellWidget(i, self.COL_INC, c)
            self.tab.setItem(i, self.COL_INI, QTableWidgetItem(fmt_tempo_ms(f.ini)))
            self.tab.setItem(i, self.COL_FIM, QTableWidgetItem(fmt_tempo_ms(f.fim)))
            orig = QTableWidgetItem(tr("[imagem]") if f.em_imagem else " / ".join(
                x.strip() for x in (f.texto or "").splitlines() if x.strip()))
            orig.setToolTip(f.texto or "")
            self.tab.setItem(i, self.COL_ORIG, orig)
            self.tab.setItem(i, self.COL_TRAD, QTableWidgetItem(""))
            self._pintar(i)
        self._preenchendo = False
        self._contar()

    def _pintar(self, i):
        it = self.itens[i]
        trad = (it["traducao"] or "").strip()
        cel = self.tab.item(i, self.COL_TRAD)
        if cel is not None:
            cel.setText(" / ".join(x.strip() for x in trad.splitlines() if x.strip()))
        cor = None if it["incluir"] else QColor(140, 140, 140)
        for c in (self.COL_INI, self.COL_FIM, self.COL_ORIG, self.COL_TRAD):
            x = self.tab.item(i, c)
            if x is not None:
                x.setForeground(cor if cor is not None else self.tab.palette().color(QPalette.ColorRole.Text))

    def _marcar(self, i, marcado):
        if self._preenchendo or not (0 <= i < len(self.itens)):
            return
        it = self.itens[i]
        it["incluir"] = bool(marcado)
        self._guardar_estado(it)
        self._pintar(i)
        self._contar()
        if i == self._linha:
            self._texto_fala()

    def _guardar_estado(self, it):
        """O que a pessoa fez fica preso a fala (pela chave), mesmo se ela trocar a legenda e voltar."""
        e = {}
        if bool(it["incluir"]) != bool(it["auto"]):
            e["incluir"] = bool(it["incluir"])
        if (it["traducao"] or "").strip():
            e["traducao"] = it["traducao"]
        if e:
            self._itens_estado[it["chave"]] = e
        else:
            self._itens_estado.pop(it["chave"], None)

    def _contar(self):
        marcadas = [it for it in self.itens if it["incluir"]]
        feitas = sum(1 for it in marcadas if (it["traducao"] or "").strip())
        txt = tr("%d de %d fala(s) marcadas já traduzidas.") % (feitas, len(marcadas))
        falta = len(marcadas) - feitas
        if falta and self.tipo == "pgs":
            txt += " " + tr("Faltam %d: sem tradução, as em imagem ficam de fora da faixa da tradução.") % falta
        elif falta:
            txt += " " + tr("Faltam %d: sem tradução, entram com o texto original.") % falta
        self.lbl_conta.setText(txt)

    # ------------------------------------------------ o editor de uma fala
    def _mostrar(self, r, forcar=False):
        if r == self._linha and not forcar:
            return
        self._guardar_linha()
        self._linha = r if 0 <= r < len(self.itens) else -1
        tem = self._linha >= 0
        self.ed_trad.blockSignals(True)
        if not tem:
            self.lbl_fala.setText(tr("Escolha uma fala na lista."))
            self.img_orig.clear()
            self.img_orig.setVisible(False)
            self.txt_orig.setPlainText("")
            self.txt_orig.setVisible(True)
            self.ed_trad.setPlainText("")
            self.ed_trad.blockSignals(False)
            self._atualizar_botoes()
            return
        it = self.itens[self._linha]
        f = it["fala"]
        self._texto_fala()
        if f.em_imagem:
            img = f.imagem
            if img is not None and img.size:
                pm = self._pixmap(img)
                if pm.height() > 170:                   # 3 linhas ou mais: cabe sem esconder o resto
                    pm = pm.scaledToHeight(170, Qt.TransformationMode.SmoothTransformation)
                self.img_orig.setMinimumHeight(max(70, pm.height() + 8))   # (sem cortar a imagem)
                self.img_orig.setPixmap(pm)
            else:
                self.img_orig.clear()
                self.img_orig.setText(tr("(a imagem desta fala não pôde ser montada)"))
            self.img_orig.setVisible(True)
            self.txt_orig.setVisible(False)
        else:
            self.img_orig.clear()
            self.img_orig.setVisible(False)
            self.txt_orig.setVisible(True)
            self.txt_orig.setPlainText(f.texto or "")
        self.ed_trad.setPlainText(it["traducao"] or "")
        self.ed_trad.blockSignals(False)
        self._atualizar_botoes()

    def _texto_fala(self):
        if not (0 <= self._linha < len(self.itens)):
            return
        it = self.itens[self._linha]
        f = it["fala"]
        self.lbl_fala.setText(tr("Fala %d de %d: %s a %s (%.2f s; %.2f s num trecho sem dublagem)%s") % (
            self._linha + 1, len(self.itens), fmt_tempo_ms(f.ini), fmt_tempo_ms(f.fim), f.fim - f.ini, it["dentro"],
            "" if it["incluir"] else "  —  " + tr("desmarcada: não entra")))

    @staticmethod
    def _pixmap(rgba, largura_max=1000):
        a = np.ascontiguousarray(rgba, dtype=np.uint8)
        h, w = a.shape[:2]
        img = QImage(a.data, w, h, 4 * w, QImage.Format.Format_RGBA8888).copy()
        pm = QPixmap.fromImage(img)
        if w > largura_max:
            pm = pm.scaledToWidth(largura_max, Qt.TransformationMode.SmoothTransformation)
        return pm

    def _ao_editar(self):
        if not (0 <= self._linha < len(self.itens)):
            return
        it = self.itens[self._linha]
        it["traducao"] = self.ed_trad.toPlainText()
        self._guardar_estado(it)
        self._pintar(self._linha)
        self._contar()

    def _guardar_linha(self):
        if 0 <= self._linha < len(self.itens):
            it = self.itens[self._linha]
            t = self.ed_trad.toPlainText()
            limpo = "\n".join(x.rstrip() for x in t.strip().splitlines())
            it["traducao"] = limpo
            self._guardar_estado(it)
            self._pintar(self._linha)

    def _andar(self, passo):
        """A proxima (ou a anterior) fala MARCADA; se nao houver, a proxima da lista."""
        if not self.itens:
            return
        r = self._linha
        n = len(self.itens)
        alvo = next((j for j in (range(r + 1, n) if passo > 0 else range(r - 1, -1, -1)) if self.itens[j]["incluir"]),
                    None)
        if alvo is None:
            alvo = min(n - 1, r + 1) if passo > 0 else max(0, r - 1)
        self.tab.setCurrentCell(alvo, self.COL_TRAD)
        self.ed_trad.setFocus()

    def _copiar_original(self):
        if 0 <= self._linha < len(self.itens):
            f = self.itens[self._linha]["fala"]
            if not f.em_imagem and f.texto:
                self.ed_trad.setPlainText(f.texto)
                self.ed_trad.setFocus()

    def _ouvir(self, modo):
        if self.previa is None or not (0 <= self._linha < len(self.itens)):
            return
        f = self.itens[self._linha]["fala"]
        folga = 0.5 if modo == "filme" else 2.0
        t0, t1 = max(0.0, f.ini - folga), f.fim + folga
        fabrica = self.previa(modo, t0, t1)
        if fabrica is None:
            return
        if self.player.tocar(fabrica, t0):
            self.lbl_estado.setText((tr("Tocando o original: %s a %s.") if modo == "filme" else
                                     tr("Tocando a dublagem montada: %s a %s.")) % (fmt_tempo_ms(t0),
                                                                                    fmt_tempo_ms(t1)))

    def _atualizar_botoes(self):
        tem = 0 <= self._linha < len(self.itens)
        f = self.itens[self._linha]["fala"] if tem else None
        self.ed_trad.setEnabled(tem)
        self.b_copiar.setEnabled(tem and not f.em_imagem and bool(f.texto))
        for b in (self.b_ouvir, self.b_ouvir_dub, self.b_parar):
            b.setEnabled(tem and self.previa is not None and TEM_AUDIO)
        self.b_ant.setEnabled(tem and self._linha > 0)
        self.b_prox.setEnabled(tem and self._linha < len(self.itens) - 1)
        self.bb.button(QDialogButtonBox.StandardButton.Save).setEnabled(self.tipo is not None and self._tarefa is None)

    # ------------------------------------------------ o resultado
    def estado(self):
        """O novo d.legenda_trechos."""
        self._guardar_linha()
        f = self.fonte() or {}
        guardar = ("tipo", "arquivo", "idx", "codec", "idioma", "atraso_ms", "rotulo", "forcada")
        return {"fonte": {k: f.get(k) for k in guardar if k in f}, "idioma": self.idioma.codigo() or "por",
                "nome": self.ed_nome.text().strip(), "traducao": self.chk_trad.isChecked(),
                "original": self.chk_orig.isChecked(), "itens": dict(self._itens_estado)}

    def accept(self):
        self._guardar_linha()
        if self.tipo is None:
            return
        if self.chk_trad.isChecked() and self.tipo == "pgs":
            faltam = sum(1 for it in self.itens if it["incluir"] and not (it["traducao"] or "").strip())
            if faltam and not self.sincrono:
                r = QMessageBox.question(self, tr("Legenda dos trechos sem dublagem"),
                                         tr("%d fala(s) marcadas ainda não têm tradução e ficam de fora da faixa da "
                                            "tradução (a fala original é imagem). Salvar assim mesmo? (Dá para "
                                            "voltar e traduzir depois: o que já foi traduzido fica guardado.)")
                                         % faltam)
                if r != QMessageBox.StandardButton.Yes:
                    return
        super().accept()

    def done(self, r):
        self.player.parar(silencioso=True)
        if self._tarefa is not None:
            self._tarefa.cancelar.set()
            self._tarefa.wait(5000)
        super().done(r)


# ============================================================ janela principal
class EscolherPlaylist(QDialog):
    """
    1.6.7: as versoes (playlists) de um Blu-ray, para escolher qual vira o filme (EternalDub_mpls.playlists). As
    recomendadas (conteudo proprio) aparecem primeiro; as repetidas e as curtas (menus, avisos) so com a caixa
    "Mostrar todas". resultado() -> (nome da playlist, conferir).
    """

    COLUNAS = ("", N_("Playlist"), N_("Duração"), N_("Pedaços"), N_("Capítulos"), N_("Faixas"), N_("Observação"))

    def __init__(self, nome_disco, lista, escolhida=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("%s - %s" % (NOME_APP, tr("Blu-ray: escolha a versão")))
        self.setMinimumWidth(960)
        self.lista = list(lista)
        lay = QVBoxLayout(self)
        topo = QLabel(tr("Disco: %s\n\nCada versão do filme (cinema, do diretor, estendida...) é uma playlist. As "
                         "recomendadas (★) têm conteúdo próprio; as outras repetem uma delas ou são curtas (menus, "
                         "avisos). A escolhida vira um MKV, sem recodificar nada, e ele é aberto como o filme.")
                      % nome_disco)
        topo.setWordWrap(True)
        lay.addWidget(topo)
        self.tab = QTableWidget(len(self.lista), len(self.COLUNAS))
        self.tab.setHorizontalHeaderLabels([tr(c) if c else "" for c in self.COLUNAS])
        self.tab.verticalHeader().setVisible(False)
        self.tab.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tab.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tab.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for i, x in enumerate(self.lista):
            valores = ["★" if x["recomendada"] else "", x["nome"], self._duracao(x["duracao_s"]), str(x["itens"]),
                       str(x["capitulos"]), x["faixas"], x["nota"]]
            for c, v in enumerate(valores):
                item = QTableWidgetItem(v)
                if c in (5, 6):
                    item.setToolTip(v)
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if x["falta"]:                             # pedaco faltando: nao da para escolher
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                    item.setForeground(QColor(130, 130, 130))
                self.tab.setItem(i, c, item)
        h = self.tab.horizontalHeader()
        for c in range(len(self.COLUNAS)):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)   # faixas: largura limitada (o resto na dica)
        h.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.tab.resizeColumnToContents(5)
        self.tab.setColumnWidth(5, min(self.tab.columnWidth(5), 440))
        self.tab.cellDoubleClicked.connect(lambda r, _c: self.accept() if not self.lista[r]["falta"] else None)
        lay.addWidget(self.tab)
        self.chk_todas = QCheckBox(tr("Mostrar também as repetidas e as curtas"))
        self.chk_todas.toggled.connect(self._filtrar)
        lay.addWidget(self.chk_todas)
        self.chk_conferir = QCheckBox(tr("Conferir o MKV com o disco depois de juntar (lê o disco de novo: mais lento, "
                                         "mas prova que nenhum quadro nem amostra se perdeu)"))
        self.chk_conferir.setChecked(True)
        lay.addWidget(self.chk_conferir)
        bb = QDialogButtonBox()
        self.b_ok = bb.addButton(tr("Juntar esta playlist num MKV"), QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton(tr("Cancelar"), QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.tab.itemSelectionChanged.connect(self._estado)
        self.escolhida = escolhida
        self._filtrar(False)
        nomes = [x["nome"] for x in self.lista]
        if escolhida in nomes:
            self.tab.selectRow(nomes.index(escolhida))
        self._estado()

    @staticmethod
    def _duracao(seg):
        """h:mm:ss (um filme) ou m:ss."""
        seg = int(round(seg))
        h, resto = divmod(seg, 3600)
        return "%d:%02d:%02d" % (h, resto // 60, resto % 60) if h else "%d:%02d" % (resto // 60, resto % 60)

    def _filtrar(self, todas):
        for i, x in enumerate(self.lista):
            mostrar = todas or x["recomendada"] or x["nome"] == self.escolhida
            self.tab.setRowHidden(i, not mostrar)

    def _estado(self):
        r = self.tab.currentRow()
        self.b_ok.setEnabled(0 <= r < len(self.lista) and not self.lista[r]["falta"] and
                             bool(self.tab.selectionModel().selectedRows()))

    def resultado(self):
        r = self.tab.currentRow()
        if not 0 <= r < len(self.lista) or self.lista[r]["falta"]:
            return None
        return self.lista[r]["nome"], self.chk_conferir.isChecked()


class Janela(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("%s %s" % (NOME_APP, VERSAO))
        self.resize(1360, 820)
        self.setAcceptDrops(True)
        self.cfg = QSettings("EternalDub", "EternalDub")
        if not self.cfg.value("migrado"):           # aproveita as opcoes salvas no nome antigo do projeto
            antigo = QSettings("Dubsync", "Dubsync")
            for k in ("pasta", "ffmpeg", "ffprobe"):
                v = antigo.value(k, "")
                if v and not self.cfg.value(k, ""):
                    self.cfg.setValue(k, v)
            self.cfg.setValue("migrado", "1")
        self.ferr = core.achar_ferramentas({k: self.cfg.value(k, "") for k in ("ffmpeg", "ffprobe")})
        self.manter = None                  # faixas do filme que vao para o arquivo final (indices)
        self.legendas = []                  # core.LegendaExterna adicionadas
        self.ordem = []                     # chaves das faixas do arquivo final, em ordem (veja core.Organizacao)
        self.padrao_audio = None            # chave do audio que toca sozinho (None = o primeiro)
        self.padrao_legenda = None          # chave da legenda que aparece sozinha (None = nenhuma)
        self._org_manual = False            # a pessoa organizou a mao: o padrao automatico nao e reaplicado
        self._idioma_original = ""          # "" = descobrir sozinho
        self._linhas_saida = []             # chave de cada linha da tabela do arquivo final (None = sempre vai)
        self._preenchendo_filme = False
        self.idiomas_filme = {}             # 1.6: idioma corrigido de faixas do filme {indice do fluxo: codigo}
        self.proporcao = ""                 # 1.6.2: proporcao da imagem no arquivo final ("" = como no filme)
        self._avisos_de_fade = set()        # faixas (id) ja avisadas por _avisar_fade_ignorado
        self.film = None
        self.dubs = []
        self._envs = {}                 # (caminho, faixa) -> onda (parcial ou completa)
        self._completas = set()         # chaves cuja onda ja esta completa
        self._arquivos = {}             # caminho -> core.Arquivo (faixas, duracao, codecs)
        self._onda_ini = {}             # caminho -> instante em que a leitura comecou (p/ tempo restante)
        self._ref_mostrada = False
        self.carregador = CarregadorOnda()
        self.carregador.progresso.connect(self._onda_progresso)
        self.carregador.parcial.connect(self._onda_parcial)
        self.carregador.pronto.connect(self._onda_pronta)
        self.carregador.falhou.connect(self._onda_falhou)
        self.carregador.ocioso.connect(self._onda_ociosa)
        self._fila = []
        self._atual = None
        self._bd_aberto = None              # 1.6.7: o Blu-ray aberto enquanto a pessoa escolhe a playlist
        self._carregando = False
        self._projeto = ""
        self._hist = {}                 # id(dublagem) -> Historico (desfazer / refazer)
        self._ult_edicao = None         # (id da dublagem, tipo, instante): junta ajustes seguidos num passo so
        self._arraste_base = None       # estado da dublagem quando um arraste comecou
        self._amp_cache = {}            # chave da onda -> (amplitude, referencia) para medir o som nas emendas
        self._atualizando_emendas = False   # True enquanto a aba Emendas e refeita (os controles nao reagem)
        self._quantia_ant = 1
        self._t_fim_audio = None
        modo = self.cfg.value("modo_audio", "dub")
        self._modo_audio = modo if modo in previa_audio.MODOS else "dub"
        self.player = ReprodutorAudio(parent=self)
        try:
            self.player.definir_volume(float(self.cfg.value("volume", 0.8)))
        except (TypeError, ValueError):
            self.player.definir_volume(0.8)
        self.player.posicao.connect(self._ao_posicao_audio)
        self.player.terminou.connect(self._ao_fim_audio)
        self.player.falhou.connect(self._ao_falha_audio)
        self.player.mudou.connect(self._ao_mudar_reproducao)
        self._criar_acoes()
        self._criar_menus()
        self._criar_toolbar()
        self._criar_central()
        self._criar_status()
        self._atualizar_estado()
        self.log(tr("EternalDub pronto. Arraste o filme para a janela (ou use Arquivo > Abrir filme)."))
        if not core.ffmpeg_ok(self.ferr):
            self.log(tr("ATENÇÃO: FFmpeg não encontrado. Instale o FFmpeg ou use Opções > Localizar FFmpeg."))
        self.log(tr("FFmpeg: %s") % core.versoes(self.ferr))

    # ------------------------------------------------ construcao
    # 1.7: textos fixos de musica que, num show, falam do video (veja i18n.definir_show): (atributo, metodo, chave)
    _ROTULOS_MUSICA = (
        ("a_fita", "setText", "Medir a velocidade da fita no clipe (VHS)"),
        ("a_pontas", "setText", "Medir as pontas da música no clipe (fade-in / fade-out)"),
        ("a_pontas", "setToolTip", "Mede como o clipe faz a música começar e terminar, para a música em alta qualidade "
                                   "fazer igual"),
        ("a_camadas", "setText", "Falas e sons do clipe que a música não tem..."),
        ("a_camadas", "setToolTip", "Procura no som do clipe falas (e outros sons) que a master não tem e pergunta "
                                    "quais devem ficar por cima da música"),
        ("b_pontas", "setToolTip", "Mede de novo as pontas no clipe, com a sincronia atual"),
        ("chk_fita", "setToolTip", "Numa fita a velocidade varia um pouco e devagar ao longo da música. O EternalDub "
                                   "mede essa variação no clipe e a música em alta qualidade acompanha, como uma fita: "
                                   "fica no lugar do começo ao fim."),
        ("b_fita", "setToolTip", "Mede de novo a velocidade da fita no clipe, com a sincronia atual"),
        ("b_camadas", "setText", "Falas do clipe..."),
        ("b_camadas", "setToolTip", "Procura no som do clipe falas (e outros sons) que a master não tem e pergunta "
                                    "quais devem ficar por cima da música"),
        ("cmb_pontas", "setToolTip", "Preservar a master: ela entra inteira; só onde o VÍDEO a corta (ele começa no "
                                     "meio dela, ou acaba antes) a música aparece ou some como no clipe.\nSeguir "
                                     "sempre: a música aparece e some junto com o clipe, mesmo onde a master "
                                     "continuaria (por exemplo, sob a vinheta da TV)."),
        ("cmb_tipo", "setToolTip", "O fluxo desta faixa, escolhido no assistente de entrada. Dublagem: fala por cima do "
                                   "filme. Música: a mesma gravação do videoclipe em alta qualidade. Trocar o fluxo "
                                   "apaga a sincronia já medida (cada fluxo mede e monta de um jeito)."),
    )

    def _modo_show(self):
        """1.7: os textos de musica falam de show? (a musica selecionada e um show; sem selecao, todas sao shows)"""
        d = self._dub_atual() if hasattr(self, "tab") else None
        if d is not None and d.eh_musica():
            return bool(d.ao_vivo)
        musicas = [x for x in getattr(self, "dubs", []) if x.eh_musica()]
        return bool(musicas) and all(x.ao_vivo for x in musicas)

    def _aplicar_modo_show(self, forcar=False):
        show = self._modo_show()
        if show == getattr(self, "_show_aplicado", None) and not forcar:
            i18n.definir_show(show)
            return
        self._show_aplicado = show
        i18n.definir_show(show)
        for nome, metodo, chave in self._ROTULOS_MUSICA:
            w = getattr(self, nome, None)
            if w is not None:
                getattr(w, metodo)(tr(chave))
        if hasattr(self, "cmb_pontas"):
            for k in range(self.cmb_pontas.count()):
                self.cmb_pontas.setItemText(k, tr(dict(MODOS_PONTAS)[self.cmb_pontas.itemData(k)]))

    def _acao(self, texto, slot, atalho=None, icone=None, dica=None):
        a = QAction(texto, self)
        if icone is not None:
            a.setIcon(self.style().standardIcon(icone))
        if atalho:
            a.setShortcut(QKeySequence(atalho))
        if dica:
            a.setToolTip(dica)
        a.triggered.connect(slot)
        return a

    def _criar_acoes(self):
        S = QStyle.StandardPixmap
        self.a_abrir = self._acao(tr("Abrir filme..."), self.acao_abrir_filme, "Ctrl+O", S.SP_DirOpenIcon,
                                  tr("Escolha o vídeo que vai receber o áudio: o filme de alta qualidade (.mkv) ou o "
                                     "videoclipe"))
        self.a_abrir_bd = self._acao(tr("Abrir Blu-ray (pasta ou unidade)..."), self.acao_abrir_blu_ray, "Ctrl+B",
                                     S.SP_DriveDVDIcon,
                                     tr("Uma versão de um Blu-ray (pasta com BDMV, unidade, ISO ou playlist .mpls) vira "
                                        "o filme: os pedaços são juntados num MKV, sem recodificar, e conferidos"))
        self.a_add = self._acao(tr("Adicionar dublagem..."), self.acao_adicionar, "Ctrl+D", S.SP_FileDialogNewFolder,
                                tr("Adicione arquivos com dublagens (várias faixas de uma vez)"))
        self.a_add_musica = self._acao(tr("Adicionar música..."), self.acao_adicionar_musica, "Ctrl+Shift+M",
                                       S.SP_MediaVolume,
                                       tr("Videoclipe: a música em alta qualidade (FLAC, MP3...) no lugar do som ruim do "
                                          "clipe"))
        self.a_rem = self._acao(tr("Remover"), self.acao_remover, "Del", S.SP_TrashIcon)
        self.a_add_leg = self._acao(tr("Adicionar legenda..."), self.acao_add_legenda, "Ctrl+L",
                                    S.SP_FileDialogContentsView,
                                    tr("Legenda externa (.srt, .ass, .sup...) ou uma faixa de legenda de outro arquivo"))
        self.a_sobe = self._acao(tr("Mover para cima"), lambda *_: self.acao_mover(-1), "Ctrl+Up")
        self.a_desce = self._acao(tr("Mover para baixo"), lambda *_: self.acao_mover(1), "Ctrl+Down")
        self.a_det = self._acao(tr("Detectar atraso"), self.acao_detectar, "F5", S.SP_BrowserReload,
                                tr("Compara música e efeitos da dublagem com o áudio do filme"))
        self.a_det_arq = self._acao(tr("Detectar usando outra faixa do arquivo..."), self.acao_detectar_faixa_arquivo,
                                    "Ctrl+F5", None,
                                    tr("Ex.: usar a faixa em inglês da mesma fonte e aplicar a todas as dublagens dela"))
        self.a_det_vid = self._acao(tr("Detectar pelo vídeo (lento)..."), self.acao_detectar_video, None, None,
                                    tr("Compara os cortes de cena dos vídeos"))
        self.a_mapa = self._acao(tr("Sincronizar trecho por trecho..."), self.acao_mapear, "Ctrl+M", None,
                                 tr("Para versões com cortes diferentes: mede o atraso a cada segundo e monta a "
                                    "dublagem pedaço por pedaço"))
        self.a_fita = self._acao(tr("Medir a velocidade da fita no clipe (VHS)"), self.acao_fita, None, None,
                                 tr("Mede como a velocidade da fita variou ao longo da música, para a música em alta "
                                    "qualidade acompanhar"))
        self.a_pontas = self._acao(tr("Medir as pontas da música no clipe (fade-in / fade-out)"), self.acao_pontas,
                                   None, None,
                                   tr("Mede como o clipe faz a música começar e terminar, para a música em alta qualidade "
                                      "fazer igual"))
        self.a_camadas = self._acao(tr("Falas e sons do clipe que a música não tem..."), self.acao_camadas, None, None,
                                    tr("Procura no som do clipe falas (e outros sons) que a master não tem e pergunta "
                                       "quais devem ficar por cima da música"))
        self.a_leg_trechos = self._acao(tr("Legenda dos trechos sem dublagem..."), self.acao_legenda_trechos, None,
                                        None, tr("Uma legenda só com as falas dos trechos que a dublagem não tem "
                                                 "(censura, corte diferente), para traduzir à mão"))
        self.a_zero = self._acao(tr("Zerar atraso, velocidade e trechos"), self.acao_zerar)
        self.a_teste = self._acao(tr("Gerar teste (5 min)"), lambda *_: self.acao_gerar(True), "F6", S.SP_DialogApplyButton,
                                  tr("Gera só os 5 primeiros minutos para conferir a sincronia"))
        self.a_final = self._acao(tr("Gerar arquivo final"), lambda *_: self.acao_gerar(False), "F7",
                                  S.SP_DialogSaveButton, tr("Gera o MKV completo (sem recodificar)"))
        self.a_exportar_audio = self._acao(
            tr("Exportar só o áudio..."), self.acao_exportar_audio, "Ctrl+Shift+E", None,
            tr("Grava só uma faixa de áudio, sem o vídeo (FLAC, WAV ou o formato original): uma faixa do filme ou "
               "uma dublagem/música já sincronizada, começando no instante 0 do filme"))
        self.a_cancel = self._acao(tr("Cancelar tarefa"), self.acao_cancelar, "Esc", S.SP_BrowserStop)
        self.a_verif = self._acao(tr("Verificar integridade (hash)..."), self.acao_verificar, None, None,
                                  tr("Confere se vídeo, áudios e legendas originais continuam idênticos"))
        self.a_ordem = self._acao(
            tr("Consertar a ordem das faixas de um MKV..."), self.acao_consertar_ordem, None, None,
            tr("Para arquivos em que o player não acha a dublagem ou a música, ou pula para o fim ao trocar de faixa "
               "(gerados antes da 1.4.1 com FFmpeg 7 ou mais novo)"))
        self.a_cache = self._acao(tr("Limpar cache de áudio"), self.acao_limpar_cache)
        self.a_abrirproj = self._acao(tr("Abrir projeto..."), self.acao_abrir_projeto, "Ctrl+Shift+O")
        self.a_salvarproj = self._acao(tr("Salvar projeto..."), self.acao_salvar_projeto, "Ctrl+S")
        self.a_sair = self._acao(tr("Sair"), self.close, "Ctrl+Q")
        self.a_ff = self._acao(tr("Localizar FFmpeg..."), lambda *_: self.acao_localizar("ffmpeg"))
        self.a_sobre = self._acao(tr("Sobre o EternalDub / créditos"), self.acao_sobre)
        self.a_site = self._acao(tr("Página do projeto (GitHub)"), self.acao_site)
        self.a_bug = self._acao(tr("Relatar um problema..."), self.acao_relatar)
        self.a_zoom = self._acao(tr("Ver o início na onda"), lambda *_: self.onda.ver_inicio(), "Home")
        self.a_ondas = self._acao(tr("Carregar as ondas (filme e dublagens)"),
                                  lambda *_: self._garantir_ondas(todas=True), None, None,
                                  tr("Lê o áudio completo em segundo plano só para desenhar a onda"))
        self.a_parar_ondas = self._acao(tr("Parar a leitura das ondas"), self.acao_parar_ondas)
        self.a_det_completo = self._acao(tr("Detectar lendo os arquivos inteiros (lento)..."),
                                         self.acao_detectar_completo, None, None,
                                         tr("Para quando a análise rápida não acha a dublagem"))
        # ---- ouvir
        self.a_tocar = self._acao(tr("Ouvir / parar"), self.acao_tocar, "F8", S.SP_MediaPlay,
                                  tr("Toca a partir da linha azul (clique na régua da onda para escolher o ponto)"))
        self.a_ouvir_emenda = self._acao(tr("Ouvir a emenda selecionada"), self.acao_ouvir_emenda, "F9", None,
                                         tr("Toca 3 s antes e 3 s depois da emenda"))
        self.a_inicio_audio = self._acao(tr("Voltar a linha azul ao início"), self.acao_inicio_audio, "Shift+F8")
        self.a_modos = {}
        grupo_modos = QActionGroup(self)
        grupo_modos.setExclusive(True)
        for modo, rotulo in (("dub", tr("Ouvir a dublagem (já sincronizada)")),
                             ("filme", tr("Ouvir o filme (referência)")),
                             ("mix", tr("Ouvir os dois juntos (se combinam, está sincronizado)"))):
            a_ = QAction(rotulo, self, checkable=True)
            a_.setChecked(modo == self._modo_audio)
            a_.triggered.connect(lambda *_, m=modo: self.acao_modo_audio(m))
            grupo_modos.addAction(a_)
            self.a_modos[modo] = a_
        # ---- emendas e desfazer
        self.a_add_emenda = self._acao(tr("Adicionar emenda na linha azul..."), self.acao_add_emenda, "Ctrl+E", None,
                                       tr("Cria uma emenda: silêncio inserido ou um pedaço que sai da dublagem"))
        self.a_rem_emenda = self._acao(tr("Remover emenda selecionada"), self.acao_remover_emenda, "Ctrl+Del")
        self.a_pausa = self._acao(tr("Procurar uma pausa perto da emenda"), self.acao_pausa, "Ctrl+P", None,
                                  tr("Move a emenda para o ponto mais silencioso da dublagem em volta"))
        self.a_desfazer = self._acao(tr("Desfazer"), self.acao_desfazer, "Ctrl+Z")
        self.a_refazer = self._acao(tr("Refazer"), self.acao_refazer, "Ctrl+Y")

    def _criar_menus(self):
        mb = self.menuBar()
        m = mb.addMenu(tr("Arquivo"))
        for a in (self.a_abrir, self.a_abrir_bd, self.a_abrirproj, self.a_salvarproj):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_sair)
        m = mb.addMenu(tr("Dublagens"))
        for a in (self.a_add, self.a_add_musica, self.a_rem, self.a_sobe, self.a_desce):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_add_leg)
        m = mb.addMenu(tr("Sincronização"))
        for a in (self.a_det, self.a_det_arq, self.a_det_completo, self.a_det_vid, self.a_mapa, self.a_pontas,
                  self.a_fita, self.a_camadas):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_leg_trechos)            # 1.6.9
        m.addSeparator()
        for a in (self.a_desfazer, self.a_refazer, self.a_zero):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_zoom)
        m.addAction(self.a_ondas)
        m.addAction(self.a_parar_ondas)
        m = mb.addMenu(tr("Emendas"))
        for a in (self.a_add_emenda, self.a_rem_emenda, self.a_pausa, self.a_ouvir_emenda):
            m.addAction(a)
        m = mb.addMenu(tr("Reprodução"))
        for a in (self.a_tocar, self.a_inicio_audio):
            m.addAction(a)
        m.addSeparator()
        for a in self.a_modos.values():
            m.addAction(a)
        m = mb.addMenu(tr("Montar"))
        for a in (self.a_teste, self.a_final, self.a_exportar_audio, self.a_cancel):
            m.addAction(a)
        m = mb.addMenu(tr("Ferramentas"))
        for a in (self.a_verif, self.a_ordem, self.a_cache):
            m.addAction(a)
        m = mb.addMenu(tr("Opções"))
        m.addAction(self.a_ff)
        sub = m.addMenu("Idioma / Language")           # sempre nos dois idiomas, para quem nao le o atual
        grupo_idioma = QActionGroup(self)
        grupo_idioma.setExclusive(True)
        self.acoes_idioma = {}
        for codigo, nome in i18n.IDIOMAS:
            a = QAction(nome, self, checkable=True)
            a.setChecked(codigo == i18n.atual())
            a.triggered.connect(lambda *_, c=codigo: self.acao_idioma(c))
            grupo_idioma.addAction(a)
            sub.addAction(a)
            self.acoes_idioma[codigo] = a
        m = mb.addMenu(tr("Ajuda"))
        for a in (self.a_sobre, self.a_site, self.a_bug):
            m.addAction(a)

    def _criar_toolbar(self):
        tb = QToolBar(tr("Principal"))
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        for a in (self.a_abrir, self.a_add, self.a_add_musica, self.a_add_leg, self.a_rem):
            tb.addAction(a)
        tb.addSeparator()
        tb.addAction(self.a_det)
        tb.addSeparator()
        for a in (self.a_teste, self.a_final, self.a_cancel):
            tb.addAction(a)
        self.addToolBar(tb)
        # ---- ouvir: botao, o que ouvir e volume
        tb2 = QToolBar(tr("Ouvir"))
        tb2.setMovable(False)
        tb2.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb2.addAction(self.a_tocar)
        self.cmb_modo = QComboBox()
        self.cmb_modo.setToolTip(tr("O que tocar"))
        for modo, rotulo in (("dub", tr("Dublagem")), ("filme", tr("Filme")), ("mix", tr("Filme + dublagem"))):
            self.cmb_modo.addItem(rotulo, modo)
        self.cmb_modo.setCurrentIndex(max(0, self.cmb_modo.findData(self._modo_audio)))
        self.cmb_modo.currentIndexChanged.connect(lambda *_: self.acao_modo_audio(self.cmb_modo.currentData()))
        tb2.addWidget(self.cmb_modo)
        self.lbl_cabeca = QLabel("  0:00.000  ")
        self.lbl_cabeca.setStyleSheet("color: #00c8ff; font-family: monospace;")
        self.lbl_cabeca.setToolTip(tr("Ponto de onde se ouve (linha azul)"))
        tb2.addWidget(self.lbl_cabeca)
        self.sld_volume = QSlider(Qt.Orientation.Horizontal)
        self.sld_volume.setRange(0, 100)
        self.sld_volume.setFixedWidth(90)
        self.sld_volume.setValue(int(round(self.player._volume * 100)))
        self.sld_volume.setToolTip(tr("Volume"))
        self.sld_volume.valueChanged.connect(self._ao_mudar_volume)
        tb2.addWidget(QLabel(tr("Volume") + " "))
        tb2.addWidget(self.sld_volume)
        self.addToolBarBreak(Qt.ToolBarArea.TopToolBarArea)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb2)

    def _criar_central(self):
        # ---- lista de dublagens
        self.tab = QTableWidget(0, 6)
        self.tab.setHorizontalHeaderLabels(["#", tr("Nome"), tr("Origem"), tr("Atraso (ms)"), tr("Padrão"),
                                            tr("Status")])
        self.tab.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tab.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tab.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tab.setAlternatingRowColors(True)
        self.tab.verticalHeader().setVisible(False)
        h = self.tab.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.tab.itemSelectionChanged.connect(self._ao_selecionar)

        # ---- editor da dublagem selecionada (estilo "Show / Duration / Text" do Subtitle Edit)
        box = QGroupBox(tr("Dublagem selecionada"))
        g = QGridLayout(box)
        self.ed_nome = QLineEdit()
        self.ed_nome.textEdited.connect(self._ed_nome)
        self.ed_idioma = CampoIdioma()
        self.ed_idioma.mudou.connect(self._ed_idioma)
        self.sp_atraso = QSpinBox()
        self.sp_atraso.setRange(-3600000, 3600000)
        self.sp_atraso.setSingleStep(10)
        self.sp_atraso.setSuffix(" ms")
        self.sp_atraso.valueChanged.connect(self._ed_atraso)
        self.chk_padrao = QCheckBox(tr("Faixa padrão (toca sozinha)"))
        self.chk_padrao.toggled.connect(self._ed_padrao)
        self.cmb_tipo = QComboBox()
        self.cmb_tipo.addItem(fluxo.nome(fluxo.DUBLAGEM), fluxo.DUBLAGEM)
        self.cmb_tipo.addItem(fluxo.nome(fluxo.MUSICA), fluxo.MUSICA)
        self.cmb_tipo.addItem(tr("Show / Ao vivo"), fluxo.SHOW)             # 1.7: musica ao vivo
        self.cmb_tipo.setToolTip(tr("O fluxo desta faixa, escolhido no assistente de entrada. Dublagem: fala por cima do "
                                    "filme. Música: a mesma gravação do videoclipe em alta qualidade. Trocar o fluxo "
                                    "apaga a sincronia já medida (cada fluxo mede e monta de um jeito)."))
        self.cmb_tipo.currentIndexChanged.connect(self._ed_tipo)
        self.cmb_pontas = QComboBox()
        for chave, texto in MODOS_PONTAS:
            self.cmb_pontas.addItem(tr(texto), chave)
        self.cmb_pontas.setToolTip(tr("Preservar a master: ela entra inteira; só onde o VÍDEO a corta (ele começa no "
                                      "meio dela, ou acaba antes) a música aparece ou some como no clipe.\nSeguir "
                                      "sempre: a música aparece e some junto com o clipe, mesmo onde a master "
                                      "continuaria (por exemplo, sob a vinheta da TV)."))
        self.cmb_pontas.currentIndexChanged.connect(self._ed_pontas)
        self.lbl_pontas = QLabel("-")
        self.lbl_pontas.setWordWrap(True)
        self.b_pontas = QPushButton(tr("Medir de novo"))
        self.b_pontas.setToolTip(tr("Mede de novo as pontas no clipe, com a sincronia atual"))
        self.b_pontas.clicked.connect(self.acao_pontas)
        self.chk_fita = QCheckBox(tr("Seguir a velocidade da fita (VHS)"))
        self.chk_fita.setToolTip(tr("Numa fita a velocidade varia um pouco e devagar ao longo da música. O EternalDub "
                                    "mede essa variação no clipe e a música em alta qualidade acompanha, como uma fita: "
                                    "fica no lugar do começo ao fim."))
        self.chk_fita.toggled.connect(self._ed_fita)
        self.lbl_fita = QLabel("-")
        self.lbl_fita.setWordWrap(True)
        self.b_fita = QPushButton(tr("Medir de novo"))
        self.b_fita.setToolTip(tr("Mede de novo a velocidade da fita no clipe, com a sincronia atual"))
        self.b_fita.clicked.connect(self.acao_fita)
        self.lbl_camadas = QLabel("-")
        self.lbl_camadas.setWordWrap(True)
        self.b_camadas = QPushButton(tr("Falas do clipe..."))
        self.b_camadas.setToolTip(tr("Procura no som do clipe falas (e outros sons) que a master não tem e pergunta "
                                     "quais devem ficar por cima da música"))
        self.b_camadas.clicked.connect(self.acao_camadas)
        self.lbl_origem = QLabel("-")
        self.lbl_origem.setWordWrap(True)
        self.lbl_vel = QLabel("-")
        self.lbl_vel.setWordWrap(True)
        # 1.6.8: onde a dublagem nao tem o trecho do filme (censura, corte diferente), o audio original
        self.chk_preservar = QCheckBox(tr("Onde a dublagem não tem o trecho, usar o áudio original"))
        self.chk_preservar.setToolTip(tr("Censura, corte diferente, começo ou fim que a dublagem não tem: em vez de "
                                        "silêncio, entra o áudio do filme no idioma original, no lugar exato (a mesma "
                                        "linha do tempo do filme). Vale para a dublagem montada (velocidade corrigida "
                                        "ou sincronia por trechos); o resto da dublagem fica amostra por amostra como "
                                        "antes."))
        self.chk_preservar.toggled.connect(self._ed_original)
        self.cmb_faixa_original = QComboBox()
        self.cmb_faixa_original.setToolTip(tr("Faixa do filme usada nesses trechos (automático: a faixa de referência, se for "
                                        "a do idioma original)"))
        self.cmb_faixa_original.currentIndexChanged.connect(self._ed_original_faixa)
        self.chk_igualar = QCheckBox(tr("Igualar o volume ao da dublagem"))
        self.chk_igualar.setToolTip(tr("Mede a diferença de volume entre a dublagem e o original onde os dois tocam "
                                       "juntos e leva o original ao volume dela (sem distorcer). Desligado: as "
                                       "amostras do original, sem mudança nenhuma."))
        self.chk_igualar.toggled.connect(self._ed_igualar)
        self.lbl_preservar = QLabel("-")
        self.lbl_preservar.setWordWrap(True)
        # 1.6.9: a legenda so com as falas desses trechos (para traduzir a mao)
        self.b_leg_trechos = QPushButton(tr("Legenda desses trechos..."))
        self.b_leg_trechos.setToolTip(tr("Faz uma legenda só com as falas dos trechos que a dublagem não tem (a partir "
                                         "de uma legenda que o filme já tem, no idioma original) e deixa traduzir "
                                         "cada fala à mão. Ela entra forçada e padrão: aparece sozinha só nesses "
                                         "trechos."))
        self.b_leg_trechos.clicked.connect(self.acao_legenda_trechos)
        g.addWidget(QLabel(tr("Nome")), 0, 0)
        g.addWidget(self.ed_nome, 0, 1, 1, 5)
        g.addWidget(QLabel(tr("Idioma")), 0, 6)
        g.addWidget(self.ed_idioma, 0, 7)
        g.addWidget(QLabel(tr("Atraso")), 1, 0)
        g.addWidget(self.sp_atraso, 1, 1)
        self.botoes_nudge = []
        for i, delta in enumerate((-1000, -100, -10, 10, 100, 1000)):
            b = QPushButton("%+d" % delta)
            b.setFixedWidth(52)
            b.clicked.connect(lambda *_, d=delta: self._nudge(d))
            g.addWidget(b, 1, 2 + i)
            self.botoes_nudge.append(b)
        g.addWidget(self.chk_padrao, 2, 0, 1, 4)
        g.addWidget(QLabel(tr("Fluxo")), 2, 4)
        g.addWidget(self.cmb_tipo, 2, 5, 1, 3)
        g.addWidget(QLabel(tr("Velocidade")), 3, 0)
        g.addWidget(self.lbl_vel, 3, 1, 1, 7)
        g.addWidget(QLabel(tr("Origem")), 4, 0)
        g.addWidget(self.lbl_origem, 4, 1, 1, 7)
        self.lbl_pontas_tit = QLabel(tr("Pontas"))
        caixa_pontas = QWidget()
        lp = QVBoxLayout(caixa_pontas)
        lp.setContentsMargins(0, 0, 0, 0)
        linha_p = QHBoxLayout()
        linha_p.addWidget(self.cmb_pontas)
        linha_p.addWidget(self.b_pontas)
        linha_p.addStretch(1)
        lp.addLayout(linha_p)
        lp.addWidget(self.lbl_pontas)
        self.caixa_pontas = caixa_pontas
        g.addWidget(self.lbl_pontas_tit, 5, 0)
        g.addWidget(caixa_pontas, 5, 1, 1, 7)
        self.lbl_fita_tit = QLabel(tr("Fita"))
        caixa_fita = QWidget()
        lf = QVBoxLayout(caixa_fita)
        lf.setContentsMargins(0, 0, 0, 0)
        linha_f = QHBoxLayout()
        linha_f.addWidget(self.chk_fita)
        linha_f.addWidget(self.b_fita)
        linha_f.addStretch(1)
        lf.addLayout(linha_f)
        lf.addWidget(self.lbl_fita)
        self.caixa_fita = caixa_fita
        g.addWidget(self.lbl_fita_tit, 6, 0)
        g.addWidget(caixa_fita, 6, 1, 1, 7)
        self.lbl_camadas_tit = QLabel(tr("Camadas"))           # 1.6.3: falas do clipe por cima da master
        caixa_camadas = QWidget()
        lk = QHBoxLayout(caixa_camadas)
        lk.setContentsMargins(0, 0, 0, 0)
        lk.addWidget(self.lbl_camadas, 1)
        lk.addWidget(self.b_camadas)
        self.caixa_camadas = caixa_camadas
        g.addWidget(self.lbl_camadas_tit, 7, 0)
        g.addWidget(caixa_camadas, 7, 1, 1, 7)
        self.lbl_preservar_tit = QLabel(tr("Original"))         # 1.6.8: so nas dublagens
        caixa_original = QWidget()
        lo = QVBoxLayout(caixa_original)
        lo.setContentsMargins(0, 0, 0, 0)
        linha_o = QHBoxLayout()
        linha_o.addWidget(self.chk_preservar)
        linha_o.addWidget(self.cmb_faixa_original, 1)
        linha_o.addWidget(self.chk_igualar)
        lo.addLayout(linha_o)
        linha_o2 = QHBoxLayout()
        linha_o2.addWidget(self.lbl_preservar, 1)
        linha_o2.addWidget(self.b_leg_trechos, 0, Qt.AlignmentFlag.AlignTop)
        lo.addLayout(linha_o2)
        self.caixa_preservar = caixa_original
        g.addWidget(self.lbl_preservar_tit, 8, 0)
        g.addWidget(caixa_original, 8, 1, 1, 7)
        linha = QHBoxLayout()
        self.b_det = QPushButton(tr("Detectar atraso (F5)"))
        self.b_det.clicked.connect(self.acao_detectar)
        self.b_det2 = QPushButton(tr("Detectar usando outra faixa do arquivo..."))
        self.b_det2.clicked.connect(self.acao_detectar_faixa_arquivo)
        self.b_mapa = QPushButton(tr("Sincronizar trecho por trecho..."))
        self.b_mapa.setToolTip(tr("Para versões com cortes diferentes: mede o atraso a cada segundo e monta a "
                                  "dublagem pedaço por pedaço"))
        self.b_mapa.clicked.connect(self.acao_mapear)
        linha.addWidget(self.b_det)
        linha.addWidget(self.b_det2)
        linha.addWidget(self.b_mapa)
        linha.addStretch(1)
        g.addLayout(linha, 9, 0, 1, 8)
        self.editor = box

        esq = QWidget()
        le = QVBoxLayout(esq)
        le.setContentsMargins(0, 0, 0, 0)
        le.addWidget(self.tab, 1)
        le.addWidget(box)

        # ---- direita: arquivo final / emendas / registro
        pf = self._criar_painel_saida()
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.abas = QTabWidget()
        self.abas.addTab(pf, tr("Arquivo final"))
        self.abas.addTab(self._criar_painel_emendas(), tr("Emendas"))
        self.abas.addTab(self.txt_log, tr("Registro"))

        topo = QSplitter(Qt.Orientation.Horizontal)
        topo.addWidget(esq)
        topo.addWidget(self.abas)
        topo.setStretchFactor(0, 1)
        topo.setStretchFactor(1, 1)

        # ---- onda
        self.onda = OndaWidget()
        self.onda.atraso_arrastado.connect(self._onda_arrastou)
        self.onda.arraste_comecou.connect(self._ao_comecar_arraste)
        self.onda.arraste_terminou.connect(self._ao_terminar_arraste)
        self.onda.emenda_selecionada.connect(self._ao_escolher_emenda_na_onda)
        self.onda.emenda_arrastada.connect(self._ao_arrastar_emenda)
        self.onda.emenda_empurrada.connect(self._ao_empurrar_emenda)
        self.onda.segmento_arrastado.connect(self._ao_arrastar_segmento)
        self.onda.cabeca_movida.connect(self._ao_mover_cabeca)
        self.onda.tocar_pedido.connect(self.acao_tocar)
        self.onda.menu_pedido.connect(self._menu_da_onda)
        baixo = QWidget()
        lb = QVBoxLayout(baixo)
        lb.setContentsMargins(0, 0, 0, 0)
        lb.addWidget(self.onda, 1)
        dica = QLabel(tr("Roda do mouse = zoom  |  arraste a faixa LARANJA = atraso (Ctrl = só o trecho)  |  "
                         "arraste uma linha VERMELHA = move a emenda  |  clique na régua + F8 = ouvir daí  |  "
                         "botão direito = mais opções  |  Home = início"))
        dica.setStyleSheet("color: #999; padding: 2px 6px;")
        dica.setWordWrap(True)
        lb.addWidget(dica)

        div = QSplitter(Qt.Orientation.Vertical)
        div.addWidget(topo)
        div.addWidget(baixo)
        div.setStretchFactor(0, 3)
        div.setStretchFactor(1, 2)
        self.setCentralWidget(div)

    # colunas da tabela do arquivo final
    COL_MANTER, COL_NUM, COL_TIPO, COL_IDIOMA, COL_TITULO, COL_PADRAO, COL_MARCAS, COL_CODEC, COL_ORIGEM = range(9)

    def _criar_painel_saida(self):
        """
        Aba 'Arquivo final': TODAS as faixas que podem ir para o MKV (as do filme, as dublagens e as legendas
        externas) na ordem em que vao ficar: videos, audios, legendas. Marca o que entra, muda a ordem, escolhe a
        faixa padrao. O padrao BDRemux PT-BR (dublagem PT-BR, idioma original, legenda PT-BR) e aplicado sozinho.
        """
        pf = QWidget()
        lf = QVBoxLayout(pf)
        self.lbl_filme = QLabel(tr("Nenhum filme aberto. Arraste o .mkv para a janela."))
        self.lbl_filme.setWordWrap(True)
        self.lbl_manter = QLabel("")
        self.lbl_manter.setWordWrap(True)
        lf.addWidget(self.lbl_filme)
        lf.addWidget(self.lbl_manter)
        linha = QHBoxLayout()
        self.b_marcar = QPushButton(tr("Marcar tudo"))
        self.b_marcar.setToolTip(tr("Põe no arquivo final todas as faixas do filme"))
        self.b_marcar.clicked.connect(lambda *_: self._marcar_saida(True))
        self.b_desmarcar = QPushButton(tr("Desmarcar tudo"))
        self.b_desmarcar.setToolTip(tr("Tira do arquivo final todos os áudios e legendas do filme (o vídeo "
                                       "continua; dublagens e legendas adicionadas também)"))
        self.b_desmarcar.clicked.connect(lambda *_: self._marcar_saida(False))
        self.b_saida_sobe = QPushButton("▲ " + tr("Subir"))
        self.b_saida_sobe.setToolTip(tr("Sobe a faixa escolhida (entre as do mesmo tipo)"))
        self.b_saida_sobe.clicked.connect(lambda *_: self._mover_saida(-1))
        self.b_saida_desce = QPushButton("▼ " + tr("Descer"))
        self.b_saida_desce.setToolTip(tr("Desce a faixa escolhida (entre as do mesmo tipo)"))
        self.b_saida_desce.clicked.connect(lambda *_: self._mover_saida(1))
        self.b_idioma_saida = QPushButton(tr("Idioma..."))
        self.b_idioma_saida.setToolTip(tr("Define o idioma da faixa escolhida do filme (gravado no arquivo final; o "
                                          "arquivo original não é alterado)"))
        self.b_idioma_saida.clicked.connect(self.acao_idioma_da_faixa)
        for b in (self.b_marcar, self.b_desmarcar, self.b_saida_sobe, self.b_saida_desce, self.b_idioma_saida):
            linha.addWidget(b)
        linha.addStretch(1)
        lf.addLayout(linha)
        self.tab_filme = QTableWidget(0, 9)
        self.tab_filme.setHorizontalHeaderLabels([tr("Manter"), "#", tr("Tipo"), tr("Idioma"), tr("Título"),
                                                  tr("Padrão"), tr("Marcas"), tr("Codec"), tr("Origem")])
        self.tab_filme.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tab_filme.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tab_filme.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tab_filme.verticalHeader().setVisible(False)
        self.tab_filme.verticalHeader().setDefaultSectionSize(24)
        self.tab_filme.horizontalHeader().setStretchLastSection(True)
        self.tab_filme.setToolTip(tr("Marque o que entra no arquivo final; Subir/Descer mudam a ordem; 'Padrão' é a "
                                     "faixa que toca (ou aparece) sozinha. Clique duas vezes numa legenda "
                                     "adicionada para editar."))
        self.tab_filme.itemChanged.connect(self._ao_mudar_item_saida)
        self.tab_filme.itemSelectionChanged.connect(self._atualizar_estado)
        self.tab_filme.itemDoubleClicked.connect(self._ao_duplo_clique_saida)
        lf.addWidget(self.tab_filme, 1)
        linha = QHBoxLayout()
        self.b_leg_add = QPushButton(tr("Adicionar legenda..."))
        self.b_leg_add.setToolTip(tr("Legenda externa (.srt, .ass, .sup...) ou uma faixa de legenda de outro arquivo"))
        self.b_leg_add.clicked.connect(self.acao_add_legenda)
        self.b_leg_editar = QPushButton(tr("Editar legenda..."))
        self.b_leg_editar.clicked.connect(self.acao_editar_legenda)
        self.b_leg_rem = QPushButton(tr("Remover legenda"))
        self.b_leg_rem.clicked.connect(self.acao_remover_legenda)
        for b in (self.b_leg_add, self.b_leg_editar, self.b_leg_rem):
            linha.addWidget(b)
        linha.addStretch(1)
        lf.addLayout(linha)
        g = QGridLayout()
        g.addWidget(QLabel(tr("Idioma original:")), 0, 0)
        self.cmb_original = QComboBox()
        self.cmb_original.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cmb_original.setToolTip(tr("Idioma em que o filme foi feito; a faixa principal dele fica logo depois "
                                        "do áudio PT-BR"))
        self.cmb_original.currentIndexChanged.connect(self._ao_mudar_idioma_original)
        linha = QHBoxLayout()
        linha.addWidget(self.cmb_original)
        self.b_padrao_saida = QPushButton(tr("Aplicar o padrão BDRemux PT-BR"))
        self.b_padrao_saida.setToolTip(tr("1) áudio PT-BR  2) áudio no idioma original  3) legenda PT-BR (externa ou "
                                          "do filme). O resto do filme fica desmarcado."))
        self.b_padrao_saida.clicked.connect(self.acao_padrao_saida)
        linha.addWidget(self.b_padrao_saida)
        linha.addStretch(1)
        g.addLayout(linha, 0, 1)
        g.addWidget(QLabel(tr("Faixa de referência:")), 1, 0)
        self.cmb_ref = QComboBox()
        self.cmb_ref.setToolTip(tr("Faixa de referência (áudio ORIGINAL do filme, usada para comparar):"))
        self.cmb_ref.currentIndexChanged.connect(self._ao_mudar_ref)
        g.addWidget(self.cmb_ref, 1, 1)
        g.addWidget(QLabel(tr("Proporção da imagem:")), 2, 0)
        self.cmb_proporcao = QComboBox()
        self.cmb_proporcao.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cmb_proporcao.setToolTip(tr("A forma da tela em que o vídeo é mostrado. Para um clipe de TV ou VHS que "
                                         "aparece esticado (rostos largos), escolha 4:3. Só muda a marcação do "
                                         "arquivo: a imagem é copiada como está, sem recodificar e sem perder nada, "
                                         "e nada é cortado."))
        self.cmb_proporcao.activated.connect(self._ao_escolher_proporcao)
        g.addWidget(self.cmb_proporcao, 2, 1)
        g.setColumnStretch(1, 1)
        lf.addLayout(g)
        self._preencher_proporcao()
        self.chk_org_auto = QCheckBox(tr("Organizar sozinho no padrão BDRemux PT-BR"))
        self.chk_org_auto.setToolTip(tr("Ao abrir o filme e ao adicionar dublagens ou legendas, o arquivo final é "
                                        "organizado sozinho (até você mudar algo à mão)."))
        # ligado por padrao na interface em portugues (o padrao e o de BDRemux PT-BR)
        padrao_auto = "true" if i18n.atual() == "pt" else "false"
        self.chk_org_auto.setChecked(str(self.cfg.value("organizar_auto", padrao_auto)).lower() != "false")
        self.chk_org_auto.toggled.connect(self._ao_mudar_org_auto)
        lf.addWidget(self.chk_org_auto)
        return pf

    def _criar_painel_emendas(self):
        """Aba 'Emendas': lista das emendas da dublagem selecionada e os controles para ajusta-las."""
        pw = QWidget()
        lay = QVBoxLayout(pw)
        self.lbl_emendas = QLabel("")
        self.lbl_emendas.setWordWrap(True)
        lay.addWidget(self.lbl_emendas)
        self.tab_em = QTableWidget(0, 5)
        self.tab_em.setHorizontalHeaderLabels(["#", tr("Tempo no filme"), tr("Quantia"), tr("Som na emenda"),
                                               tr("O que acontece")])
        self.tab_em.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tab_em.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tab_em.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tab_em.verticalHeader().setVisible(False)
        cab = self.tab_em.horizontalHeader()
        for c, modo in enumerate((QHeaderView.ResizeMode.ResizeToContents, QHeaderView.ResizeMode.ResizeToContents,
                                  QHeaderView.ResizeMode.ResizeToContents, QHeaderView.ResizeMode.ResizeToContents,
                                  QHeaderView.ResizeMode.Stretch)):
            cab.setSectionResizeMode(c, modo)
        self.tab_em.itemSelectionChanged.connect(self._ao_escolher_emenda_na_tabela)
        self.tab_em.itemDoubleClicked.connect(lambda *_: self.acao_ir_para_emenda())
        lay.addWidget(self.tab_em, 1)

        box = QGroupBox(tr("Emenda selecionada"))
        g = QGridLayout(box)
        self.sp_em_tempo = QDoubleSpinBox()
        self.sp_em_tempo.setDecimals(3)
        self.sp_em_tempo.setRange(0.0, 360000.0)
        self.sp_em_tempo.setSingleStep(0.01)
        self.sp_em_tempo.setSuffix(" s")
        self.sp_em_tempo.setToolTip(tr("Em que ponto do filme a dublagem passa de um alinhamento para o outro"))
        self.sp_em_tempo.setKeyboardTracking(False)
        self.sp_em_tempo.valueChanged.connect(self._ed_emenda_tempo)
        self.sp_em_quantia = QSpinBox()
        self.sp_em_quantia.setRange(-600000, 600000)
        self.sp_em_quantia.setSingleStep(10)
        self.sp_em_quantia.setSuffix(" ms")
        self.sp_em_quantia.setToolTip(tr("Positivo: entra silêncio e o resto da dublagem fica mais tarde. "
                                         "Negativo: sai um pedaço da dublagem e o resto fica mais cedo."))
        self.sp_em_quantia.setKeyboardTracking(False)
        self.sp_em_quantia.valueChanged.connect(self._ed_emenda_quantia)
        g.addWidget(QLabel(tr("Tempo")), 0, 0)
        g.addWidget(self.sp_em_tempo, 0, 1)
        self.botoes_emenda = []
        for i, delta in enumerate((-100, -10, 10, 100)):
            b = QPushButton("%+d" % delta)
            b.setFixedWidth(52)
            b.setToolTip(tr("Move a emenda %+d ms (Shift+setas na onda: 100 ms; setas: 10 ms; Ctrl+setas: 1 ms)") % delta)
            b.clicked.connect(lambda *_, d=delta: self._empurrar_emenda_selecionada(d / 1000.0))
            g.addWidget(b, 0, 2 + i)
            self.botoes_emenda.append(b)
        g.addWidget(QLabel(tr("Quantia")), 1, 0)
        g.addWidget(self.sp_em_quantia, 1, 1)
        self.chk_ima = QCheckBox(tr("Ao arrastar, encaixar numa pausa da dublagem"))
        self.chk_ima.setChecked(str(self.cfg.value("ima_pausas", "true")).lower() != "false")
        self.chk_ima.setToolTip(tr("Procura o ponto mais silencioso perto de onde você soltou, para não cortar "
                                   "uma fala"))
        self.chk_ima.toggled.connect(lambda v: self.cfg.setValue("ima_pausas", "true" if v else "false"))
        g.addWidget(self.chk_ima, 2, 0, 1, 6)
        linha = QHBoxLayout()
        self.b_em_add = QPushButton(tr("Adicionar na linha azul..."))
        self.b_em_add.clicked.connect(self.acao_add_emenda)
        self.b_em_rem = QPushButton(tr("Remover"))
        self.b_em_rem.clicked.connect(self.acao_remover_emenda)
        self.b_em_pausa = QPushButton(tr("Achar pausa"))
        self.b_em_pausa.clicked.connect(self.acao_pausa)
        self.b_em_ouvir = QPushButton(tr("Ouvir (F9)"))
        self.b_em_ouvir.clicked.connect(self.acao_ouvir_emenda)
        self.b_em_ir = QPushButton(tr("Ir até ela"))
        self.b_em_ir.clicked.connect(self.acao_ir_para_emenda)
        for b in (self.b_em_add, self.b_em_rem, self.b_em_pausa, self.b_em_ouvir, self.b_em_ir):
            linha.addWidget(b)
        linha.addStretch(1)
        g.addLayout(linha, 3, 0, 1, 6)
        self.box_emenda = box
        lay.addWidget(box)
        return pw

    def _criar_status(self):
        self.lbl_status = QLabel("")
        self.barra = QProgressBar()
        self.barra.setFixedWidth(240)
        self.barra.setRange(0, 100)
        self.barra.setValue(0)
        self.lbl_onda = QLabel("")
        self.lbl_onda.setStyleSheet("color: #8fd19e; padding: 0 8px;")
        self.barra_onda = QProgressBar()
        self.barra_onda.setFixedWidth(130)
        self.barra_onda.setRange(0, 100)
        self.barra_onda.setTextVisible(False)
        self.barra_onda.setVisible(False)
        self.statusBar().addWidget(self.lbl_status, 1)
        self.statusBar().addPermanentWidget(self.lbl_onda)
        self.statusBar().addPermanentWidget(self.barra_onda)
        self.statusBar().addPermanentWidget(self.barra)

    # ------------------------------------------------ utilidades
    def log(self, texto):
        self.txt_log.appendPlainText(time.strftime("[%H:%M:%S] ") + texto)
        self.lbl_status.setText(texto.splitlines()[0] if texto else "")

    def erro(self, titulo, detalhe, visivel=None, abrir=None):
        """
        Janela de erro. Sem `visivel`, aparece a ultima linha do detalhe (um traceback termina no que importa); com
        ele (1.6.1), o texto que a pessoa precisa ler, com o que fazer. abrir: um arquivo para o botao "Abrir".
        """
        resumo = visivel if visivel is not None else (detalhe.strip().splitlines()[-1] if detalhe.strip() else "")
        self.log(titulo + ": " + (resumo.replace("\n", " ") if resumo else ""))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(NOME_APP)
        box.setText(titulo)
        box.setInformativeText(resumo)
        box.setDetailedText(detalhe)
        b_abrir = box.addButton(tr("Abrir o arquivo no player"), QMessageBox.ButtonRole.ActionRole) if abrir else None
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if b_abrir is not None and box.clickedButton() is b_abrir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(abrir))

    def aviso(self, texto):
        QMessageBox.information(self, NOME_APP, texto)

    def _ocupado(self):
        return self._atual is not None

    def _atualizar_estado(self):
        tem_film = self.film is not None
        d_atual = self._dub_atual()
        tem_dub = d_atual is not None
        eh_musica = tem_dub and d_atual.eh_musica()
        ocupado = self._ocupado()
        self.a_add.setEnabled(tem_film and not ocupado)
        self.a_add_musica.setEnabled(tem_film and not ocupado)
        self.a_det.setEnabled(tem_film and tem_dub and not ocupado)
        self.a_det_arq.setEnabled(tem_film and tem_dub and not ocupado)
        self.a_det_vid.setEnabled(tem_film and tem_dub and not ocupado and not eh_musica)
        self.a_pontas.setEnabled(tem_film and eh_musica and not ocupado)
        self.a_fita.setEnabled(tem_film and eh_musica and not ocupado)
        for w in (self.lbl_fita_tit, self.caixa_fita):
            w.setVisible(eh_musica)
        self.b_fita.setEnabled(tem_film and eh_musica and not ocupado and d_atual.seguir_fita)
        for w in (self.lbl_pontas_tit, self.caixa_pontas):
            w.setVisible(eh_musica)
        self.b_pontas.setEnabled(tem_film and eh_musica and not ocupado and d_atual.seguir_pontas)
        for w in (self.lbl_camadas_tit, self.caixa_camadas):
            w.setVisible(eh_musica)
        show = core.eh_show(d_atual)                 # 1.7: num show, o som do proprio video nos buracos
        for w in (self.lbl_preservar_tit, self.caixa_preservar):       # 1.6.8: o audio original nos buracos
            w.setVisible(d_atual is not None and (not eh_musica or show))
        for w in (self.chk_preservar, self.cmb_faixa_original, self.chk_igualar):
            w.setEnabled(tem_film and not ocupado and d_atual is not None and (not eh_musica or show))
        self.b_leg_trechos.setVisible(not eh_musica)
        self.lbl_preservar_tit.setText(tr("Vídeo") if show else tr("Original"))
        self.chk_preservar.setText(tr("Onde o áudio do show não tem o trecho do vídeo, usar o som do próprio vídeo")
                                   if show else tr("Onde a dublagem não tem o trecho, usar o áudio original"))
        self.chk_preservar.setToolTip(
            tr("Abertura da TV, entrevistas, intervalos, músicas que o áudio do show não tem: em vez de silêncio, entra o "
               "som do próprio vídeo, no lugar exato, com cruzamentos curtos nas passagens. O resto é o áudio do show, "
               "amostra por amostra.") if show else
            tr("Censura, corte diferente, começo ou fim que a dublagem não tem: em vez de "
               "silêncio, entra o áudio do filme no idioma original, no lugar exato (a mesma "
               "linha do tempo do filme). Vale para a dublagem montada (velocidade corrigida "
               "ou sincronia por trechos); o resto da dublagem fica amostra por amostra como "
               "antes."))
        self.chk_igualar.setText(tr("Igualar o volume ao do show") if show else tr("Igualar o volume ao da dublagem"))
        self.chk_igualar.setToolTip(
            tr("Mede a diferença de volume entre o áudio do show e o som do vídeo onde os dois tocam juntos e leva o som "
               "do vídeo ao volume do show (sem distorcer). Desligado: as amostras do vídeo, sem mudança nenhuma.")
            if show else
            tr("Mede a diferença de volume entre a dublagem e o original onde os dois tocam "
               "juntos e leva o original ao volume dela (sem distorcer). Desligado: as "
               "amostras do original, sem mudança nenhuma."))
        self.cmb_faixa_original.setEnabled(self.chk_preservar.isEnabled() and self.chk_preservar.isChecked())
        self.chk_igualar.setEnabled(self.chk_preservar.isEnabled() and self.chk_preservar.isChecked())
        pode_leg = tem_film and not ocupado and d_atual is not None and not eh_musica      # 1.6.9
        self.b_leg_trechos.setEnabled(pode_leg)
        self.a_leg_trechos.setEnabled(pode_leg)
        self.b_camadas.setEnabled(tem_film and eh_musica and not ocupado)
        self.a_camadas.setEnabled(tem_film and eh_musica and not ocupado)
        self.editor.setTitle(tr("Música selecionada") if eh_musica else tr("Dublagem selecionada"))
        tem_musica = any(x.eh_musica() for x in self.dubs)
        self.b_padrao_saida.setText(tr("Aplicar o padrão de videoclipe") if tem_musica else
                                    tr("Aplicar o padrão BDRemux PT-BR"))
        self.chk_org_auto.setText(tr("Organizar sozinho no padrão de videoclipe") if tem_musica else
                                  tr("Organizar sozinho no padrão BDRemux PT-BR"))
        # 1.6: cada fluxo so mostra ligadas as operacoes dele (EternalDub_fluxo.OPERACOES)
        self.a_det_arq.setEnabled(tem_film and tem_dub and not ocupado and not eh_musica)
        self.a_det_completo.setEnabled(tem_film and tem_dub and not ocupado and not eh_musica)
        self.a_mapa.setEnabled(tem_film and tem_dub and not ocupado)
        self.b_det.setEnabled(tem_film and tem_dub and not ocupado)
        self.b_det2.setEnabled(tem_film and tem_dub and not ocupado and not eh_musica)
        self.b_mapa.setEnabled(tem_film and tem_dub and not ocupado)
        self.b_mapa.setText(tr("Procurar cortes de edição do clipe...") if eh_musica else
                            tr("Sincronizar trecho por trecho..."))
        self.b_mapa.setToolTip(tr("Compara o clipe com a master e corta a master só onde o clipe foi editado de "
                                  "verdade (prova dos dois lados); defeitos da fita não cortam nada") if eh_musica else
                               tr("Para versões com cortes diferentes: mede o atraso a cada segundo e monta a "
                                  "dublagem pedaço por pedaço"))
        self.a_rem.setEnabled(tem_dub and not ocupado)
        # sem dublagem tambem da para gerar: so reorganiza o filme (ex.: deixar so o audio PT-BR que ele ja tem)
        self.a_teste.setEnabled(tem_film and not ocupado)
        self.a_final.setEnabled(tem_film and not ocupado)
        self.a_exportar_audio.setEnabled(tem_film and not ocupado)       # 1.6.8: escolhe a faixa numa janela
        k = self._chave_escolhida_saida() if tem_film else None
        mesmas = [x for x in self.ordem if self._tipo_chave(x) == self._tipo_chave(k)] if k is not None else []
        self.a_add_leg.setEnabled(tem_film and not ocupado)
        self.b_leg_add.setEnabled(tem_film and not ocupado)
        self.b_leg_editar.setEnabled(k is not None and k[0] == "leg" and not ocupado)
        self.b_leg_rem.setEnabled(k is not None and k[0] == "leg" and not ocupado)
        self.b_saida_sobe.setEnabled(bool(mesmas) and k in mesmas and mesmas.index(k) > 0 and not ocupado)
        self.b_saida_desce.setEnabled(bool(mesmas) and k in mesmas and mesmas.index(k) < len(mesmas) - 1 and
                                      not ocupado)
        self.b_idioma_saida.setEnabled(k is not None and k[0] == "filme" and not ocupado)
        for w in (self.b_marcar, self.b_desmarcar, self.b_padrao_saida, self.cmb_original, self.chk_org_auto,
                  self.tab_filme):
            w.setEnabled(tem_film and not ocupado)
        self.a_verif.setEnabled(tem_film and not ocupado)
        self.a_ordem.setEnabled(not ocupado)
        self.a_cancel.setEnabled(ocupado)
        self.a_parar_ondas.setEnabled(self.carregador.ocupado())
        self.a_abrir.setEnabled(not ocupado)
        self.editor.setEnabled(tem_dub)
        tem_em = tem_dub and 0 <= self.onda.emenda_sel < len(self.onda.emendas)
        self.a_tocar.setEnabled(tem_dub or tem_film)
        self.a_inicio_audio.setEnabled(tem_dub or tem_film)
        self.a_add_emenda.setEnabled(tem_dub and not ocupado)
        self.a_rem_emenda.setEnabled(tem_em and not ocupado)
        self.a_pausa.setEnabled(tem_em and not ocupado)
        self.a_ouvir_emenda.setEnabled(tem_em)
        self.a_desfazer.setEnabled(tem_dub and bool(self._hist.get(id(self._dub_atual()), Historico()).passado))
        self.a_refazer.setEnabled(tem_dub and bool(self._hist.get(id(self._dub_atual()), Historico()).futuro))
        self.box_emenda.setEnabled(tem_dub and not ocupado)
        for w in (self.sp_em_tempo, self.sp_em_quantia, self.b_em_rem, self.b_em_pausa, self.b_em_ouvir,
                  self.b_em_ir, *self.botoes_emenda):
            w.setEnabled(tem_em and not ocupado)
        self.b_em_add.setEnabled(tem_dub and not ocupado)

    # ------------------------------------------------ fila de tarefas
    def _submeter(self, titulo, fn, ao_terminar=None, ao_falhar=None):
        self._fila.append((titulo, fn, ao_terminar, ao_falhar))
        if not self._ocupado():
            self._proxima()

    def _proxima(self):
        self._fase = None
        self.barra.setFormat("%p%")
        if not self._fila:
            self.barra.setRange(0, 100)
            self.barra.setValue(0)
            self.carregador.retomar()           # disco livre: a onda continua de onde parou
            self._atualizar_estado()
            return
        titulo, fn, ok, falha = self._fila.pop(0)
        t = Tarefa(fn)
        t.msg.connect(self._t_msg)
        t.prog.connect(self._t_prog)
        t.ok.connect(self._t_ok)
        t.erro.connect(self._t_erro)
        t.finished.connect(self._t_fim)
        self._atual = (t, titulo, ok, falha)
        self._t_inicio = time.monotonic()
        if self.carregador.ocupado():
            self.carregador.pausar()            # a tarefa usa o disco sozinha (muito mais rapido num HD)
            self.lbl_onda.setText(tr("Onda: pausada enquanto a tarefa roda (continua depois)"))
        self.log(titulo + "...")
        self.barra.setRange(0, 0)
        self._atualizar_estado()
        t.start()

    def _t_msg(self, m):
        self.log(m)

    def _t_prog(self, v):
        self.barra.setRange(0, 100)
        self.barra.setValue(v)
        agora = time.monotonic()                 # tempo restante da etapa atual
        fase = getattr(self, "_fase", None)
        if fase is None or v < fase[1]:
            fase = self._fase = (agora, v)
        if v - fase[1] >= 2 and agora - fase[0] > 10 and v < 100:
            seg = (agora - fase[0]) / (v - fase[1]) * (100 - v)
            self.barra.setFormat("%p%  - " + tr("faltam ~%s") % fmt_falta(seg))
        else:
            self.barra.setFormat("%p%")

    def _t_ok(self, res):
        _, titulo, ok, _ = self._atual
        try:
            if ok:
                ok(res)
        except Exception:
            self.erro(tr("Erro ao concluir: %s") % titulo, traceback.format_exc())

    def _t_erro(self, tb):
        _, titulo, _, falha = self._atual
        if tb == "__cancelado__":
            self.log(tr("Cancelado."))
            return
        if falha:
            falha(tb)
        else:
            self.erro(tr("Falhou: %s") % titulo, tb)

    def _t_fim(self):
        if self._atual:
            self.log(tr("(levou %s)") % fmt_tempo(time.monotonic() - getattr(self, "_t_inicio", time.monotonic())))
        if self._atual:
            self._atual[0].wait()
        self._atual = None
        self._proxima()

    def acao_cancelar(self, *_):
        """Cancela so a TAREFA (detectar, gerar...). A leitura das ondas continua."""
        self._fila.clear()
        if self._atual:
            self._atual[0].cancelar.set()
            self.log(tr("Cancelando..."))

    def acao_parar_ondas(self, *_):
        if self.carregador.ocupado():
            self.carregador.cancelar_tudo()
            self.log(tr("Leitura das ondas interrompida (Sincronização > Carregar as ondas para continuar)."))

    # ------------------------------------------------ ondas em segundo plano
    def _chave_ref(self):
        return (self.film.caminho, self._ref_pos()) if self.film else None

    def _codecs(self, caminho):
        arq = self._arquivos.get(caminho)
        return {f.pos: f.codec for f in arq.audios} if arq else {}

    def _duracao(self, caminho):
        arq = self._arquivos.get(caminho)
        return arq.duracao if arq else 0.0

    def _garantir_ondas(self, todas=False):
        """
        Pede ao carregador as ondas que faltam. A dublagem SELECIONADA vem primeiro (o arquivo dela
        costuma ser bem menor que o UHD, entao aparece rapido); o filme continua depois.
        """
        if not self.film:
            return
        ref = self._chave_ref()
        if ref not in self._completas:
            self.carregador.pedir(ref[0], [ref[1]], self._codecs(ref[0]), self._duracao(ref[0]))
        alvos = self.dubs if todas else ([self._dub_atual()] if self._dub_atual() else [])
        por_arquivo = {}
        for d in alvos:
            if (d.arquivo, d.faixa) not in self._completas:
                por_arquivo.setdefault(d.arquivo, set()).add(d.faixa)
        if not todas:                       # leva junto as outras faixas do mesmo arquivo (mesma leitura)
            for d in self.dubs:
                if d.arquivo in por_arquivo and (d.arquivo, d.faixa) not in self._completas:
                    por_arquivo[d.arquivo].add(d.faixa)
        sel = self._dub_atual()
        for caminho, posicoes in por_arquivo.items():
            urgente = bool(sel and sel.arquivo == caminho and (sel.arquivo, sel.faixa) not in self._completas)
            self.carregador.pedir(caminho, posicoes, self._codecs(caminho), self._duracao(caminho), urgente=urgente)
        self._atualizar_estado()

    def _nome_curto(self, caminho):
        if self.film and caminho == self.film.caminho:
            return tr("filme")
        n = os.path.basename(caminho)
        return n if len(n) <= 28 else n[:25] + "..."

    def _onda_progresso(self, caminho, fracao, segundos):
        agora = time.monotonic()
        ini = self._onda_ini.get(caminho)
        if ini is None or fracao < ini[1] or agora - ini[2] > 5:     # (re)comeco ou volta de uma pausa
            ini = self._onda_ini[caminho] = [agora, fracao, agora]
        ini[2] = agora
        extra = ""
        if fracao - ini[1] > 0.01 and agora - ini[0] > 3:
            vel = (fracao - ini[1]) / (agora - ini[0])               # fracao do arquivo por segundo
            seg = (1.0 - fracao) / vel
            try:
                extra += " - %.0f MB/s" % (vel * os.path.getsize(caminho) / 1e6)
            except OSError:
                pass
            extra += " - " + tr("faltam ~%s") % fmt_falta(seg)
        self.lbl_onda.setText(tr("Onda (%s): %d%%%s") % (self._nome_curto(caminho), int(fracao * 100), extra))
        self.barra_onda.setVisible(True)
        self.barra_onda.setValue(int(fracao * 100))

    def _mostrar_onda(self, chave, env, completa):
        sufixo = "" if completa else "   " + tr("(carregando...)")
        if chave == self._chave_ref():
            self.onda.set_ref(env, tr("Filme - faixa %d") % chave[1] + sufixo)
            if not self._ref_mostrada:
                self._ref_mostrada = True
                self.onda.ver_inicio()
        d = self._dub_atual()
        if d and (d.arquivo, d.faixa) == chave:
            self.onda.set_dub(env, d.nome + sufixo)

    def _onda_parcial(self, caminho, pos, env):
        chave = (caminho, pos)
        if chave not in self._completas:
            self._envs[chave] = env
            self._mostrar_onda(chave, env, False)

    def _onda_pronta(self, caminho, pos, env):
        chave = (caminho, pos)
        self._envs[chave] = env
        self._completas.add(chave)
        self._mostrar_onda(chave, env, True)
        self._onda_ini.pop(caminho, None)
        d = self._dub_atual()
        if d and (d.arquivo, d.faixa) == chave and d.trechos:      # agora da para medir o som em cada emenda
            self._atualizar_painel_emendas()

    def _onda_falhou(self, caminho, tb):
        self._onda_ini.pop(caminho, None)
        self.log(tr("Não consegui ler a onda de %s: %s") % (os.path.basename(caminho), tb.strip().splitlines()[-1]))

    def _onda_ociosa(self):
        self.lbl_onda.setText("")
        self.barra_onda.setVisible(False)
        self._atualizar_estado()

    # ------------------------------------------------ filme
    def acao_abrir_filme(self, *_):
        pasta = self.cfg.value("pasta", "")
        caminho, _ = QFileDialog.getOpenFileName(
            self, tr("Abrir filme"), pasta,
            tr("Vídeos e Blu-rays (*.mkv *.mp4 *.m2ts *.ts *.avi *.mov *.mpg *.mpeg *.vob *.webm *.wmv *.mpls *.iso);;"
               "Blu-ray: playlist ou ISO (*.mpls *.iso);;Todos os arquivos (*)"))
        if caminho:
            self._carregar_filme(os.path.normpath(caminho))

    def acao_abrir_blu_ray(self, *_):
        """1.6.7: uma pasta de Blu-ray (com BDMV dentro, ou a propria BDMV) ou uma unidade de disco."""
        pasta = QFileDialog.getExistingDirectory(self, tr("Abrir Blu-ray: a pasta do disco (com a BDMV dentro) ou a "
                                                           "unidade"), self.cfg.value("pasta", ""))
        if pasta:
            self._abrir_blu_ray(os.path.normpath(pasta))

    def _abrir_blu_ray(self, caminho):
        """
        1.6.6, refeito na 1.6.7 (motor do EternalRemux): abre o disco (pasta, unidade, ISO ou .mpls), mostra as
        versoes (EscolherPlaylist), junta a escolhida num MKV sem recodificar (LPCM -> FLAC com as mesmas amostras),
        confere com o disco e abre o MKV como o filme. O disco nao e tocado.
        """
        if self._ocupado():
            return
        if not mpls.eh_blu_ray(caminho):
            self.aviso(tr("Não achei um Blu-ray em %s (uma pasta com BDMV/PLAYLIST dentro, uma ISO ou uma playlist "
                          ".mpls).") % caminho)
            return

        def job(msg, prog, cancelar):
            disco, pedida = mpls.abrir(caminho, msg)
            try:
                return disco, pedida, mpls.playlists(disco)
            except Exception:
                mpls.fechar(disco)
                raise

        def pronto(r):
            disco, pedida, lista = r
            self._bd_aberto = disco
            try:
                self._escolher_playlist(disco, pedida, lista, caminho)
            except Exception:
                self._fechar_blu_ray(disco)
                raise
        self._submeter(tr("Abrindo o Blu-ray (lendo as playlists)"), job, pronto, self._falhou_blu_ray)

    def _fechar_blu_ray(self, disco=None):
        """Fecha o disco (e desmonta a ISO, se foi montada). Sem `disco`: o que estiver aberto."""
        disco = disco if disco is not None else self._bd_aberto
        if disco is not None:
            mpls.fechar(disco)
        if disco is self._bd_aberto:
            self._bd_aberto = None

    def _falhou_blu_ray(self, tb):
        """
        Erro esperado (disco sem BDMV, pedaco faltando, FFmpeg antigo...): so a mensagem, inteira (pode ter mais de
        uma linha). O resto (um defeito): com o traceback nos detalhes.
        """
        tb = tb or ""
        i = tb.rfind("ErroBluRay: ")
        if i >= 0 and "\nTraceback" not in tb[i:]:
            texto = tb[i + len("ErroBluRay: "):].strip()
            self.erro(tr("Blu-ray"), texto, visivel=texto)
            return
        self.erro(tr("Falhou: %s") % tr("Blu-ray"), tb)

    def _escolher_playlist(self, disco, pedida, lista, origem):
        dlg = EscolherPlaylist(disco.nome, lista, mpls.escolha_padrao(lista, pedida), self)
        escolha = dlg.resultado() if dlg.exec() == QDialog.DialogCode.Accepted else None
        if not escolha:
            self._fechar_blu_ray(disco)
            return
        nome_pl, conferir = escolha
        info = next(x for x in lista if x["nome"] == nome_pl)
        sugestao = mpls.nome_sugerido(disco, nome_pl, self.cfg.value("pasta", ""), origem)
        saida, _ = QFileDialog.getSaveFileName(
            self, tr("Salvar a playlist %s (%s, %d pedaços) como MKV") % (nome_pl, fmt_tempo(info["duracao_s"]),
                                                                       info["itens"]),
            sugestao, "Matroska (*.mkv)")
        if not saida:
            self._fechar_blu_ray(disco)
            return
        saida = os.path.normpath(saida)
        if not saida.lower().endswith(".mkv"):
            saida += ".mkv"
        ferr = self.ferr

        def job(msg, prog, cancelar):
            try:
                return mpls.gerar_mkv(disco, nome_pl, saida, ferr, msg, prog, cancelar, conferir)
            finally:
                self._fechar_blu_ray(disco)

        def pronto(r):
            self.log(tr("Blu-ray: playlist %s juntada em %s (%d pedaços, %s, %d capítulos).")
                     % (r["playlist"], r["saida"], r["itens"], fmt_tempo_ms(r["duracao_s"]), r["capitulos"]))
            if not r["conferido"]:
                self.log(tr("Blu-ray: o MKV não foi conferido com o disco (a caixa estava desmarcada)."))
            if not r["ok"]:
                q = QMessageBox.question(
                    self, NOME_APP,
                    (tr("O MKV NÃO passou na conferência com o disco (veja o Registro). Ele ficou com o nome:\n%s\n\n"
                        "Abrir mesmo assim?") if r["conferido"] else
                     tr("O FFmpeg avisou de problemas ao juntar a playlist (veja o Registro). O MKV ficou com o "
                        "nome:\n%s\n\nAbrir mesmo assim?")) % r["saida"],
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if q != QMessageBox.StandardButton.Yes:
                    return
            self._carregar_filme(r["saida"])
        self._submeter(tr("Juntando a playlist %s do Blu-ray (só cópia, sem recodificar)") % nome_pl, job, pronto,
                       self._falhou_blu_ray)

    def _carregar_filme(self, caminho):
        if mpls is not None and (os.path.isdir(caminho) or os.path.splitext(caminho)[1].lower() in mpls.EXT_DISCO):
            self._abrir_blu_ray(caminho)                # 1.6.7: Blu-ray (pasta, ISO ou playlist)
            return
        try:
            arq = core.sondar_arquivo(caminho)
        except Exception as e:
            self.erro(tr("Não consegui abrir o filme"), str(e))
            return
        if not arq.audios:
            self.aviso(tr("Esse arquivo não tem nenhuma faixa de áudio."))
            return
        if self.film and self.film.caminho != caminho:
            self.carregador.cancelar_arquivo(self.film.caminho)
        self.film = arq
        self._arquivos[caminho] = arq
        self._ref_mostrada = False
        self.onda.set_ref(None)
        self.cfg.setValue("pasta", os.path.dirname(caminho))
        self.lbl_filme.setText(caminho)
        self._novo_filme_na_saida()
        self.cmb_ref.blockSignals(True)
        self.cmb_ref.clear()
        for f in arq.audios:
            self.cmb_ref.addItem(tr("faixa %d: %s") % (f.pos, f.rotulo()), f.pos)
        self.cmb_ref.setCurrentIndex(core.faixa_ingles(arq))
        self.cmb_ref.blockSignals(False)
        self.log(tr("Filme aberto: %s (%d faixas de áudio). A onda carrega em segundo plano; "
                    "você já pode adicionar dublagens e detectar o atraso.") % (os.path.basename(caminho),
                                                                                 len(arq.audios)))
        self._carregar_onda_ref()
        self._atualizar_estado()

    # ------------------------------------------------ arquivo final (ordem, o que entra, faixa padrao)
    def _novo_filme_na_saida(self):
        """Filme novo: tudo marcado na ordem do arquivo (menos capas embutidas), ou o padrao, se estiver ligado."""
        self.manter = core.faixas_padrao(self.film)
        self.ordem, self.padrao_audio, self.padrao_legenda = [], None, None
        self.idiomas_filme = {}
        self._definir_proporcao("")
        self._org_manual = False
        self._idioma_original = ""
        self.cmb_original.blockSignals(True)
        self.cmb_original.clear()
        self.cmb_original.addItem(tr("automático (%s)") % (core.idioma_original_auto(self.film) or "?"), "")
        for idioma in sorted({f.idioma for f in self.film.audios if f.idioma}):
            self.cmb_original.addItem(idioma, idioma)
        self.cmb_original.blockSignals(False)
        self._organizar_auto()
        self._preencher_saida()

    def _organizacao(self):
        return core.Organizacao(ordem=list(self.ordem), manter=self._manter_param(), padrao_audio=self.padrao_audio,
                                padrao_legenda=self.padrao_legenda, idiomas=dict(self.idiomas_filme),
                                proporcao=self.proporcao)

    # ------------------------------------------------ proporcao da imagem (1.6.2)
    def _preencher_proporcao(self):
        """A caixinha: como no filme (com a proporcao dele), as comuns, a escolhida a mao e 'Outra...'."""
        c = self.cmb_proporcao
        c.blockSignals(True)
        c.clear()
        v = core.video_principal(self.film) if self.film else None
        atual = v.proporcao if v is not None else ""
        if atual and v.largura and v.altura:
            c.addItem(tr("Como no arquivo (%s, imagem de %dx%d)") % (atual, v.largura, v.altura), "")
        else:
            c.addItem(tr("Como no arquivo"), "")
        for p, rotulo in core.PROPORCOES:
            c.addItem(tr(rotulo), p)
        if self.proporcao and c.findData(self.proporcao) < 0:
            c.addItem(self.proporcao, self.proporcao)
        c.addItem(tr("Outra..."), "?")
        c.setCurrentIndex(max(0, c.findData(self.proporcao)))
        c.blockSignals(False)

    def _definir_proporcao(self, p):
        self.proporcao = core.normalizar_proporcao(p)
        self._preencher_proporcao()

    def _ao_escolher_proporcao(self, i):
        escolha = self.cmb_proporcao.itemData(i)
        if escolha == "?":
            texto, ok = QInputDialog.getText(self, tr("Proporção da imagem"),
                                             tr("Proporção em que o vídeo deve ser mostrado (ex.: 4:3, 16:9, 1.85:1, "
                                                "2.35):"), text=self.proporcao or "")
            p = core.normalizar_proporcao(texto) if ok else self.proporcao
            if ok and texto.strip() and not p:
                self.aviso(tr("Não entendi a proporção \"%s\". Use largura:altura, como 4:3 ou 16:9, ou um número "
                              "como 1.85.") % texto.strip())
                p = self.proporcao
            escolha = p
        if escolha == self.proporcao:
            self._preencher_proporcao()
            return
        self._definir_proporcao(escolha)
        if self.proporcao:
            self.log(tr("Proporção da imagem no arquivo final: %s (só a marcação do arquivo; a imagem é copiada sem "
                        "recodificar).") % self.proporcao)
        else:
            self.log(tr("Proporção da imagem no arquivo final: como no arquivo original."))

    def _organizar_auto(self):
        """
        Reaplica o padrao BDRemux PT-BR (ordem e o que entra) se a opcao estiver ligada e a pessoa nao tiver
        organizado a mao. A faixa padrao escolhida pela pessoa continua (sem escolha: o primeiro audio).
        """
        if self.film and self.chk_org_auto.isChecked() and not self._org_manual:
            org = core.organizar_padrao(self.film, self.dubs, self.legendas, self._idioma_original or None,
                                        self.idiomas_filme)
            self.ordem, self.manter = org.ordem, set(org.manter)
            return True
        return False

    def acao_padrao_saida(self, *_):
        if not self.film:
            return
        org = core.organizar_padrao(self.film, self.dubs, self.legendas, self._idioma_original or None,
                                    self.idiomas_filme)
        self.ordem, self.manter = org.ordem, set(org.manter)
        self.padrao_audio, self.padrao_legenda = None, org.padrao_legenda    # 1.6.9: a dos trechos (se houver)
        self._org_manual = False
        if any(d.eh_musica() for d in self.dubs):
            self.log(tr("Arquivo final no padrão de videoclipe: a música (padrão), depois o som original do clipe."))
        else:
            self.log(tr("Arquivo final no padrão BDRemux PT-BR: áudio PT-BR, áudio original, legenda PT-BR."))
        self._depois_de_mudar_saida()

    def _ao_mudar_org_auto(self, ligado):
        self.cfg.setValue("organizar_auto", "true" if ligado else "false")
        if ligado and self._organizar_auto():
            self._depois_de_mudar_saida()

    def _ao_mudar_idioma_original(self, *_):
        self._idioma_original = self.cmb_original.currentData() or ""
        if self._organizar_auto():
            self._depois_de_mudar_saida()

    def _mudou_a_lista(self):
        """Dublagens ou legendas entraram/sairam ou mudaram: reorganiza (se for automatico) e refaz a tabela."""
        self._organizar_auto()
        self._preencher_saida()
        for i, d in enumerate(self.dubs):      # coluna 'Padrao' da lista de dublagens
            it = self.tab.item(i, 4) if i < self.tab.rowCount() else None
            if it is not None:
                it.setText(tr("Sim") if self._eh_padrao(d) else "")

    def _organizou_a_mao(self):
        if not self._org_manual:
            self._org_manual = True
            self.log(tr("Organização feita à mão: o padrão automático não será reaplicado (use \"Aplicar o padrão "
                        "BDRemux PT-BR\" para voltar a ele)."))

    def _depois_de_mudar_saida(self):
        self._refresh_tabela()          # refaz tambem a tabela do arquivo final (veja _refresh_tabela)

    def _tipo_chave(self, k):
        return core.tipo_da_chave(self.film, k) if self.film else None

    def _efetivo(self):
        """(itens do arquivo final por tipo, audio padrao, legenda padrao)."""
        org = self._organizacao()
        itens = core.itens_saida(self.film, self.dubs, self.legendas, org)
        return (itens,) + core.padroes_efetivos(itens, org)

    def _eh_padrao(self, d):
        if not self.film:
            return d.padrao
        _, pa, _ = self._efetivo()
        return pa == ("dub", d)

    def _preencher_saida(self, selecionar=None):
        """Refaz a tabela do arquivo final: cada tipo na ordem em que vai ficar; o que nao entra fica cinza."""
        if selecionar is None:
            linhas = self.tab_filme.selectionModel().selectedRows() if self.tab_filme.selectionModel() else []
            if linhas and linhas[0].row() < len(self._linhas_saida):
                selecionar = self._linhas_saida[linhas[0].row()]
        self._preenchendo_filme = True
        try:
            if not self.film:
                self.tab_filme.setRowCount(0)
                self._linhas_saida = []
                self.lbl_manter.setText("")
                return
            self.ordem = core.completar_ordem(self.film, self.dubs, self.legendas, self.ordem)
            itens, pa, pl = self._efetivo()
            numero, n = {}, 1
            for t in core.TIPOS_ESCOLHIVEIS:
                for k in itens[t]:
                    numero[k] = n
                    n += 1
            fx = {f.idx: f for f in self.film.faixas}
            linhas = [k for t in core.TIPOS_ESCOLHIVEIS for k in self.ordem if self._tipo_chave(k) == t]
            extras = [f for f in self.film.faixas if f.tipo not in core.TIPOS_ESCOLHIVEIS]
            self._linhas_saida = linhas + [None] * len(extras)
            self.tab_filme.setRowCount(len(self._linhas_saida))
            cinza = QColor(130, 130, 130)
            for r, k in enumerate(linhas):
                tipo, entra = self._tipo_chave(k), k in numero
                manter = QTableWidgetItem("")
                if k[0] == "filme":
                    f = fx[k[1]]
                    manter.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled |
                                    Qt.ItemFlag.ItemIsSelectable)
                    origem = tr("filme #%d") % f.idx
                    codec = f.codec + (" %dch" % f.canais if f.canais else "") + \
                        (" → SRT" if f.codec in core.LEGENDAS_PARA_SRT else "")
                    idioma, titulo = self.idiomas_filme.get(f.idx) or f.idioma, f.titulo
                    marcas = [self._nome_marca(m) for m in ("forced", "comment", "hearing_impaired",
                                                            "visual_impaired", "attached_pic") if f.disposicao.get(m)]
                elif k[0] == "dub":
                    d = k[1]
                    manter.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                    manter.setToolTip(tr("Dublagens e legendas adicionadas sempre entram (para tirar, remova da lista)"))
                    origem = (tr("música: %s") if d.eh_musica() else tr("dublagem: %s")) % os.path.basename(d.arquivo)
                    codec = "FLAC" if core.vai_virar_flac(d, self.film) else (d.detalhe.split(" | ")[0])
                    idioma, titulo, marcas = d.idioma, d.nome, []
                else:
                    x = k[1]
                    manter.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                    manter.setToolTip(tr("Dublagens e legendas adicionadas sempre entram (para tirar, remova da lista)"))
                    origem = tr("legenda: %s") % os.path.basename(x.arquivo)
                    codec = x.codec + (" → SRT" if x.codec in core.LEGENDAS_PARA_SRT else "")
                    idioma, titulo = x.idioma, x.nome
                    marcas = ([tr("forçada")] if x.forcada else []) + \
                        ([tr("atraso %+d ms") % x.atraso_ms] if x.atraso_ms else [])
                manter.setCheckState(Qt.CheckState.Checked if entra else Qt.CheckState.Unchecked)
                self.tab_filme.setItem(r, self.COL_MANTER, manter)
                valores = {self.COL_NUM: str(numero[k]) if entra else "-", self.COL_TIPO: rot_tipo(tipo),
                           self.COL_IDIOMA: idioma, self.COL_TITULO: titulo, self.COL_MARCAS: ", ".join(marcas),
                           self.COL_CODEC: codec, self.COL_ORIGEM: origem}
                for c, v in valores.items():
                    it = QTableWidgetItem(v)
                    if not entra:
                        it.setForeground(cinza)
                    elif c == self.COL_IDIOMA and tipo in ("audio", "subtitle") and not core.idioma_definido(v):
                        it.setText("und")                    # 1.6: sem idioma: em destaque, para a pessoa definir
                        it.setForeground(QColor(255, 150, 60))
                        it.setToolTip(tr("Sem idioma: o player não vai saber dizer qual é. Use o botão \"Idioma...\" "
                                         "(faixas do filme) ou o campo Idioma (faixas adicionadas)."))
                    elif c == self.COL_IDIOMA and k[0] == "filme" and k[1] in self.idiomas_filme:
                        it.setToolTip(tr("Idioma corrigido (no arquivo original: %s)") % (fx[k[1]].idioma or "und"))
                    self.tab_filme.setItem(r, c, it)
                padrao = QTableWidgetItem("")
                if tipo in ("audio", "subtitle"):
                    padrao.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled |
                                    Qt.ItemFlag.ItemIsSelectable)
                    padrao.setCheckState(Qt.CheckState.Checked if entra and k in (pa, pl) else Qt.CheckState.Unchecked)
                    padrao.setToolTip(tr("Toca sozinha ao abrir o arquivo") if tipo == "audio" else
                                      tr("Aparece sozinha ao abrir o arquivo (normalmente deixe desmarcado)"))
                self.tab_filme.setItem(r, self.COL_PADRAO, padrao)
            for i, f in enumerate(extras, len(linhas)):
                valores = {self.COL_MANTER: tr("sempre"), self.COL_TIPO: rot_tipo(f.tipo), self.COL_IDIOMA: f.idioma,
                           self.COL_TITULO: f.titulo, self.COL_CODEC: f.codec, self.COL_ORIGEM: tr("filme #%d") % f.idx}
                for c in range(self.tab_filme.columnCount()):
                    self.tab_filme.setItem(i, c, QTableWidgetItem(valores.get(c, "")))
            self.tab_filme.resizeColumnsToContents()
            if selecionar is not None and selecionar in self._linhas_saida:
                self.tab_filme.selectRow(self._linhas_saida.index(selecionar))
            self.lbl_manter.setText(tr("Arquivo final: %d vídeo, %d áudio(s), %d legenda(s), nesta ordem.")
                                    % (len(itens["video"]), len(itens["audio"]), len(itens["subtitle"])))
        finally:
            self._preenchendo_filme = False
        self._atualizar_estado()

    def _chave_escolhida_saida(self):
        linhas = self.tab_filme.selectionModel().selectedRows() if self.tab_filme.selectionModel() else []
        r = linhas[0].row() if linhas else -1
        return self._linhas_saida[r] if 0 <= r < len(self._linhas_saida) else None

    def _ao_mudar_item_saida(self, item):
        """Clique numa caixinha da tabela do arquivo final: 'Manter' (faixas do filme) ou 'Padrão'."""
        if self._preenchendo_filme or not self.film or item.row() >= len(self._linhas_saida):
            return
        k = self._linhas_saida[item.row()]
        if k is None or item.column() not in (self.COL_MANTER, self.COL_PADRAO):
            return
        marcado = item.checkState() == Qt.CheckState.Checked
        tipo = self._tipo_chave(k)
        if item.column() == self.COL_MANTER:
            if k[0] != "filme":
                return
            if not marcado and tipo == "video" and not any(
                    f.idx != k[1] and f.idx in self.manter for f in self.film.videos):
                self.log(tr("O arquivo final precisa de um vídeo: essa faixa continua."))
            else:
                (self.manter.add if marcado else self.manter.discard)(k[1])
                self._organizou_a_mao()
        else:
            _, pa, pl = self._efetivo()
            if marcado and k[0] == "filme" and k[1] not in self.manter:
                self.manter.add(k[1])            # escolher como padrao uma faixa desmarcada: ela passa a entrar
                self._organizou_a_mao()
            if tipo == "audio":
                if marcado:
                    self.padrao_audio = k
                elif self.padrao_audio == k:
                    self.padrao_audio = None     # volta a ser o primeiro audio
                if not marcado and k == pa and self.padrao_audio is None and k == self._efetivo()[0]["audio"][0]:
                    self.log(tr("Um áudio sempre é o padrão (o primeiro, se nenhum for escolhido). Para trocar, "
                                "marque outro."))
            elif tipo == "subtitle":
                if marcado:
                    self.padrao_legenda = k
                elif pl == k:
                    self.padrao_legenda = None
            for d in self.dubs:                  # (projetos antigos guardavam isto na dublagem)
                d.padrao = self.padrao_audio == ("dub", d)
        self._depois_de_mudar_saida()

    def _marcar_saida(self, tudo):
        if not self.film:
            return
        self.manter = core.faixas_padrao(self.film) if tudo else \
            set(f.idx for f in (self.film.imagens or self.film.videos))
        self._organizou_a_mao()
        self._depois_de_mudar_saida()

    def _mover_saida(self, delta):
        """Sobe ou desce a faixa escolhida entre as do mesmo tipo (videos, audios e legendas nao se misturam)."""
        k = self._chave_escolhida_saida()
        if k is None:
            return
        tipo = self._tipo_chave(k)
        mesmas = [x for x in self.ordem if self._tipo_chave(x) == tipo]
        i = mesmas.index(k)
        j = i + delta
        if not 0 <= j < len(mesmas):
            return
        a, b = self.ordem.index(mesmas[i]), self.ordem.index(mesmas[j])
        self.ordem[a], self.ordem[b] = self.ordem[b], self.ordem[a]
        self._organizou_a_mao()
        self._refresh_tabela()
        self._preencher_saida(selecionar=k)

    def _ao_duplo_clique_saida(self, item):
        k = self._linhas_saida[item.row()] if item.row() < len(self._linhas_saida) else None
        if k is None:
            return
        if k[0] == "leg":
            self.acao_editar_legenda()
        elif k[0] == "dub" and k[1] in self.dubs:
            self.tab.selectRow(self.dubs.index(k[1]))
        elif k[0] == "filme" and item.column() == self.COL_IDIOMA:
            self.acao_idioma_da_faixa()

    def acao_idioma_da_faixa(self, *_):
        """Escolhe o idioma da faixa do filme selecionada na aba Arquivo final (1.6)."""
        k = self._chave_escolhida_saida()
        if not self.film or k is None or k[0] != "filme":
            return
        f = next((x for x in self.film.faixas if x.idx == k[1]), None)
        if f is None:
            return
        dlg = EscolherIdioma(self.idiomas_filme.get(f.idx) or f.idioma,
                             tr("Idioma da faixa de %s %d do filme%s:") % (
                                 rot_tipo(f.tipo), f.pos, " (%s)" % f.titulo if f.titulo else ""), self)
        if dlg.exec():
            self._definir_idioma_do_filme(f.idx, dlg.codigo())

    def _definir_idioma_do_filme(self, idx, codigo):
        """Guarda o idioma corrigido da faixa `idx` do filme (vai para o arquivo final; o original nao muda)."""
        f = next((x for x in self.film.faixas if x.idx == idx), None)
        if f is None:
            return
        c = core.normalizar_idioma(codigo)
        if c == core.normalizar_idioma(f.idioma):
            self.idiomas_filme.pop(idx, None)
        else:
            self.idiomas_filme[idx] = c
        self.log(tr("Idioma da faixa de %s %d do filme no arquivo final: %s.")
                 % (rot_tipo(f.tipo), f.pos, core.nome_do_idioma(c)))
        self._mudou_a_lista()

    def _manter_param(self):
        """None = todas as faixas do filme (mais simples para o FFmpeg)."""
        if not self.film or self.manter is None:
            return None
        todas = set(f.idx for f in self.film.faixas if f.tipo in core.TIPOS_ESCOLHIVEIS)
        return None if self.manter >= todas else set(self.manter)

    # ------------------------------------------------ legendas externas
    def acao_add_legenda(self, *_):
        pasta = self.cfg.value("pasta", "")
        caminhos, _ = QFileDialog.getOpenFileNames(
            self, tr("Adicionar legenda(s)"), pasta,
            tr("Legendas (*.srt *.ass *.ssa *.vtt *.sup *.idx *.sub *.mks *.mkv *.mp4);;Todos os arquivos (*)"))
        if caminhos:
            self._adicionar_legendas([os.path.normpath(c) for c in caminhos])

    @staticmethod
    def _idioma_pelo_nome(caminho):
        """'Filme.pt-BR.srt' / 'Filme.por.srt' / 'Filme.eng.forced.srt' -> codigo de 3 letras (ou '')."""
        partes = [p.lower() for p in os.path.basename(caminho).split(".")[1:-1]]
        tabela = {"pt-br": "por", "ptbr": "por", "pt": "por", "por": "por", "pob": "por", "br": "por",
                  "en": "eng", "eng": "eng", "es": "spa", "spa": "spa", "fr": "fre", "fre": "fre", "fra": "fre",
                  "it": "ita", "ita": "ita", "de": "ger", "ger": "ger", "deu": "ger", "ja": "jpn", "jpn": "jpn"}
        return next((tabela[p] for p in reversed(partes) if p in tabela), "")

    def _adicionar_legendas(self, caminhos):
        if not self.film:
            self.aviso(tr("Abra primeiro o filme de alta qualidade."))
            return
        novas = []
        vistos = []
        for c in caminhos:
            raiz, ext = os.path.splitext(c)
            if ext.lower() == ".sub" and os.path.isfile(raiz + ".idx"):
                c = raiz + ".idx"                     # VobSub: o .idx descreve o .sub
            if c in vistos:
                continue
            vistos.append(c)
            try:
                arq = core.sondar_arquivo(c)
            except Exception as e:
                self.erro(tr("Não consegui abrir a legenda"), str(e))
                continue
            if not arq.legendas:
                self.aviso(tr("Sem faixa de legenda em:\n%s") % c)
                continue
            self.cfg.setValue("pasta", os.path.dirname(c))
            if len(arq.legendas) == 1:
                escolhidas = [0]
            else:
                dlg = EscolherFaixas(arq, (), self, tipo="subtitle")
                if not dlg.exec():
                    continue
                escolhidas = dlg.escolhidas()
            nome_arq = os.path.basename(c).lower()
            for pos in escolhidas:
                f = arq.legendas[pos]
                if any(x.chave() == (os.path.abspath(c), pos) for x in self.legendas):
                    continue
                idioma = f.idioma if len(f.idioma) == 3 and f.idioma != "und" else (self._idioma_pelo_nome(c) or "por")
                forcada = f.forcada() or any(p in nome_arq for p in ("forced", "forcad", "forçad"))
                nome = f.titulo
                if not nome and core.eh_portugues(idioma):
                    nome = tr("Português (Brasil) - Forçada") if forcada else tr("Português (Brasil)")
                x = core.LegendaExterna(arquivo=c, faixa=pos, nome=nome, idioma=idioma, forcada=forcada,
                                        codec=f.codec, detalhe=f.rotulo())
                for d in self.dubs:                       # legenda do mesmo arquivo de uma dublagem: mesmo atraso
                    if os.path.normcase(os.path.abspath(d.arquivo)) == os.path.normcase(os.path.abspath(c)):
                        if d.trechos:
                            self.log(tr("Atenção: %s vem do mesmo arquivo de uma dublagem sincronizada por trechos; "
                                        "a legenda entra com um atraso só (ajuste em Editar legenda).")
                                     % os.path.basename(c))
                        else:
                            x.atraso_ms = d.atraso_ms
                            if abs(d.atempo - 1.0) > 1e-9:
                                self.log(tr("Atenção: a dublagem de %s teve a velocidade corrigida; a legenda não "
                                            "acompanha essa correção.") % os.path.basename(c))
                        break
                novas.append(x)
        if novas:
            self.legendas.extend(novas)
            self.log(tr("%d legenda(s) adicionada(s).") % len(novas))
            self._mudou_a_lista()
            self.abas.setCurrentIndex(0)

    def _legenda_escolhida(self):
        k = self._chave_escolhida_saida()
        return k[1] if k is not None and k[0] == "leg" else None

    def acao_editar_legenda(self, *_):
        x = self._legenda_escolhida()
        if x is None:
            return
        if x.trechos:                                   # 1.6.9: a legenda dos trechos abre o editor dela
            d = self._dub_da_legenda_trechos(x)
            if d is not None:
                self._abrir_legenda_trechos(d)
                return
        dlg = EditarLegenda(x, self)
        if dlg.exec():
            dlg.aplicar(x)
            self._mudou_a_lista()

    def acao_remover_legenda(self, *_):
        x = self._legenda_escolhida()
        if x is None:
            return
        self._tirar_legenda(x)
        self._mudou_a_lista()

    def _tirar_legenda(self, x):
        self.legendas = [y for y in self.legendas if y is not x]
        self.ordem = [k for k in self.ordem if not (k[0] == "leg" and k[1] is x)]
        if self.padrao_legenda == ("leg", x):
            self.padrao_legenda = None

    # ------------------------------------------------ 1.6.9: a legenda dos trechos sem dublagem
    def _dub_da_legenda_trechos(self, x, dubs=None):
        t = x.trechos or {}
        alvo = t.get("dub") or ()
        if len(alvo) != 2:
            return None
        for d in self.dubs if dubs is None else dubs:
            if os.path.normcase(os.path.abspath(d.arquivo)) == os.path.normcase(os.path.abspath(alvo[0])) and \
                    d.faixa == alvo[1]:
                return d
        return None

    def _legendas_trechos_de(self, d):
        return [x for x in self.legendas if x.trechos and self._dub_da_legenda_trechos(x, [d]) is d]

    def acao_legenda_trechos(self, *_):
        d = self._dub_atual()
        if not self.film:
            self.aviso(tr("Abra primeiro o filme de alta qualidade."))
            return
        if d is None or d.eh_musica():
            self.aviso(tr("Selecione uma dublagem na lista."))
            return
        if self._ocupado():
            return
        self._abrir_legenda_trechos(d)

    def _abrir_legenda_trechos(self, d):
        try:
            b = core.buracos(d, self.film, core.limite_da_faixa(d, self.film))
        except Exception:
            b = []
        if not b and not d.legenda_trechos:
            self.aviso(tr("Com a sincronia de agora, \"%s\" não tem trechos sem dublagem.\n\nEsta legenda é para "
                          "dublagem sincronizada trecho por trecho (Sincronizar trecho por trecho...) em que faltam "
                          "pedaços do filme: censura, corte diferente, começo ou fim que ela não tem.") % d.nome)
            return
        fontes = core.fontes_de_legenda(self.film, self.legendas)
        if not any(f["suportada"] for f in fontes) and not d.legenda_trechos:
            self.aviso(tr("Não achei uma legenda que dê para ler: nem no filme, nem nas legendas adicionadas.\n\n"
                          "Serve legenda de texto (SRT, ASS...) ou a PGS do Blu-ray (.sup). VobSub (DVD) e DVB não dá "
                          "para ler. Adicione a legenda no idioma original em \"Adicionar legenda...\" e abra de "
                          "novo."))
            return
        if self.player.tocando():
            self.player.parar()
        pausou = self.carregador.ocupado()
        if pausou:                                      # 1.6.10: um disco so: a legenda e as previas na frente
            self.carregador.pausar()
            self.lbl_onda.setText(tr("Onda: pausada enquanto o editor da legenda está aberto (continua depois)"))
        dlg = LegendaDosTrechos(self.film, d, fontes, self.ferr, self._previa_trechos(d), self)
        try:
            aceito = dlg.exec()
        finally:
            if pausou and not self._ocupado():
                self.carregador.retomar()
        if not aceito:
            return
        d.legenda_trechos = dlg.estado()
        self._aplicar_legenda_trechos(d, dlg.itens, dlg.tipo, dlg.conj)

    def _previa_trechos(self, d):
        """previa(modo, t0, t1) para o editor: 'filme' = o audio original; 'dub' = a dublagem como vai ficar."""
        if not self.film:
            return None
        film, ferr = self.film, self.ferr
        pos = self._pos_original(d)
        filme = (film.caminho, pos, film.audios[pos].codec) if pos is not None and film.audios else None
        dub = copy.deepcopy(d)
        original = self._original_para_previa(d)

        def previa(modo, t0, t1):
            if modo == "filme":
                if filme is None:
                    return None
                return lambda cancelar: previa_audio.Previa(ferr, "filme", t0, t1, filme=filme, cancelar=cancelar)
            return lambda cancelar: previa_audio.Previa(ferr, "dub", t0, t1, dub=dub, cancelar=cancelar,
                                                        original=original)
        return previa

    def _aplicar_legenda_trechos(self, d, itens, tipo, conj):
        """Escreve os arquivos e poe (ou tira) as faixas na lista de legendas do arquivo final."""
        try:
            feitos = core.escrever_legenda_trechos(self.film, d, self.ferr, self.dubs, None, itens, tipo, conj)
        except Exception as e:
            self.erro(tr("Não consegui escrever a legenda dos trechos sem dublagem"), str(e))
            return
        antigas = {(x.trechos or {}).get("papel"): x for x in self._legendas_trechos_de(d)}
        papeis = {r["papel"] for r in feitos}
        for p, x in antigas.items():
            if p not in papeis:
                self._tirar_legenda(x)
        for r in feitos:
            x = antigas.get(r["papel"])
            nova = x is None
            if nova:
                x = core.LegendaExterna(arquivo=r["arquivo"], trechos={"dub": [d.arquivo, d.faixa],
                                                                        "papel": r["papel"]})
                self.legendas.append(x)
            x.arquivo, x.faixa, x.codec, x.idioma = r["arquivo"], 0, r["codec"], r["idioma"]
            x.nome, x.atraso_ms = r["nome"], int(r["atraso_ms"])
            x.forcada = r["papel"] == "traducao"
            x.detalhe = tr("feita pelo EternalDub: as falas dos trechos sem dublagem de \"%s\"") % d.nome
            if r["papel"] == "traducao" and nova and self.padrao_legenda is None:
                self.padrao_legenda = ("leg", x)
            texto = tr("Legenda dos trechos sem dublagem (%s): %d fala(s) em %s") % (
                tr("tradução") if r["papel"] == "traducao" else tr("original"), r["falas"], r["arquivo"])
            if r["faltam"]:
                texto += tr("; %d em imagem ainda sem tradução ficaram de fora") % r["faltam"]
            self.log(texto + ".")
        if not feitos:
            self.log(tr("Legenda dos trechos sem dublagem: nenhuma faixa marcada (o que foi traduzido continua "
                        "guardado no projeto)."))
        self._mudou_a_lista()
        self._preencher_original_texto(d)

    def _preencher_original_texto(self, d):
        if d is self._dub_atual():
            self.lbl_preservar.setText(self._texto_original(d))

    def _ref_pos(self):
        d = self.cmb_ref.currentData()
        return int(d) if d is not None else 0

    def _ao_mudar_ref(self, _):
        self._ref_mostrada = False
        self._carregar_onda_ref()

    def _carregar_onda_ref(self):
        if not self.film:
            return
        chave = self._chave_ref()
        if chave in self._envs:
            self._mostrar_onda(chave, self._envs[chave], chave in self._completas)
        else:
            self.onda.set_ref(None, tr("Filme - faixa %d") % chave[1] + "   " + tr("(carregando...)"))
        self._garantir_ondas()

    # ------------------------------------------------ dublagens
    def acao_adicionar(self, *_):
        pasta = self.cfg.value("pasta", "")
        caminhos, _ = QFileDialog.getOpenFileNames(
            self, tr("Adicionar dublagem(ns)"), pasta,
            tr("Áudio/vídeo (*.mkv *.mka *.mp4 *.m4a *.mp3 *.ac3 *.eac3 *.dts *.flac *.wav *.aac *.ogg *.m2ts)"
               ";;Todos os arquivos (*)"))
        if caminhos:
            self._adicionar_arquivos([os.path.normpath(c) for c in caminhos], como_musica=False)

    def _confirmar(self, texto):
        """Pergunta de sim ou nao (um metodo so, para os testes poderem responder sem abrir janela)."""
        return QMessageBox.question(self, NOME_APP, texto,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == \
            QMessageBox.StandardButton.Yes

    def acao_adicionar_musica(self, *_):
        pasta = self.cfg.value("pasta", "")
        caminhos, _ = QFileDialog.getOpenFileNames(
            self, tr("Adicionar música (videoclipe)"), pasta,
            tr("Músicas (*.flac *.mp3 *.m4a *.aac *.ogg *.opus *.wav *.aif *.aiff *.wv *.ape *.alac *.wma *.mka)"
               ";;Todos os arquivos (*)"))
        if caminhos:
            self._adicionar_arquivos([os.path.normpath(c) for c in caminhos], como_musica=True)

    def _ref_sem_idioma(self):
        """A faixa de referencia (o som original do clipe) esta sem idioma, e ninguem o corrigiu ainda?"""
        try:
            f = self.film.audios[self._ref_pos()]
        except (AttributeError, IndexError):
            return False
        return not core.idioma_definido(self.idiomas_filme.get(f.idx) or f.idioma)

    def _adicionar_arquivos(self, caminhos, como_musica=None, escolha=None):
        """
        Adiciona audios ao projeto. 1.6: o FLUXO (dublagem ou musica) e o IDIOMA sao decididos pela pessoa no
        assistente de entrada, que aparece sempre; o programa nao adivinha mais pelo arquivo.
          como_musica: so pre-marca o fluxo no assistente (True/False: veio do botao "Adicionar musica" ou
                       "Adicionar dublagem"; None: arrastado para a janela, nada pre-marcado);
          escolha:     a decisao ja pronta, sem abrir o assistente (testes, projetos): {"fluxo": 'dublagem' ou
                       'musica', "idioma": codigo ou '*' (o de cada faixa), "pontas": 'auto'/'sempre'/'nunca',
                       "idioma_no_clipe": o som original do clipe leva o mesmo idioma, se estiver sem}.
        """
        if not self.film:
            self.aviso(tr("Abra primeiro o filme de alta qualidade."))
            return
        idiomas_filme = {f.idioma for f in self.film.audios if f.idioma}
        abertos = []
        for c in caminhos:
            try:
                arq = core.sondar_arquivo(c)
            except Exception as e:
                self.erro(tr("Não consegui abrir a dublagem"), str(e))
                continue
            if not arq.audios:
                self.aviso(tr("Sem faixa de áudio em:\n%s") % c)
                continue
            abertos.append((c, arq))
        if not abertos:
            return
        if escolha is None:
            inicial = None if como_musica is None else (fluxo.MUSICA if como_musica else fluxo.DUBLAGEM)
            antes = i18n.em_show()
            i18n.definir_show(False)                 # (o assistente fala dos dois casos, cada um com o seu texto)
            try:
                dlg = AssistenteEntrada([a for _, a in abertos], self.film, self, inicial, self._ref_sem_idioma())
                aceito = dlg.exec()
            finally:
                i18n.definir_show(antes)
            if not aceito:
                return
            escolha = dlg.escolha()
        fluxo_escolhido = escolha.get("fluxo")
        if fluxo_escolhido not in fluxo.FLUXOS:
            raise fluxo.FluxoInvalido(tr("Esta faixa não tem um fluxo definido (Dublagem ou Música). Adicione-a de "
                                         "novo pelo assistente de entrada."))
        eh_musica = fluxo_escolhido == fluxo.MUSICA
        pontas = escolha.get("pontas") or "auto"
        novas = []
        for c, arq in abertos:
            self.cfg.setValue("pasta", os.path.dirname(c))
            self._arquivos[c] = arq
            if len(arq.audios) == 1:
                escolhidas = [0]
            else:
                dlg = EscolherFaixas(arq, idiomas_filme, self, tipo="musica" if eh_musica else "audio")
                if not dlg.exec():
                    continue
                escolhidas = dlg.escolhidas()
            for pos in escolhidas:
                f = arq.audios[pos]
                if any(d.chave() == (os.path.abspath(c), pos) for d in self.dubs):
                    continue
                pedido = escolha.get("idioma") or ""
                idioma = core.normalizar_idioma(f.idioma if pedido in ("", "*") else pedido)
                if eh_musica:
                    vivo = bool(escolha.get("ao_vivo"))
                    d = core.Dublagem(arquivo=c, faixa=pos, nome=musica.nome_da_musica(arq, tr("Música")),
                                      idioma=idioma, detalhe=f.rotulo(), tipo=fluxo.MUSICA, modo_velocidade="fita",
                                      pontas_modo=pontas if pontas != "nunca" else "auto",
                                      seguir_pontas=pontas != "nunca", ao_vivo=vivo,
                                      preservar_original=bool(escolha.get("preservar", True)) if vivo else True)
                else:
                    padrao = tr("Dublagem PT-BR") if core.eh_portugues(idioma) or not core.idioma_definido(idioma) \
                        else tr("Dublagem (%s)") % core.nome_do_idioma(idioma)
                    d = core.Dublagem(arquivo=c, faixa=pos, nome=core.nome_sugerido(f.titulo, padrao),
                                      idioma=idioma, detalhe=f.rotulo(), tipo=fluxo.DUBLAGEM)
                novas.append(d)
                self.log(tr("%s (faixa %d) entrou pelo fluxo de %s; idioma: %s.")
                         % (os.path.basename(c), pos, fluxo.nome_da_faixa(d), core.nome_do_idioma(idioma)))
                if not core.idioma_definido(idioma):
                    self.log(tr("ATENÇÃO: %s ficou sem idioma (und). Escolha um no campo Idioma antes de gerar.")
                             % d.nome)
        if novas and escolha.get("idioma_no_clipe") and self._ref_sem_idioma():
            definidos = [d.idioma for d in novas if core.idioma_definido(d.idioma)]
            if definidos:                                  # o som original do clipe leva o idioma da musica
                ref = self.film.audios[self._ref_pos()]
                self.idiomas_filme[ref.idx] = definidos[0]
                self.log(tr("O som original do clipe (faixa %d) estava sem idioma: vai para o arquivo final como %s.")
                         % (ref.pos, core.nome_do_idioma(definidos[0])))
        if novas:
            self.dubs.extend(novas)
            n_mus = sum(1 for d in novas if d.eh_musica())
            if n_mus:
                self.log(tr("%d música(s) adicionada(s). Agora: Detectar atraso (F5).") % n_mus)
            if len(novas) - n_mus:
                self.log(tr("%d dublagem(ns) adicionada(s).") % (len(novas) - n_mus))
            self._reorganizar()
            self._refresh_tabela(len(self.dubs) - len(novas))

    def _reorganizar(self):
        """Depois de entrar (ou mudar de tipo) uma faixa: o padrao automatico, ou ao menos as musicas na frente."""
        if not self._organizar_auto() and self.film and not self._org_manual and any(d.eh_musica() for d in self.dubs):
            self.ordem = core.musicas_primeiro(self.film, self.dubs, self.legendas, self.ordem)

    def _dub_atual(self):
        r = self.tab.currentRow() if hasattr(self, "tab") else -1
        return self.dubs[r] if 0 <= r < len(self.dubs) else None

    def _refresh_tabela(self, selecionar=None):
        self._preencher_saida()
        if selecionar is None:
            selecionar = self.tab.currentRow()
        self.tab.blockSignals(True)
        self.tab.setRowCount(len(self.dubs))
        for i, d in enumerate(self.dubs):
            vals = [str(i + 1), d.nome, tr("%s : faixa %d") % (os.path.basename(d.arquivo), d.faixa),
                    self._texto_atraso(d), tr("Sim") if self._eh_padrao(d) else "", d.status]
            for c, v in enumerate(vals):
                self.tab.setItem(i, c, QTableWidgetItem(v))
        self.tab.blockSignals(False)
        if self.dubs:
            self.tab.selectRow(max(0, min(selecionar, len(self.dubs) - 1)))
        self._ao_selecionar()

    @staticmethod
    def _texto_atraso(d):
        vel = "  (x%.4f)" % (1.0 / d.atempo) if abs(d.atempo - 1.0) > 1e-9 else ""
        if d.trechos:
            aj = ("  %+d" % d.atraso_ms) if d.atraso_ms else ""
            return tr("%d trechos") % len(d.trechos) + aj + vel
        return "%+d%s" % (d.atraso_ms, vel)

    def _ao_selecionar(self):
        d = self._dub_atual()
        self._aplicar_modo_show()                   # 1.7: os textos de musica de um show falam do video
        self._carregando = True
        if d:
            self.ed_nome.setText(d.nome)
            self.ed_idioma.definir(d.idioma or "und")
            self.sp_atraso.setValue(d.atraso_ms)
            self.chk_padrao.setChecked(self._eh_padrao(d))
            self.cmb_tipo.setCurrentIndex(max(0, self.cmb_tipo.findData(fluxo.rotulo_da_faixa(d))))
            self.cmb_pontas.setCurrentIndex(max(0, self.cmb_pontas.findData(
                d.pontas_modo if d.seguir_pontas else "nunca")))
            self.chk_fita.setChecked(bool(d.seguir_fita))
            self.lbl_fita.setText(self._texto_fita(d))
            self.lbl_origem.setText(tr("%s  -  faixa %d  (%s)") % (d.arquivo, d.faixa, d.detalhe))
            self.lbl_vel.setText(self._texto_velocidade(d))
            self.lbl_pontas.setText(self._texto_pontas(d))
            self.lbl_camadas.setText(self._texto_camadas(d))
            self._preencher_original(d)
        else:
            self.ed_nome.clear()
            self.ed_idioma.definir("und")
            self.lbl_origem.setText("-")
            self.lbl_vel.setText("-")
            self.lbl_pontas.setText("-")
            self.lbl_fita.setText("-")
            self.lbl_camadas.setText("-")
            self.lbl_preservar.setText("-")
        self._carregando = False
        if id(d) != getattr(self, "_dub_do_painel", None):
            self.onda.emenda_sel = -1                         # outra dublagem: a emenda escolhida deixa de valer
            self._dub_do_painel = id(d)
        self._atualizar_estado()
        if d:
            self.onda.set_atraso(d.atraso_ms, d.atempo, d.trechos, core.curva_fita(d))
            self._mostrar_pontas_na_onda(d)
            self._mostrar_original_na_onda(d)
            self._carregar_onda_dub(d)
        else:
            self.onda.set_dub(None)
            self.onda.set_pontas()
            self.onda.set_originais([])
        self._atualizar_painel_emendas()

    # ------------------------------------------------ 1.6.8: o audio original onde a dublagem nao tem o trecho
    def _pos_original(self, d):
        """Faixa do filme que vai nos buracos de `d` (core.faixa_do_original) ou None."""
        return core.faixa_do_original(self.film, self._ref_pos(), d) if self.film else None

    def _buracos_original(self, d):
        """Trechos do filme (s) em que vai o audio original (vazio se nao vale para esta faixa)."""
        if not (self.film and d is not None and core.preenche_com_original(d, self.film)):
            return []
        try:
            return core.buracos(d, self.film, core.limite_da_faixa(d, self.film))
        except Exception:
            return []

    def _preencher_original(self, d):
        """Os controles da linha 'Original' para a dublagem `d` (sem disparar as edicoes)."""
        self.chk_preservar.setChecked(bool(d.preservar_original))
        self.chk_igualar.setChecked(bool(d.original_igualar))
        self.cmb_faixa_original.blockSignals(True)
        self.cmb_faixa_original.clear()
        if self.film and self.film.audios:
            auto = self._ref_pos() if core.eh_show(d) else core.faixa_do_original(self.film, self._ref_pos(), None)
            f = self.film.audios[auto] if auto is not None else None
            self.cmb_faixa_original.addItem(tr("Automático (faixa %d: %s)") % (auto, f.rotulo()) if f else
                                      tr("Automático"), -1)
            for f in self.film.audios:
                self.cmb_faixa_original.addItem(tr("Faixa %d: %s") % (f.pos, f.rotulo()), f.pos)
        else:
            self.cmb_faixa_original.addItem(tr("Automático"), -1)
        i = self.cmb_faixa_original.findData(d.original_faixa if d.original_faixa is not None else -1)
        self.cmb_faixa_original.setCurrentIndex(max(0, i))
        self.cmb_faixa_original.blockSignals(False)
        self.lbl_preservar.setText(self._texto_original(d))

    def _texto_original(self, d):
        txt = self._texto_original_audio(d)
        e = d.legenda_trechos if d is not None and not d.eh_musica() else None
        if e and self._legendas_trechos_de(d):
            feitas = sum(1 for v in (e.get("itens") or {}).values() if (v.get("traducao") or "").strip())
            txt += "\n" + tr("Legenda desses trechos: no arquivo final (%d fala(s) traduzidas).") % feitas
        return txt

    def _texto_original_audio(self, d):
        if core.eh_show(d):
            return self._texto_show_video(d)
        if d is None or d.eh_musica():
            return "-"
        if not d.preservar_original:
            return tr("Desligado: onde a dublagem não tem o trecho do filme fica silêncio.")
        if not self.film:
            return "-"
        if not core.vai_virar_flac(d, self.film):
            return tr("Com um atraso só, a dublagem entra por cópia exata e cobre o filme do jeito que ela é: o "
                      "original só entra numa dublagem montada (velocidade corrigida ou sincronia por trechos).")
        b = self._buracos_original(d)
        if not b:
            return tr("A dublagem cobre o filme inteiro: o original não vai ser usado.")
        total = sum(t1 - t0 for t0, t1 in b)
        maior = max(b, key=lambda x: x[1] - x[0])
        txt = tr("O original entra em %d trecho(s), %.1f s no total (o maior: %s a %s, %.1f s).") % (
            len(b), total, fmt_tempo(maior[0]), fmt_tempo(maior[1]), maior[1] - maior[0])
        if d.original_igualar:
            pos = self._pos_original(d)
            if d.original_ganho_db is not None and d.original_sinc == core.assinatura_original(d, pos):
                txt += " " + tr("Volume do original: %+.1f dB (igualado ao da dublagem).") % d.original_ganho_db
            else:
                txt += " " + tr("O volume é medido ao gerar (ou ao ouvir).")
        else:
            txt += " " + tr("As amostras do original vão sem mudança.")
        return txt

    def _texto_show_video(self, d):
        """1.7: a linha 'Video' de um show: onde entra o som do proprio video."""
        if not d.preservar_original:
            return tr("Desligado: onde o áudio do show não tem o trecho do vídeo fica silêncio.")
        if not self.film:
            return "-"
        if fluxo.estado(d) == fluxo.IMPORTADA:
            return tr("Depois de Detectar atraso (F5): onde o áudio do show não tem o trecho do vídeo, entra o som do "
                      "próprio vídeo.")
        b = self._buracos_original(d)
        if not b:
            return tr("O áudio do show cobre o vídeo inteiro: o som do vídeo não vai ser usado.")
        total = sum(t1 - t0 for t0, t1 in b)
        txt = tr("O som do vídeo entra em %d trecho(s), %.1f s no total: %s.") % (
            len(b), total, ", ".join("%s–%s" % (fmt_tempo(t0), fmt_tempo(t1)) for t0, t1 in b[:6]) +
            (" ..." if len(b) > 6 else ""))
        if d.original_igualar:
            pos = self._pos_original(d)
            if d.original_ganho_db is not None and d.original_sinc == core.assinatura_original(d, pos):
                txt += " " + tr("Volume do vídeo: %+.1f dB (igualado ao do show, sem distorcer).") % d.original_ganho_db
            else:
                txt += " " + tr("O volume é medido ao gerar (ou ao ouvir).")
        else:
            txt += " " + tr("As amostras do vídeo vão sem mudança.")
        return txt

    def _mostrar_original_na_onda(self, d):
        self.onda.set_originais(self._buracos_original(d))

    def _ed_original(self, marcado):
        d = self._dub_atual()
        if self._carregando or d is None:
            return
        d.preservar_original = bool(marcado)
        self._depois_de_mudar_original(d)

    def _ed_original_faixa(self, _):
        d = self._dub_atual()
        if self._carregando or d is None:
            return
        v = self.cmb_faixa_original.currentData()
        d.original_faixa = int(v) if v is not None else -1
        self._depois_de_mudar_original(d)

    def _ed_igualar(self, marcado):
        d = self._dub_atual()
        if self._carregando or d is None:
            return
        d.original_igualar = bool(marcado)
        self._depois_de_mudar_original(d)

    def _depois_de_mudar_original(self, d):
        self.lbl_preservar.setText(self._texto_original(d))
        self._mostrar_original_na_onda(d)
        self._atualizar_estado()
        self._reiniciar_audio()

    def _original_para_previa(self, d):
        """{"caminho", "pos", "ganho_db"} para a previa de `d` (None: a previa fica sem o original, como o arquivo)."""
        if not (self.film and d is not None and core.preenche_com_original(d, self.film)):
            return None
        pos = self._pos_original(d)
        if pos is None:
            return None
        g = None if d.original_igualar else 0.0
        if d.original_igualar and d.original_ganho_db is not None and \
                d.original_sinc == core.assinatura_original(d, pos):
            g = float(d.original_ganho_db)
        return {"caminho": self.film.caminho, "pos": pos, "ganho_db": g}

    def _texto_velocidade(self, d):
        """Texto da linha 'Velocidade' do editor."""
        if abs(d.atempo - 1.0) < 1e-9:
            txt = tr("normal")
        elif d.modo_velocidade == "fita":
            txt = tr("corrigida como fita (x%.5f; o tom muda %+.1f cents; só esta faixa vira FLAC)") % (
                1.0 / d.atempo, musica.cents(d.atempo))
        else:
            txt = tr("corrigida (atempo=%.6f; só esta dublagem será convertida para FLAC)") % d.atempo
        if d.trechos:
            txt += "   |   " + tr("sincronia por trechos: %d trechos (o Atraso acima é um ajuste fino somado a "
                                   "todos; só esta dublagem vira FLAC)") % len(d.trechos)
        if d.eh_musica() and self.film:
            txt += "   |   " + tr("termina junto com o vídeo (%s)") % fmt_tempo_ms(core.limite_da_faixa(d, self.film))
        return txt

    def _texto_pontas(self, d):
        """Texto das pontas (fade-in / fade-out) de uma musica, para o editor."""
        if not d.eh_musica():
            return "-"
        if not d.seguir_pontas:
            return tr("Desligado: a música começa e termina como no arquivo dela (e para no fim do vídeo).")
        if not d.pontas_sinc:
            return tr("Ainda não medidas (são medidas sozinhas depois de detectar o atraso, ou ao gerar o arquivo).")
        info = d.pontas_info or {}

        def fade(f):
            if f[1] - f[0] <= 0.03:                     # 1.6.7: um corte seco e dito como corte
                return tr("corte seco em %s") % fmt_tempo_ms(0.5 * (f[0] + f[1]))
            return musica.descrever_fade(f, fmt_tempo_ms)
        partes = []
        if d.fade_entrada:
            p = tr("começo: %s") % fade(d.fade_entrada)
            if info.get("musica_entra") is not None:
                p += " " + tr("(antes disso o clipe tem outro som: veja Camadas)")
            partes.append(p)
        if d.fade_saida:
            p = tr("fim: %s") % fade(d.fade_saida)
            if info.get("musica_sai") is not None:
                p += " " + tr("(depois disso o clipe tem outro som)")
            partes.append(p)
        no_comeco, no_fim = core.onde_o_video_corta(d, self.film) if self.film else (False, False)
        if partes:
            txt = "; ".join(partes)
        elif info and not info.get("ok"):                # 1.6.7: nao deu para medir (antes dizia "cabe inteira")
            txt = tr("não deu para medir (%s): a música fica sem fade, do jeito que está no arquivo dela") % {
                "nao_bate": tr("o som do clipe e a música não batem o bastante"),
                "sem_musica": tr("quase nada da música cai dentro do clipe"),
                "curto": tr("áudio curto demais")}.get(info.get("motivo"), info.get("motivo") or "?")
        elif d.pontas_modo == "auto" and not (no_comeco or no_fim):
            txt = tr("a master cabe inteira no vídeo: entra do primeiro ao último som dela, sem fade")
        elif d.pontas_modo == "auto":
            txt = tr("o clipe não faz fade onde o vídeo corta a música: ela entra e sai junto com o vídeo")
        else:
            txt = tr("o clipe não faz fade: a música entra e sai inteira")
        if core.pontas_desatualizadas(d):
            txt += "  " + tr("(medidas com outra sincronia: clique em Medir de novo, ou serão medidas ao gerar)")
        return txt

    def _mostrar_pontas_na_onda(self, d):
        if d is not None and d.eh_musica() and self.film:
            self.onda.set_pontas(d.fade_entrada if d.seguir_pontas else None,
                                 d.fade_saida if d.seguir_pontas else None, core.limite_da_faixa(d, self.film))
        else:
            self.onda.set_pontas()

    def _carregar_onda_dub(self, d):
        chave = (d.arquivo, d.faixa)
        if d.arquivo not in self._arquivos:
            try:
                self._arquivos[d.arquivo] = core.sondar_arquivo(d.arquivo)
            except Exception:
                pass
        if chave in self._envs:
            self._mostrar_onda(chave, self._envs[chave], chave in self._completas)
        else:
            self.onda.set_dub(None, d.nome + "   " + tr("(carregando...)"))
        self._garantir_ondas()

    def acao_remover(self, *_):
        if self.onda.hasFocus() and self.onda.emenda_sel >= 0:      # Del na onda com uma emenda escolhida: e a emenda
            self.acao_remover_emenda()
            return
        r = self.tab.currentRow()
        if 0 <= r < len(self.dubs):
            d = self.dubs[r]
            self._hist.pop(id(d), None)
            del self.dubs[r]
            if self.padrao_audio == ("dub", d):
                self.padrao_audio = None
            for x in [y for y in self.legendas if y.trechos and self._dub_da_legenda_trechos(y, [d]) is d]:
                self._tirar_legenda(x)                  # 1.6.9: a legenda dos trechos vai junto com a dublagem
            self._organizar_auto()
            self._refresh_tabela(r)

    def acao_mover(self, delta):
        """Muda a ordem das dublagens na lista E no arquivo final (as duas trocam de lugar entre si)."""
        r = self.tab.currentRow()
        n = r + delta
        if 0 <= r < len(self.dubs) and 0 <= n < len(self.dubs):
            a, b = ("dub", self.dubs[r]), ("dub", self.dubs[n])
            self.dubs[r], self.dubs[n] = self.dubs[n], self.dubs[r]
            if self.film:
                self.ordem = core.completar_ordem(self.film, self.dubs, self.legendas, self.ordem)
                i, j = self.ordem.index(a), self.ordem.index(b)
                self.ordem[i], self.ordem[j] = self.ordem[j], self.ordem[i]
            self._refresh_tabela(n)

    def acao_zerar(self, *_):
        d = self._dub_atual()
        if d:
            self._guardar_historico(d, "zerar", forcar=True)
            d.atraso_ms, d.atempo, d.status, d.trechos = 0, 1.0, "", None
            d.fade_entrada = d.fade_saida = None            # (as pontas e a fita dependem da sincronia)
            d.pontas_sinc, d.pontas_info = "", None
            d.deriva, d.fita_sinc = None, ""
            d.relatorio = None
            self._refresh_tabela()

    # ------------------------------------------------ editor
    def _ed_nome(self, texto):
        d = self._dub_atual()
        if d and not self._carregando:
            d.nome = texto
            self.tab.item(self.tab.currentRow(), 1).setText(texto)
            self._mudou_a_lista()

    def _ed_idioma(self, codigo):
        d = self._dub_atual()
        if d and not self._carregando:
            d.idioma = core.normalizar_idioma(codigo)
            self._mudou_a_lista()

    def _ed_tipo(self, *_):
        """
        Troca o FLUXO da faixa (Dublagem <-> Musica). 1.6: o que um fluxo mediu nao vale no outro, entao a sincronia
        e apagada (fluxo.trocar) e a pessoa confirma antes. Desfazer (Ctrl+Z) traz tudo de volta.
        """
        d = self._dub_atual()
        if d is None or self._carregando:
            return
        rotulo = self.cmb_tipo.currentData()
        novo = fluxo.MUSICA if rotulo == fluxo.SHOW else rotulo
        vivo = rotulo == fluxo.SHOW                 # 1.7: show e videoclipe medem de um jeito diferente
        if novo == d.tipo and vivo == bool(d.ao_vivo):
            return
        nome_novo = self.cmb_tipo.currentText()
        if fluxo.estado(d) != fluxo.IMPORTADA and not self._confirmar(
                tr("Trocar \"%s\" para o fluxo de %s?\n\nCada fluxo mede e monta de um jeito: a sincronia já medida "
                   "(atraso, velocidade, trechos) NÃO vale no outro e será apagada. Depois, use Detectar atraso de "
                   "novo.") % (d.nome, nome_novo)):
            self._carregando = True
            self.cmb_tipo.setCurrentIndex(max(0, self.cmb_tipo.findData(fluxo.rotulo_da_faixa(d))))
            self._carregando = False
            return
        self._guardar_historico(d, "fluxo", forcar=True)
        if not fluxo.trocar(d, novo):
            fluxo.limpar_sincronia(d)                # (musica <-> show: mesmo fluxo, outra medicao)
        d.ao_vivo = vivo
        self.log(tr("%s passou para o fluxo de %s (a sincronia foi apagada: meça de novo).") % (d.nome, nome_novo))
        self._reorganizar()
        self._refresh_tabela()

    def _ed_pontas(self, *_):
        d = self._dub_atual()
        if d is None or self._carregando:
            return
        modo = self.cmb_pontas.currentData() or "auto"
        antes = Historico.estado(d)
        d.seguir_pontas = modo != "nunca"
        if d.seguir_pontas:
            d.pontas_modo = modo
        self._guardar_historico(d, "pontas", antes, forcar=True)
        if d.seguir_pontas and core.pontas_desatualizadas(d) and self.film:
            self._medir_pontas(d)
        self._refresh_tabela()

    def acao_pontas(self, *_):
        """Mede no clipe como a musica selecionada comeca e termina (fade-in, fade-out, corte)."""
        d = self._dub_atual()
        if d is None or not d.eh_musica() or not self.film:
            return
        if not d.seguir_pontas:
            d.seguir_pontas = True
        self._medir_pontas(d)

    def _medir_pontas(self, d):
        """Tarefa: mede as pontas com uma copia da sincronia atual e aplica se ela nao tiver mudado no meio tempo."""
        film, ref, copia = self.film, self._ref_pos(), copy.deepcopy(d)

        def job(msg, prog, cancelar):
            return core.medir_pontas(film, ref, copia, cancelar, msg, prog)

        def pronto(res):
            if d not in self.dubs:
                return
            if core.assinatura_sinc(d) != res.get("sinc"):
                self.log(tr("A sincronia mudou enquanto as pontas eram medidas: meça de novo (ou elas serão medidas ao "
                            "gerar o arquivo)."))
                return
            antes = Historico.estado(d)
            core.aplicar_pontas(d, res)
            self._guardar_historico(d, "pontas", antes, forcar=True)
            self.log(self._resumo_pontas(d, res))
            self._refresh_tabela()
            self._avisar_fade_ignorado(d, res)
        self._submeter(tr("Medindo as pontas da música no clipe"), job, pronto)

    def _avisar_fade_ignorado(self, d, res):
        """
        No modo "Preservar a master", o clipe abaixa a musica bem antes de a master acabar e ela continua dentro do
        video: a master vai tocar inteira. E o que a pessoa pediu, mas ela precisa SABER (se a imagem ali ja for outra
        coisa, o certo e seguir o clipe). Avisa uma vez por faixa.
        """
        fade = (res.get("fades_ignorados") or {}).get("saida")
        sobra = (res.get("fim_da_master") or 0.0) - (fade[1] if fade else 0.0)
        if not fade or d.pontas_modo != "auto" or sobra < 2.0 or id(d) in self._avisos_de_fade:
            return
        self._avisos_de_fade.add(id(d))
        self.aviso(tr("O clipe abaixa a música de %s a %s, mas a master continua até %s, ainda dentro do vídeo.\n\n"
                      "Pela opção desta faixa (Preservar a master), ela vai tocar INTEIRA: %.0f s a mais que no "
                      "clipe.\n\nSe nesse trecho a imagem já é outra coisa (vinheta, outro programa), troque a opção "
                      "\"Pontas\" do painel da música para \"Seguir sempre o clipe\": aí ela some junto com o "
                      "clipe.") % (fmt_tempo_ms(fade[0]), fmt_tempo_ms(fade[1]),
                                   fmt_tempo_ms(res["fim_da_master"]), sobra))

    def _resumo_pontas(self, d, res):
        for ponta in res.get("recusadas") or []:           # 1.6: fade medido, mas o clipe TEM a musica ali
            self.log(tr("Pontas de %s: um fade medido no %s foi descartado (o clipe tem a música ali, no volume "
                        "normal).") % (d.nome, tr("começo") if ponta == "entrada" else tr("fim")))
        for ponta in res.get("ignoradas") or []:           # 1.6: fade do clipe por cima do comeco/fim da master
            self.log(tr("Pontas de %s: o clipe faz um fade no %s, mas a master cabe inteira no vídeo ali: ela entra "
                        "inteira (para copiar o fade, escolha \"Seguir sempre o clipe\").")
                     % (d.nome, tr("começo") if ponta == "entrada" else tr("fim")))
        if res.get("ok") and res.get("musica_entra") is not None and res.get("entrada"):
            self.log(tr("Pontas de %s: até %s o clipe tem outro som (a música ainda não está nele): a master só entra "
                        "ali, e esse som do clipe pode entrar inteiro pelas Camadas.")
                     % (d.nome, fmt_tempo_ms(res["entrada"][1])))
        if not res.get("ok"):
            motivo = {"nao_bate": tr("o som do clipe e a música não batem o bastante (a sincronia está certa?)"),
                      "sem_musica": tr("quase nada da música cai dentro do clipe"),
                      "curto": tr("áudio curto demais")}.get(res.get("motivo"), res.get("motivo") or "?")
            return tr("Pontas de %s: não deu para medir (%s). A música fica sem fade.") % (d.nome, motivo)
        return tr("Pontas de %s: %s") % (d.nome, self._texto_pontas(d))

    # ------------------------------------------------ a fita (VHS) de um videoclipe (1.5)
    def _texto_fita(self, d):
        """Texto da linha 'Fita' do editor (so para musicas)."""
        if not d.eh_musica():
            return "-"
        if not d.seguir_fita:
            return tr("Desligado: a música segue uma velocidade só.")
        if core.fita_desatualizada(d):
            return tr("Ainda não medida para a sincronia atual (é medida depois de detectar o atraso, ou ao gerar "
                      "o arquivo).")
        if not d.deriva:
            return tr("A fita estava estável (varia menos de 2 ms): nada a seguir.")
        lo, hi = musica.CurvaFita(d.deriva).faixa()
        return tr("A velocidade da fita varia ao longo da música: a música acompanha, corrigida de %+.0f a %+.0f ms "
                  "em volta do Atraso.") % (1000.0 * lo, 1000.0 * hi)

    def _ed_fita(self, marcado):
        d = self._dub_atual()
        if d is None or self._carregando:
            return
        antes = Historico.estado(d)
        d.seguir_fita = bool(marcado)
        self._guardar_historico(d, "fita", antes, forcar=True)
        if not self.film:
            self._refresh_tabela()
            return
        if marcado and core.fita_desatualizada(d):
            self._medir_fita(d)                          # (mede as pontas depois)
        elif d.seguir_pontas and core.pontas_desatualizadas(d):
            self._medir_pontas(d)                        # as pontas dependem da curva
        self._refresh_tabela()

    def acao_fita(self, *_):
        """Mede no clipe como a velocidade da fita variou ao longo da musica selecionada."""
        d = self._dub_atual()
        if d is None or not d.eh_musica() or not self.film:
            return
        d.seguir_fita = True
        self._medir_fita(d)

    def _medir_fita(self, d):
        """
        Tarefa: mede a fita com uma copia da sincronia atual e aplica se ela nao tiver mudado no meio tempo. Depois
        mede as pontas, que dependem da curva.
        """
        film, ref, copia = self.film, self._ref_pos(), copy.deepcopy(d)

        def job(msg, prog, cancelar):
            return core.medir_fita(film, ref, copia, cancelar, msg, prog)

        def pronto(res):
            if d not in self.dubs:
                return
            if core.assinatura_fita(d) != res.get("sinc") or int(d.atraso_ms) != res.get("atraso_ms"):
                self.log(tr("A sincronia mudou enquanto a fita era medida: meça de novo (ou ela será medida ao gerar "
                            "o arquivo)."))
                return
            antes = Historico.estado(d)
            core.aplicar_fita(d, res)
            self._guardar_historico(d, "fita", antes, forcar=True)
            self.log(self._resumo_fita(d, res))
            self._refresh_tabela()
            if d.seguir_pontas:
                self._medir_pontas(d)
        self._submeter(tr("Medindo a velocidade da fita no clipe"), job, pronto)

    # ------------------------------------------------ camadas: falas do clipe por cima da master (1.6.3)
    def _texto_camadas(self, d):
        """Texto da linha 'Camadas' do editor (so para musicas)."""
        if not d.eh_musica():
            return "-"
        if not d.camadas:
            return tr("O som do clipe ainda não foi comparado com a música (é feito ao gerar o arquivo, ou em \"Falas "
                      "do clipe...\").")
        todos = d.camadas.get("trechos") or []
        mantidos = core.camadas_mantidas(d)
        if not todos:
            txt = tr("O clipe não tem falas nem sons que a música não tenha: só a master.")
        elif not mantidos:
            txt = tr("%d trecho(s) do clipe com algo que a master não tem; nenhum fica na música.") % len(todos)
        else:
            txt = tr("Por cima da master: %s.") % ", ".join("%s-%s" % (core.fmt_tempo_curto(t["ini"]),
                                                                      core.fmt_tempo_curto(t["fim"]))
                                                           for t in mantidos)
            if d.camadas.get("abaixar", True) and any(t.get("curva") for t in mantidos):
                txt += " " + tr("A master é abaixada nesses trechos como no clipe.")
        if not core.camadas_valem(d, self._ref_pos()):
            txt += "  " + tr("(a sincronia mudou: os trechos são achados de novo ao gerar; as escolhas continuam)")
        return txt

    def acao_camadas(self, *_):
        """Procura de novo, na musica selecionada, falas do clipe que a master nao tem, e pergunta quais manter."""
        d = self._dub_atual()
        if d is None or not d.eh_musica() or not self.film or self._ocupado():
            return
        self._procurar_camadas([d], sempre_perguntar=True)

    def _procurar_camadas(self, alvos, ao_terminar=None, perguntar=True, sempre_perguntar=False):
        """
        Tarefa: core.falas_da_musica em cada musica de `alvos` (copias: a lista pode mudar enquanto isso). Trechos
        novos (que ninguem decidiu) sao perguntados (perguntar=False: nao entram; ficam para a proxima vez). Depois
        chama ao_terminar() (a geracao), a menos que a pessoa cancele a pergunta.
        """
        film, ref, ferr = self.film, self._ref_pos(), self.ferr
        copias = [(d, copy.deepcopy(d)) for d in alvos]

        def job(msg, prog, cancelar):
            achados = []
            for k, (d, c) in enumerate(copias):
                try:
                    achados.append((d, core.falas_da_musica(film, ref, c, cancelar, msg,
                                                            lambda v, k=k: prog(int((100 * k + v) / len(copias))))))
                except core.Cancelado:
                    raise
                except Exception as e:
                    msg(tr("%s: não consegui comparar o som do clipe com a música (%s); ela fica sem camadas.")
                        % (c.nome, str(e).strip().splitlines()[-1][:160] if str(e).strip() else type(e).__name__))
                    achados.append((d, None))
            return achados

        def pronto(achados):
            for d, res in achados:
                if res is None or d not in self.dubs:
                    continue
                if res["sinc"] != core.assinatura_camadas(d, ref):
                    self.log(tr("A sincronia de %s mudou enquanto o clipe era comparado: as camadas serão procuradas de "
                                "novo ao gerar.") % d.nome)
                    continue
                trechos = res["trechos"]
                if trechos and res.get("suspeito") and not sempre_perguntar:
                    for t in trechos:                        # quase certamente sincronia errada: nao pergunta
                        if not t["decidido"]:
                            t["manter"] = False
                    core.aplicar_camadas(d, res)
                    self.log(tr("Camadas de %s: o som do clipe não bate com a música em %.0f%% do tempo. Isso quase "
                                "sempre é sincronia errada (um corte do clipe não aplicado) ou outra versão da música, e "
                                "não fala: nada foi posto por cima. Se for mesmo fala, use \"Falas do clipe...\" no "
                                "painel da música.") % (d.nome, 100.0 * res.get("cobertura", 0.0)))
                    continue
                if trechos and (sempre_perguntar or (perguntar and res["novos"])):
                    r = self._perguntar_camadas(d, res)
                    if r is None:
                        self.log(tr("Camadas de %s: nada mudou (pergunta cancelada).") % d.nome)
                        if ao_terminar is not None:
                            self.log(tr("Geração cancelada."))
                        return
                    core.aplicar_camadas(d, res, r[0], r[1], r[2] if len(r) > 2 else None)
                else:
                    for t in trechos:                        # nao perguntado: o que ninguem decidiu nao entra
                        if not t["decidido"]:
                            t["manter"] = False
                    core.aplicar_camadas(d, res)
                self.log(self._resumo_camadas(d, res))
            self._refresh_tabela()
            if ao_terminar is not None:
                ao_terminar()
            elif sempre_perguntar and achados and achados[0][1] is not None and not achados[0][1]["trechos"]:
                self.aviso(tr("Não achei no clipe falas nem sons que a música não tenha: ela fica só com a master."))
        self._submeter(tr("Procurando no clipe falas e sons que a música não tem"), job, pronto)

    def _perguntar_camadas(self, d, res):
        """A janela das camadas: ({indice: manter}, abaixar), ou None se a pessoa cancelar."""
        if self.player.tocando():
            self.player.parar()
        dlg = PerguntarCamadas(self.film, d, res, self.ferr, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return dlg.resultado() + (dlg.modos_escolhidos(),)

    def _resumo_camadas(self, d, res):
        todos = (d.camadas or {}).get("trechos") or []
        mantidos = core.camadas_mantidas(d)
        if not todos:
            return tr("Camadas de %s: o clipe não tem falas nem sons que a música não tenha.") % d.nome
        partes = []
        for t in todos:
            partes.append("%s-%s %s" % (core.fmt_tempo_curto(t["ini"]), core.fmt_tempo_curto(t["fim"]),
                                        tr("(fica)") if t.get("manter") else tr("(não fica)")))
        txt = tr("Camadas de %s: %d trecho(s) do clipe com algo que a master não tem: %s.") % (
            d.nome, len(todos), "; ".join(partes))
        if mantidos and (d.camadas or {}).get("abaixar", True) and any(t.get("curva") for t in mantidos):
            txt += " " + tr("A master é abaixada nesses trechos como no clipe.")
        return txt

    def _resumo_fita(self, d, res):
        if not res.get("ok"):
            motivo = {"nao_bate": tr("o som do clipe e a música não batem o bastante (a sincronia está certa?)"),
                      "sem_musica": tr("quase nada da música cai dentro do clipe"),
                      "curto": tr("áudio curto demais")}.get(res.get("motivo"), res.get("motivo") or "?")
            return tr("Fita de %s: não deu para medir (%s). A música segue uma velocidade só.") % (d.nome, motivo)
        if not res.get("curva"):
            return tr("Fita de %s: estável (varia menos de 2 ms); a música segue uma velocidade só.") % d.nome
        lo, hi = res["faixa_ms"]
        return tr("Fita de %s: a velocidade variou ao longo da música (de %+.0f a %+.0f ms). A música vai acompanhar "
                  "essa variação (sobra cerca de %.1f ms).") % (d.nome, lo, hi, max(0.1, res["resto_ms"]))

    def _medir_sincronia_das(self, alvos):
        """Musicas recem-sincronizadas: mede a fita (e, depois dela, as pontas) ou so as pontas."""
        for a in alvos:
            if not a.eh_musica():
                continue
            if a.seguir_fita:
                self._medir_fita(a)
            elif a.seguir_pontas:
                self._medir_pontas(a)

    def _ed_atraso(self, valor):
        d = self._dub_atual()
        if d and not self._carregando:
            self._guardar_historico(d, "atraso")
            d.atraso_ms = int(valor)
            self.tab.item(self.tab.currentRow(), 3).setText(self._texto_atraso(d))
            self.onda.set_atraso(d.atraso_ms, d.atempo, d.trechos, core.curva_fita(d))
            self._mostrar_original_na_onda(d)
            if d.trechos:                                   # o ajuste fino desloca todas as emendas
                self._atualizar_painel_emendas()

    def _ed_padrao(self, marcado):
        """Faixa padrao = a que toca sozinha ao abrir o arquivo. Desmarcar volta para o primeiro audio."""
        d = self._dub_atual()
        if d and not self._carregando:
            if marcado:
                self.padrao_audio = ("dub", d)
            elif self.padrao_audio == ("dub", d):
                self.padrao_audio = None
            for o in self.dubs:
                o.padrao = self.padrao_audio == ("dub", o)
            if not marcado and self._eh_padrao(d):
                self.log(tr("Um áudio sempre é o padrão (o primeiro, se nenhum for escolhido). Para trocar, "
                            "marque outro."))
            self._refresh_tabela()

    def _nudge(self, delta):
        if self._dub_atual():
            self.sp_atraso.setValue(self.sp_atraso.value() + delta)

    def _onda_arrastou(self, ms):
        if self._dub_atual():
            self.sp_atraso.setValue(max(-3600000, min(3600000, ms)))

    # ------------------------------------------------ deteccao
    def acao_detectar(self, *_):
        d = self._dub_atual()
        if not (self.film and d) or self._ocupado():
            return
        caminho, ref, tipo, vivo = self.film.caminho, self._ref_pos(), d.tipo, core.eh_show(d)

        def job(msg, prog, cancelar):
            return core.detectar(caminho, ref, d.arquivo, d.faixa, cancelar, msg, prog, fluxo_da_faixa=tipo,
                                 ao_vivo=vivo)
        self._submeter(tr("Alinhando a música pelo som do clipe (lê o clipe e a música inteiros)") if d.eh_musica() else
                       tr("Detectando o atraso (análise rápida: lê só trechos do filme)"), job,
                       lambda r: self._aplicar_resultado([d], r, (d.arquivo, d.faixa)))

    def acao_detectar_faixa_arquivo(self, *_):
        d = self._dub_atual()
        if not (self.film and d) or self._ocupado():
            return
        if d.eh_musica():                       # (operacao do fluxo de dublagem: a musica e medida por ela mesma)
            self.acao_detectar()
            return
        try:
            arq = core.sondar_arquivo(d.arquivo)
        except Exception as e:
            self.erro(tr("Não consegui abrir o arquivo"), str(e))
            return
        itens = ["%d: %s" % (f.pos, f.rotulo()) for f in arq.audios]
        item, ok = QInputDialog.getItem(
            self, tr("Faixa usada na medição"),
            tr("Medir o atraso usando qual faixa deste arquivo?\n"
               "(o resultado vale para TODAS as dublagens que vieram deste arquivo)"),
            itens, core.faixa_ingles(arq), False)
        if not ok:
            return
        pos = int(item.split(":")[0])
        alvos = [x for x in self.dubs if os.path.abspath(x.arquivo) == os.path.abspath(d.arquivo)
                 and x.tipo == d.tipo]          # (so as faixas do mesmo fluxo)
        caminho, ref, origem = self.film.caminho, self._ref_pos(), d.arquivo

        def job(msg, prog, cancelar):
            return core.detectar(caminho, ref, origem, pos, cancelar, msg, prog, fluxo_da_faixa=fluxo.DUBLAGEM)
        self._submeter(tr("Detectando o atraso (faixa %d do arquivo)") % pos, job,
                       lambda r: self._aplicar_resultado(alvos, r, (origem, pos)))

    def acao_detectar_completo(self, *_):
        d = self._dub_atual()
        if not (self.film and d) or self._ocupado():
            return
        if d.eh_musica():                       # a musica ja e medida lendo os dois arquivos inteiros
            self.acao_detectar()
            return
        try:
            gb = os.path.getsize(self.film.caminho) / 1e9
        except OSError:
            gb = 0
        r = QMessageBox.question(
            self, NOME_APP,
            tr("A análise completa lê o filme INTEIRO (%.0f GB) e a dublagem inteira.\nNum HD isso leva vários "
               "minutos (a onda do filme aproveita a mesma leitura). Continuar?") % gb,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if r != QMessageBox.StandardButton.Yes:
            return
        caminho, ref = self.film.caminho, self._ref_pos()

        def job(msg, prog, cancelar):
            return core.detectar(caminho, ref, d.arquivo, d.faixa, cancelar, msg, prog, completo=True,
                                 fluxo_da_faixa=fluxo.DUBLAGEM)
        self._submeter(tr("Detectando o atraso (análise completa)"), job,
                       lambda res: self._aplicar_resultado([d], res, (d.arquivo, d.faixa)))

    def acao_detectar_video(self, *_):
        d = self._dub_atual()
        if not (self.film and d) or self._ocupado() or d.eh_musica():     # (so no fluxo de dublagem)
            return
        r = QMessageBox.question(self, NOME_APP,
                                 tr("Comparar os cortes de cena dos vídeos pode levar MUITO tempo com um UHD 4K "
                                    "(de vários minutos a mais de uma hora).\n\nA dublagem precisa estar num arquivo "
                                    "com vídeo.  Continuar?"),
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if r != QMessageBox.StandardButton.Yes:
            return
        film = self.film.caminho

        def job(msg, prog, cancelar):
            return core.detectar_video(film, d.arquivo, msg, cancelar)
        self._submeter(tr("Detectando o atraso pelo vídeo"), job,
                       lambda res: self._aplicar_resultado([d], res, (d.arquivo, d.faixa)))

    def _aplicar_resultado(self, alvos, r, medida=None):
        """medida = (arquivo, faixa) usados na medicao (a sincronia por trechos mede com a mesma faixa)."""
        try:                                        # 1.6: um resultado so vale para faixas do fluxo que o mediu
            for a in alvos:
                fluxo.conferir_resultado(a, r)
        except fluxo.FluxoInvalido as e:
            self.aviso(str(e))
            return
        st, conf = r["status"], r["confianca"]
        self.log(tr("Resultado (%s): %s, confiança %s, atraso %+d ms, velocidade x%.5f") %
                 (rot_metodo(r["metodo"]), i18n.rot_status(st), rot_conf(conf), r["atraso_ms"], 1.0 / r["atempo"]))
        if r.get("modo") == "rapido" and r.get("lido_filme_s"):
            self.log(tr("Análise rápida: leu só %s do filme e %s da dublagem (trechos espalhados).")
                     % (fmt_tempo(r["lido_filme_s"]), fmt_tempo(r["lido_dub_s"] or 0)))
        if r.get("falhas") and r.get("musica"):
            self.log(tr("Trechos do clipe sem a música (falas, vinheta, silêncio depois do fim): perto de %s.")
                     % ", ".join(fmt_tempo(t) for t in r["falhas"][:12]))
        elif r.get("falhas"):
            self.log(tr("Obs.: não achei a dublagem perto de %s do filme (cena sem música/efeitos, ou diferente?).")
                     % ", ".join(fmt_tempo(t) for t in r["falhas"]))
        mus = r.get("fluxo") == fluxo.MUSICA
        rel = r.get("relatorio") if mus else None
        if rel:
            self._registrar_relatorio(rel)
        if mus and r.get("fita_ms"):
            self.log(tr("A velocidade da fita varia ao longo do clipe (o atraso vai de %+.0f a %+.0f ms em volta da "
                        "média): ela vai ser medida e seguida.") % tuple(r["fita_ms"]))
        show = mus and r.get("ao_vivo") and all(core.eh_show(a) for a in alvos)
        if show and r.get("vivo"):
            self._registrar_prova_do_show(r["vivo"])
        if st == "BAIXA_CONFIANCA" or conf == "BAIXA":
            for a in alvos:
                a.status = tr("sem correspondência confiável")
            self._refresh_tabela()
            if r.get("motivo") and r.get("motivo") != "sem_prova":
                self.log(tr("Análise rápida: %s") % r["motivo"])
            if show:
                self.aviso(tr("Não encontrei o áudio do show no som do vídeo: nenhum trecho é provado pela forma de "
                              "onda.\n\nConfira se é a MESMA apresentação (outro dia do show, ou a versão de estúdio, "
                              "não batem amostra a amostra) e se a faixa de referência é a do som do vídeo (aba Arquivo "
                              "final). Se for um videoclipe com a gravação de estúdio, troque o fluxo para Música / "
                              "Track musical."))
                return
            if mus:
                self.aviso(tr("Não encontrei a música no som do clipe.\n\nConfira se é a mesma gravação (o clipe pode "
                              "usar outra versão: ao vivo, remix, edição de rádio) e se a faixa de referência é a do "
                              "som do clipe (aba Arquivo final). Também dá para arrastar a faixa laranja na onda para "
                              "alinhar na mão."))
                return
            self.aviso(tr("Não encontrei uma correspondência confiável entre a dublagem e o filme.\n\n"
                          "Opções (menu Sincronização):\n"
                          " - 'Detectar usando outra faixa do arquivo' (ex.: a faixa em inglês da mesma fonte);\n"
                          " - 'Detectar lendo os arquivos inteiros (lento)';\n"
                          " - 'Detectar pelo vídeo';\n"
                          " - ou arraste a faixa laranja na onda para alinhar na mão."))
            return
        if show:                                    # 1.7: show: aplica o que a onda provou e resume
            self._resultado_do_show(alvos, r)
            return
        if st == "OK":
            for a in alvos:
                self._guardar_historico(a, "deteccao", forcar=True)
                a.atraso_ms, a.atempo, a.trechos = r["atraso_ms"], 1.0, None
                a.deriva, a.fita_sinc = None, ""            # a curva e medida de novo em volta da sincronia nova
                a.relatorio = copy.deepcopy(rel)
                a.status = tr("detectado: %s, confiança %s") % (rot_metodo(r["metodo"]), rot_conf(conf))
        elif st in ("VELOCIDADE", "DERIVA"):
            modo = self._perguntar_velocidade(r, mus)
            for a in alvos:
                self._guardar_historico(a, "deteccao", forcar=True)
                a.atraso_ms, a.trechos = r["atraso_ms"], None
                a.deriva, a.fita_sinc = None, ""
                a.relatorio = copy.deepcopy(rel)
                a.atempo = r["atempo"] if modo else 1.0
                if modo:
                    a.modo_velocidade = modo
                a.status = (tr("velocidade corrigida (x%.4f), confiança %s") % (1 / r["atempo"], rot_conf(conf)) if modo
                            else tr("velocidade DIFERENTE, confiança %s") % rot_conf(conf))
        elif mus:                                   # CORTES numa musica: ja vem provados pelo alinhamento
            self._cortes_da_musica(alvos, r)
            return
        else:                                       # CORTES
            linhas = [tr("de %s a %s: %+d ms") % (fmt_tempo(g["ini"]), fmt_tempo(g["fim"]), g["atraso_ms"])
                      for g in r["grupos"]]
            cab = (tr("As versões têm CORTES diferentes: o atraso muda ao longo do filme (tempos do filme).")
                   if r.get("tempo_grupos") == "filme" else
                   tr("As versões têm CORTES diferentes: o atraso muda ao longo do filme."))
            self.log(tr("Trechos com atrasos diferentes: %s") % "; ".join(linhas))
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle(NOME_APP)
            box.setText(cab + "\n\n" + "\n".join(linhas[:12]))
            box.setInformativeText(
                tr("Um único atraso deixa parte das falas fora do lugar.\n\n"
                   "Sincronizar trecho por trecho (recomendado): o EternalDub mede o atraso a cada segundo e monta a "
                   "dublagem pedaço por pedaço. Onde a dublagem não tem um pedaço do filme (censura, corte "
                   "diferente) entra o áudio original do filme, no lugar exato; onde ela tem algo que não existe no "
                   "filme, esse pedaço sai. Com vídeo nos dois arquivos, cada corte grande é conferido pela imagem. "
                   "Só a dublagem vira FLAC (sem perdas); o filme não é tocado."))
            b_mapa = box.addButton(tr("Sincronizar trecho por trecho"), QMessageBox.ButtonRole.AcceptRole)
            b_um = box.addButton(tr("Usar um atraso só (%+d ms)") % r["atraso_ms"], QMessageBox.ButtonRole.ActionRole)
            box.addButton(tr("Cancelar"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(b_mapa)
            box.exec()
            for a in alvos:
                a.status = tr("CORTES diferentes - ver registro")
            if box.clickedButton() is b_um:
                for a in alvos:
                    self._guardar_historico(a, "deteccao", forcar=True)
                    a.atraso_ms, a.atempo, a.trechos = r["atraso_ms"], 1.0, None
                    a.deriva, a.fita_sinc = None, ""
            elif box.clickedButton() is b_mapa:
                arq, faixa = medida or (alvos[0].arquivo, alvos[0].faixa)
                self._iniciar_mapa(alvos, arq, faixa, r.get("atempo", 1.0), r["atraso_ms"],
                                   [g["atraso_ms"] for g in r["grupos"]])
                self._refresh_tabela()
                return                                  # as pontas sao medidas depois do mapa
            else:
                self._refresh_tabela()
                return
        self._refresh_tabela()
        self._medir_sincronia_das(alvos)                # musica: agora que esta no lugar, mede a fita e as pontas

    # ------------------------------------------------ 1.7: show / ao vivo
    def _registrar_prova_do_show(self, vivo):
        """O que a prova da forma de onda tirou ou aparou (EternalDub_alinhamento.provar_pedacos_ao_vivo)."""
        if vivo.get("janelas"):
            self.log(tr("Prova pela forma de onda: %d de %d janelas de 4 s acham o áudio do show no lugar.")
                     % (vivo.get("provadas", 0), vivo.get("janelas", 0)))
        for ini, fim, _motivo in vivo.get("tirados", []):
            self.log(tr("   de %s a %s: parecia bater com o áudio do show, mas a forma de onda não prova; fica o som do "
                        "vídeo") % (fmt_tempo_ms(ini), fmt_tempo_ms(fim)))
        for ini, fim, ini2, fim2 in vivo.get("aparados", []):
            self.log(tr("   trecho de %s a %s aparado para %s a %s (as pontas sem prova ficam com o som do vídeo)")
                     % (fmt_tempo_ms(ini), fmt_tempo_ms(fim), fmt_tempo_ms(ini2), fmt_tempo_ms(fim2)))

    def _resultado_do_show(self, alvos, r):
        """
        1.7: SHOW. Os pedacos provados pela onda viram a sincronia (aplicar_alinhamento, cortando); a velocidade, se
        diferente, e corrigida como fita (o video e a referencia de tempo). O resumo mostra onde entra o audio do show
        e onde fica o som do proprio video.
        """
        rel = r.get("relatorio") or {}
        for a in alvos:
            self._guardar_historico(a, "deteccao", forcar=True)
            m = core.aplicar_alinhamento(a, r, cortar=True)
            a.status = tr("show: %d trecho(s) com o áudio do show") % len(m["pedacos"])
        for c in rel.get("cortes", []):
            self.log("   " + self._descrever_corte(c))
        if abs(m["atempo"] - 1.0) > 1e-9:
            self.log(tr("Velocidade corrigida como fita: x%.5f (o tom muda %+.1f cents).")
                     % (1.0 / m["atempo"], musica.cents(m["atempo"])))
        self._refresh_tabela()
        d = alvos[0]
        lim = core.limite_da_faixa(d, self.film)
        itens = []
        coberto = 0.0
        for fi, ff, di in core.pedacos_efetivos(d):
            fim = min(ff, lim, fi + (core.duracao_da_faixa(d) - di) / float(d.atempo or 1.0))
            if fim > fi:
                coberto += fim - fi
                itens.append((fi, tr("de %s a %s: áudio do show (desde %s dele)") % (fmt_tempo(fi), fmt_tempo(fim),
                                                                                fmt_tempo(di))))
        so_video = tr("o som do próprio vídeo") if d.preservar_original else tr("silêncio")
        for t0, t1 in core._lacunas(d, self.film, lim, core.LACUNA_SHOW_MIN_S):
            itens.append((t0, tr("de %s a %s: só no vídeo (%s)") % (fmt_tempo(t0), fmt_tempo(t1), so_video)))
        linhas = [x for _t, x in sorted(itens, key=lambda v: v[0])]
        cobre = tr("O áudio do show cobre %.0f%% do vídeo.") % (100.0 * coberto / max(1e-9, lim))
        self.log(cobre)
        for linha in linhas:
            self.log("   " + linha)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(NOME_APP)
        box.setText(cobre + "\n\n" + "\n".join(linhas[:14]) + ("\n..." if len(linhas) > 14 else ""))
        box.setInformativeText(tr("Cada trecho com o áudio do show foi provado pela forma de onda (o mesmo som, amostra a "
                                  "amostra). Onde o vídeo tem outra coisa, fica %s, com cruzamentos curtos nas "
                                  "passagens. Confira as passagens ouvindo (F8) antes de gerar.") % so_video)
        box.exec()
        self._medir_sincronia_das(alvos)            # a fita e as pontas, agora com a sincronia do show

    # ------------------------------------------------ musica: o que o alinhamento guiado por referencia provou (1.6)
    _TIPOS_DE_DEFEITO = {"mudez": N_("mudez"), "ruido": N_("ruído ou estática"), "outro_som": N_("outro som por cima")}

    def _registrar_relatorio(self, rel):
        """Poe no Registro o que o alinhamento guiado por referencia achou (defeitos ignorados, candidatos recusados)."""
        if not rel.get("forma_de_onda"):
            self.log(tr("ATENÇÃO: o clipe e a música batem no ritmo, mas não deu para conferir pela forma de onda "
                        "(outra masterização muito diferente, ou velocidade corrigida mantendo o tom?). A sincronia "
                        "vale como aproximação e nenhum corte é proposto: confira de ouvido (F8)."))
            return
        self.log(tr("O clipe bate com a master em %.0f%% da música (conferido pela forma de onda; sobra %.1f ms).")
                 % (100.0 * rel.get("cobertura", 0.0), max(0.1, rel.get("resto_ms", 0.0))))
        if rel.get("polaridade", 1.0) < 0:
            self.log(tr("O som do clipe está com a polaridade invertida em relação à master (só a medição leva isso em "
                        "conta; a master não é alterada)."))
        for x in rel.get("defeitos", [])[:20]:
            self.log(tr("   defeito do clipe de %s a %s (%s): NÃO é corte; a master segue inteira ali")
                     % (fmt_tempo_ms(x["ini"]), fmt_tempo_ms(x["fim"]), tr(self._TIPOS_DE_DEFEITO.get(x["tipo"], x["tipo"]))))
        if len(rel.get("defeitos", [])) > 20:
            self.log(tr("   ... e mais %d defeitos do clipe (todos ignorados)") % (len(rel["defeitos"]) - 20))
        for x in rel.get("rejeitados", []):
            self.log(tr("   candidato a corte em %s (%+.0f ms) recusado: sem prova dos dois lados; a master segue "
                        "inteira ali") % (fmt_tempo_ms(x["t"]), 1000.0 * x["salto_s"]))

    @staticmethod
    def _descrever_corte(c):
        """Uma linha sobre um corte provado (EternalDub_alinhamento: salto_s > 0 pula para frente)."""
        if c["tipo"] == "pausa":
            return tr("%s: o clipe para a música por %.2f s (entra silêncio e ela continua de onde parou)") % (
                fmt_tempo_ms(c["t"]), c["silencio_s"])
        if c["salto_s"] >= 0:
            texto = tr("%s: o clipe pula %.3f s da música (esse pedaço da master sai)")
        else:
            texto = tr("%s: o clipe volta %.3f s na música (esse pedaço da master toca de novo)")
        linha = texto % (fmt_tempo_ms(c["t"]), abs(c["salto_s"]))
        if c["tipo"] == "micro":
            linha += " " + tr("[salto pequeno: quadros perdidos na captura ou emenda da fita]")
        return linha + "  " + tr("(prova: bate %.2f antes e %.2f depois)") % (c["ncc_antes"], c["ncc_depois"])

    def _perguntar_cortes(self, r, linhas):
        """Os cortes provados: 'aplicar', 'um' (um atraso so, sem cortar) ou None (cancelar)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(NOME_APP)
        cortes = (r.get("relatorio") or {}).get("cortes", [])
        if cortes and all(c.get("tipo") == "micro" for c in cortes):      # 1.6.1: so saltos pequenos do clipe
            topo = tr("O som do clipe tem %d salto(s) pequeno(s) (alguns milissegundos), provado(s) pelo próprio som "
                      "do clipe. A master acompanha cada um.") % len(linhas)
        else:
            topo = tr("O clipe é uma EDIÇÃO diferente da música: %d corte(s) provado(s) pelo som do clipe.") % len(linhas)
        box.setText(topo + "\n\n" + "\n".join(linhas[:12]))
        box.setInformativeText(
            tr("Cada corte foi provado dos dois lados: antes dele o clipe bate com a master num ponto; depois, em "
               "outro, e não mais no primeiro. A master é cortada exatamente nesses pontos, para espelhar o clipe; "
               "todo o resto dela entra sem alteração. Defeitos do clipe (mudez, estática, falas por cima) não "
               "cortam nada: estão listados no Registro.\n\nDepois, cada corte pode ser conferido e ajustado na aba "
               "Emendas (F9 ouve 3 s antes e depois).\n\nSem aplicar os cortes, a música fica fora de sincronia do "
               "primeiro corte em diante (a conferência do arquivo gerado vai acusar)."))
        b_ok = box.addButton(tr("Aplicar os cortes do clipe"), QMessageBox.ButtonRole.AcceptRole)
        b_um = box.addButton(tr("Não cortar (um atraso só: %+d ms)") % r["atraso_ms"], QMessageBox.ButtonRole.ActionRole)
        box.addButton(tr("Cancelar"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_ok)
        box.exec()
        return "aplicar" if box.clickedButton() is b_ok else ("um" if box.clickedButton() is b_um else None)

    def _cortes_da_musica(self, alvos, r):
        """CORTES no fluxo de musica: os pedacos ja vem provados no resultado; nada e medido de novo."""
        rel = r.get("relatorio") or {}
        linhas = [self._descrever_corte(c) for c in rel.get("cortes", [])]
        self.log(tr("Cortes de edição provados pelo som do clipe: %d") % len(linhas))
        for linha in linhas:
            self.log("   " + linha)
        resposta = self._perguntar_cortes(r, linhas)
        for a in alvos:
            a.status = tr("CORTES diferentes - ver registro")
        if resposta is None:
            self._refresh_tabela()
            return
        for a in alvos:
            self._guardar_historico(a, "deteccao", forcar=True)
            m = core.aplicar_alinhamento(a, r, cortar=resposta == "aplicar")
            if resposta == "aplicar":
                a.status = tr("cortes do clipe: %d trechos") % len(m["pedacos"])
            else:
                a.status = tr("um atraso só (os cortes do clipe não foram aplicados)")
        if abs(m["atempo"] - 1.0) > 1e-9:
            self.log(tr("Velocidade corrigida como fita: x%.5f (o tom muda %+.1f cents).")
                     % (1.0 / m["atempo"], musica.cents(m["atempo"])))
        self._refresh_tabela()
        self._medir_sincronia_das(alvos)                # a fita (uma curva so, mesmo com cortes) e as pontas

    def _medir_pontas_das(self, alvos):
        for a in alvos:
            if a.eh_musica() and a.seguir_pontas:
                self._medir_pontas(a)

    def _perguntar_velocidade(self, r, mus):
        """
        Velocidades diferentes: pergunta como corrigir. Devolve 'fita' (reamostra: o tom acompanha), 'tempo' (atempo:
        o tom nao muda) ou None (nao corrigir). Musica: 'fita' e o recomendado; dublagem: 'tempo' (como antes).
        """
        rr = 1.0 / r["atempo"]
        if mus:
            motivo = (tr("a música toca %.3f%% mais rápido que no clipe") if rr > 1 else
                      tr("a música toca %.3f%% mais devagar que no clipe")) % (abs(rr - 1.0) * 100.0)
            texto = tr("A música e o clipe têm VELOCIDADES diferentes:\n%s.\n\nCorrigir a velocidade? Ao gerar o "
                       "arquivo, SOMENTE a música será convertida para FLAC (o vídeo não é tocado).\n\n"
                       "Atraso depois da correção: %+d ms") % (motivo, r["atraso_ms"])
        else:
            if r["status"] == "VELOCIDADE":
                motivo = tr(r["descricao_velocidade"])
            else:
                motivo = tr("o atraso muda %.2f s por hora (velocidades um pouco diferentes)") % \
                    abs(r["deriva_s_por_hora"])
            texto = tr("A dublagem e o filme têm VELOCIDADES diferentes:\n%s.\n\nCorrigir a velocidade? Ao gerar o "
                       "arquivo, SOMENTE a dublagem será convertida para FLAC (o vídeo não é tocado).\n\n"
                       "Atraso depois da correção: %+d ms") % (motivo, r["atraso_ms"])
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(NOME_APP)
        box.setText(texto)
        box.setInformativeText(
            (tr("Como fita: a música é reamostrada, como uma fita tocando um pouco mais rápido ou mais devagar. O tom "
                "muda junto (aqui %+.1f cents; 100 cents = 1 semitom) e o tempo fica exato.\nSem corrigir, a música "
                "entra idêntica à master, mas vai saindo de sincronia ao longo do clipe.") if mus else
             tr("Como fita: a faixa é reamostrada, como uma fita tocando um pouco mais rápido ou mais devagar. O tom "
                "muda junto (aqui %+.1f cents; 100 cents = 1 semitom), o tempo fica exato e o som não ganha nenhum "
                "artefato.\nMantendo o tom: o filtro atempo estica o som sem mudar o tom. Ótimo para falas; em música "
                "sustentada pode deixar o som levemente \"aguado\".")) % musica.cents(r["atempo"]))
        b_fita = box.addButton(tr("Corrigir como fita (recomendado para música)") if mus else
                               tr("Corrigir como fita (o tom acompanha)"), QMessageBox.ButtonRole.AcceptRole)
        # 1.6: "mantendo o tom" (atempo) e do fluxo de dublagem; numa musica o tempo de cada som variaria alguns ms
        b_tom = None if mus else box.addButton(tr("Corrigir mantendo o tom (recomendado para falas)"),
                                                QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Não corrigir"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_fita if mus else b_tom)
        box.exec()
        return "fita" if box.clickedButton() is b_fita else \
            ("tempo" if b_tom is not None and box.clickedButton() is b_tom else None)

    # ------------------------------------------------ sincronia por trechos
    def acao_mapear(self, *_):
        d = self._dub_atual()
        if not (self.film and d) or self._ocupado():
            return
        if d.eh_musica():           # 1.6: na musica os cortes vem do alinhamento guiado por referencia (o de Detectar)
            self.acao_detectar()
            return
        try:
            arq = core.sondar_arquivo(d.arquivo)
        except Exception as e:
            self.erro(tr("Não consegui abrir o arquivo"), str(e))
            return
        pos = d.faixa
        if len(arq.audios) > 1:
            itens = ["%d: %s" % (f.pos, f.rotulo()) for f in arq.audios]
            item, ok = QInputDialog.getItem(
                self, tr("Faixa usada na medição"),
                tr("Medir trecho por trecho usando qual faixa deste arquivo?\n"
                   "(a própria dublagem funciona; uma faixa no idioma original da mesma fonte costuma ser ainda "
                   "melhor, e aí o resultado vale para TODAS as dublagens deste arquivo)"),
                itens, d.faixa, False)
            if not ok:
                return
            pos = int(item.split(":")[0])
        alvos = [d] if pos == d.faixa else \
            [x for x in self.dubs if os.path.abspath(x.arquivo) == os.path.abspath(d.arquivo) and x.tipo == d.tipo]
        centro = None if (d.trechos or (d.atraso_ms == 0 and abs(d.atempo - 1.0) < 1e-9)) else d.atraso_ms
        self._iniciar_mapa(alvos, d.arquivo, pos, d.atempo if centro is not None else 1.0, centro, None)

    def _iniciar_mapa(self, alvos, arquivo, faixa, atempo, centro_ms, grupos_ms):
        caminho, ref = self.film.caminho, self._ref_pos()
        try:
            gb = os.path.getsize(caminho) / 1e9
        except OSError:
            gb = 0
        if not core.em_cache(caminho, ref):
            r = QMessageBox.question(
                self, NOME_APP,
                tr("A sincronia por trechos precisa do áudio INTEIRO do filme (%.0f GB) e da dublagem. A onda do "
                   "filme ainda não foi lida por completo, então o filme será lido agora (num HD pode levar vários "
                   "minutos; fica guardado para as próximas vezes). Continuar?") % gb,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return

        def job(msg, prog, cancelar):
            return core.mapear(caminho, ref, arquivo, faixa, atempo, centro_ms, grupos_ms, cancelar, msg, prog,
                               fluxo_da_faixa=fluxo.DUBLAGEM)
        self._submeter(tr("Sincronizando trecho por trecho"), job, lambda m: self._aplicar_mapa(alvos, m))

    def _aplicar_mapa(self, alvos, m):
        try:                                        # 1.6: o mapa por trechos e do fluxo de dublagem
            for a in alvos:
                fluxo.conferir_resultado(a, m)
        except fluxo.FluxoInvalido as e:
            self.aviso(str(e))
            return
        n = len(m["pedacos"])
        self.log(tr("Sincronia por trechos: %d trechos, %d emendas; o mapa concorda com %.0f%% dos pontos medidos "
                    "com segurança.") % (len(m["trechos"]), len(m["cortes"]), m["concordancia"]))
        for t in m["trechos"]:
            self.log(tr("   %s a %s: atraso %+d ms") % (fmt_tempo(max(0.0, t["ini"])), fmt_tempo(t["fim"]),
                                                       round(t["atraso"] * 1000)))
        com_original = bool(alvos) and all(a.preservar_original for a in alvos)       # 1.6.8
        for c in m["cortes"]:
            sil = c.get("silencio", max(0.0, c["delta"]))
            rem = c.get("remocao", max(0.0, -c["delta"]))
            if sil > 0.0005:
                self.log((tr("   emenda em %s: a dublagem não tem %d ms do filme (entra o áudio original)") if com_original
                          else tr("   emenda em %s: %d ms de silêncio (a dublagem não tem esse pedaço)"))
                         % (fmt_tempo(c["t"]), round(sil * 1000)))
            if rem > 0.0005:
                self.log(tr("   emenda em %s: saem %d ms da dublagem (pedaço que não existe no filme)")
                         % (fmt_tempo(c["t"] + sil), round(rem * 1000)))
        sil_total = sum(c.get("silencio", max(0.0, c["delta"])) for c in m["cortes"])
        rem_total = sum(c.get("remocao", max(0.0, -c["delta"])) for c in m["cortes"])
        resumo = [tr("Trechos: %d   (emendas: %d)") % (len(m["trechos"]), len(m["cortes"])),
                  tr("Concorda com %.0f%% dos pontos medidos com segurança") % m["concordancia"],
                  (tr("Trechos do filme que a dublagem não tem (vai o áudio original): %.1f s") if com_original
                   else tr("Silêncio inserido no total: %.1f s")) % sil_total,
                  tr("Dublagem removida no total: %.1f s") % rem_total]
        feitas = [x for x in m.get("video") or [] if x.get("ok")]
        if m.get("video"):
            resumo.append(tr("Emendas conferidas pela imagem: %d de %d") % (len(feitas), len(m["video"])))
        if m["inicio_fora_s"] > 0.5:
            resumo.append(tr("Começo da dublagem que fica antes do filme (não entra): %.1f s") % m["inicio_fora_s"])
        if m["fim_fora_s"] > 0.5:
            resumo.append(tr("Fim da dublagem que passa do filme (não entra): %.1f s") % m["fim_fora_s"])
        for linha in resumo:
            self.log(linha)
        if len(m["trechos"]) <= 1 and abs(m["atempo"] - 1.0) < 1e-9:
            atr = int(round(m["trechos"][0]["atraso"] * 1000)) if m["trechos"] else 0
            for a in alvos:                     # um trecho so: atraso simples, montado por copia exata
                self._guardar_historico(a, "mapa", forcar=True)
                a.atraso_ms, a.atempo, a.trechos = atr, 1.0, None
                a.deriva, a.fita_sinc = None, ""
                a.status = tr("um atraso só serve (%+d ms)") % atr
            self._refresh_tabela()
            self._medir_sincronia_das(alvos)
            self.aviso(tr("O mapa achou um único trecho: um atraso só (%+d ms) serve para o filme inteiro.") % atr)
            return
        for a in alvos:
            self._guardar_historico(a, "mapa", forcar=True)
            a.trechos = [list(x) for x in m["pedacos"]]
            a.atempo, a.atraso_ms = m["atempo"], 0
            a.deriva, a.fita_sinc = None, ""            # (a fita nao e seguida com trechos)
            a.status = tr("sincronia por trechos: %d trechos") % n
        self._refresh_tabela()
        self._medir_pontas_das(alvos)
        self.aviso(tr("Sincronia por trechos pronta.\n\n%s\n\nA onda mostra a dublagem já no lugar (as emendas "
                      "ficam marcadas em vermelho). A lista completa das emendas está no Registro e na aba Emendas, onde "
                      "você pode ajustar cada uma à mão e ouvir o resultado (F8).\n\n"
                      "Confira com Gerar teste (5 min) e, no arquivo final, ouça alguns pontos das emendas.")
                   % "\n".join(resumo))

    # ------------------------------------------------ desfazer / refazer
    def _guardar_historico(self, d, tipo, estado=None, forcar=False):
        """
        Guarda o estado atual de `d` para o Desfazer. Ajustes seguidos do mesmo tipo (arrastar, repetir uma
        seta, girar o botao do atraso) viram UM passo so, a nao ser que `forcar`.
        """
        agora = time.monotonic()
        ult = self._ult_edicao
        junta = (not forcar) and ult is not None and ult[0] == id(d) and ult[1] == tipo and agora - ult[2] < 1.5
        self._ult_edicao = (id(d), tipo, agora)
        if junta:
            return
        h = self._hist.setdefault(id(d), Historico())
        if estado is None:
            h.guardar(d)
        else:
            h.passado.append(estado)
            del h.passado[:-h.LIMITE]
            h.futuro.clear()

    def _depois_de_historico(self, d):
        self._ult_edicao = None
        self._refresh_tabela()

    def acao_desfazer(self, *_):
        d = self._dub_atual()
        h = self._hist.get(id(d)) if d else None
        if h and h.desfazer(d):
            self._depois_de_historico(d)
            self._reiniciar_audio()
        else:
            self.log(tr("Nada para desfazer."))

    def acao_refazer(self, *_):
        d = self._dub_atual()
        h = self._hist.get(id(d)) if d else None
        if h and h.refazer(d):
            self._depois_de_historico(d)
            self._reiniciar_audio()
        else:
            self.log(tr("Nada para refazer."))

    # ------------------------------------------------ emendas: o modelo ligado a dublagem selecionada
    def _duracoes(self, d):
        """(fim do audio do filme, fim do audio da dublagem) em segundos; 0 = nao se sabe."""
        dur_f = dur_d = 0.0
        if self.film:
            try:
                dur_f = self.film.fim_audio(self._ref_pos())
            except IndexError:
                dur_f = self.film.duracao
        arq = self._arquivos.get(d.arquivo)
        if arq:
            try:
                dur_d = arq.fim_audio(d.faixa)
            except IndexError:
                dur_d = arq.duracao
        return dur_f, dur_d

    def _modelo_de(self, d, estado=None):
        """Modelo editavel da sincronia de `d` (ou do `estado` guardado: atraso_ms, atempo, trechos, status)."""
        atraso_ms, atempo, trechos = (d.atraso_ms, d.atempo, d.trechos) if estado is None else estado[:3]
        dur_f, dur_d = self._duracoes(d)
        if trechos:
            return emendas.MapaEditavel.de_trechos(trechos, atempo, dur_f, dur_d)
        return emendas.MapaEditavel.de_atraso(atraso_ms / 1000.0, atempo, dur_f, dur_d)

    @staticmethod
    def _ajuste_fino(d, estado=None):
        """Segundos que o atraso (ms) soma a TODOS os tempos do mapa (so existe quando ha sincronia por trechos)."""
        atraso_ms, trechos = (d.atraso_ms, d.trechos) if estado is None else (estado[0], estado[2])
        return atraso_ms / 1000.0 if trechos else 0.0

    def _gravar_modelo(self, d, m, aj):
        """Passa o modelo editado para a dublagem (aj = ajuste fino que ja estava somado ao mapa)."""
        if m.tem_emendas():
            d.trechos = m.para_trechos()
            d.atraso_ms = int(round(aj * 1000))
            d.status = tr("sincronia por trechos: %d trechos") % len(d.trechos)
        else:                                               # sem emendas: volta a um atraso so (copia exata)
            d.trechos = None
            d.atraso_ms = int(round((m.atraso_unico() + aj) * 1000))
            d.status = tr("um atraso só serve (%+d ms)") % d.atraso_ms

    def _amplitude(self, d):
        """(amplitude 10 ms, volume de referencia) da onda da dublagem para medir o som nas emendas, ou (None, 0)."""
        chave = (d.arquivo, d.faixa)
        env = self._envs.get(chave)
        if env is None or len(env) == 0:
            return None, 0.0
        c = self._amp_cache.get(chave)
        if c is None or c[0] is not env:
            amp = emendas.amplitude_do_envelope(env)
            c = self._amp_cache[chave] = (env, amp, emendas.referencia_de_nivel(amp))
        return c[1], c[2]

    def _emendas_da_onda(self, d, m=None):
        """Emendas de `d` para a onda e a tabela: tempos do filme (ja com o ajuste fino) e o som em cada uma."""
        m = m or self._modelo_de(d)
        aj = self._ajuste_fino(d)
        amp, ref = self._amplitude(d)
        saida = []
        for i, e in enumerate(m.emendas):
            nivel = emendas.nivel_da_emenda(m, i, amp, ref) if amp is not None else None
            saida.append({"t": e.t + aj, "silencio": e.silencio, "remocao": e.remocao, "nivel": nivel,
                          "som": emendas.classificar_nivel(nivel)})
        return saida

    def _atualizar_painel_emendas(self, selecionar=None):
        """Refaz a aba Emendas e as marcas da onda a partir da dublagem selecionada."""
        d = self._dub_atual()
        lista = self._emendas_da_onda(d) if d is not None else []
        self._atualizando_emendas = True
        try:
            self.onda.set_emendas(lista, selecionar)
            sel = self.onda.emenda_sel
            self.tab_em.setRowCount(len(lista))
            for i, e in enumerate(lista):
                quantia = e["silencio"] - e["remocao"]
                som = {"pausa": tr("pausa"), "baixo": tr("som baixo"), "alto": tr("SOM ALTO (pode cortar fala)")}.get(
                    e["som"], "-")
                com_original = d is not None and core.preenche_com_original(d, self.film)      # 1.6.8
                if quantia > 0:
                    texto = tr("entra o áudio original (a dublagem não tem esse pedaço)") if com_original else \
                        tr("entra silêncio (a dublagem não tem esse pedaço)")
                else:
                    texto = tr("sai um pedaço da dublagem (não existe no filme)")
                for c, v in enumerate((str(i + 1), fmt_tempo_ms(e["t"]), fmt_quantia(quantia), som, texto)):
                    it = QTableWidgetItem(v)
                    it.setToolTip(v)
                    if c == 3 and e["som"] == "alto":
                        it.setForeground(QColor(255, 140, 60))
                    self.tab_em.setItem(i, c, it)
            if 0 <= sel < len(lista):
                self.tab_em.selectRow(sel)
            else:
                self.tab_em.clearSelection()
            if d is None:
                self.lbl_emendas.setText("")
            elif not lista:
                self.lbl_emendas.setText(tr("Esta dublagem não tem emendas (um atraso só). Para criar uma, clique com "
                                            "o botão direito na onda ou use \"Adicionar na linha azul\": ela diz "
                                            "quanto silêncio entra (ou sai da dublagem) a partir daquele ponto."))
            else:
                total_sil = sum(e["silencio"] for e in lista)
                total_rem = sum(e["remocao"] for e in lista)
                self.lbl_emendas.setText(tr("Emendas: %d. Silêncio inserido: %.2f s. Removido da dublagem: %.2f s. "
                                            "Arraste as linhas vermelhas na onda, ou escolha uma na lista.")
                                         % (len(lista), total_sil, total_rem))
            self._sincronizar_controles_emenda(lista)
        finally:
            self._atualizando_emendas = False
        self._atualizar_estado()

    def _sincronizar_controles_emenda(self, lista=None):
        i = self.onda.emenda_sel
        d = self._dub_atual()
        lista = lista if lista is not None else (self._emendas_da_onda(d) if d else [])
        ok = d is not None and 0 <= i < len(lista)
        for w in (self.sp_em_tempo, self.sp_em_quantia):
            w.blockSignals(True)
        if ok:
            e = lista[i]
            self.sp_em_tempo.setValue(e["t"])
            self.sp_em_quantia.setValue(int(round((e["silencio"] - e["remocao"]) * 1000)))
            self._quantia_ant = self.sp_em_quantia.value()
        for w in (self.sp_em_tempo, self.sp_em_quantia):
            w.blockSignals(False)

    # ---- editar
    def _editar_emendas(self, operacao, tipo, forcar=False):
        """
        Aplica operacao(modelo, ajuste_fino) a sincronia da dublagem selecionada. A operacao devolve None quando
        nao fez nada (nesse caso nada muda e nada vai para o Desfazer). Devolve o que ela devolveu.
        """
        d = self._dub_atual()
        if d is None or self._ocupado():
            return None
        antes = Historico.estado(d)
        m, aj = self._modelo_de(d), self._ajuste_fino(d)
        r = operacao(m, aj)
        if r is None:
            return None
        self._guardar_historico(d, tipo, antes, forcar)
        self._gravar_modelo(d, m, aj)
        self._mostrar_edicao(d)
        return r

    def _mostrar_edicao(self, d, selecionar=None):
        """Atualiza tabela, onda e painel depois de uma edicao da sincronia de `d`."""
        if d in self.dubs:
            r = self.dubs.index(d)
            for c, v in ((3, self._texto_atraso(d)), (5, d.status)):
                if self.tab.item(r, c):
                    self.tab.item(r, c).setText(v)
        self._carregando = True
        self.sp_atraso.setValue(d.atraso_ms)
        self._carregando = False
        self.onda.set_atraso(d.atraso_ms, d.atempo, d.trechos, core.curva_fita(d))
        self._mostrar_original_na_onda(d)
        self._atualizar_painel_emendas(selecionar)

    def _emenda_escolhida(self):
        """(dublagem, indice da emenda escolhida) ou (None, -1)."""
        d, i = self._dub_atual(), self.onda.emenda_sel
        return (d, i) if d is not None and i >= 0 else (None, -1)

    def _ao_escolher_emenda_na_onda(self, i):
        self._atualizar_painel_emendas(i)
        if self.abas.currentIndex() == 0:               # estava na aba Arquivo final: mostra a aba Emendas
            self.abas.setCurrentIndex(1)

    def _ao_escolher_emenda_na_tabela(self):
        if self._atualizando_emendas:
            return
        linhas = self.tab_em.selectionModel().selectedRows()
        i = linhas[0].row() if linhas else -1
        self.onda.emenda_sel = i
        self.onda.update()
        self._sincronizar_controles_emenda()
        self._atualizar_estado()

    def _ao_comecar_arraste(self):
        d = self._dub_atual()
        if d is None:
            return
        self._arraste_base = Historico.estado(d)
        self._guardar_historico(d, "arraste", self._arraste_base, forcar=True)
        self._ult_edicao = (id(d), "atraso", time.monotonic())     # os ajustes deste arraste nao empilham de novo

    def _ao_terminar_arraste(self, modo):
        self._arraste_base = None
        if modo in ("emenda", "segmento", "dub"):
            self._atualizar_painel_emendas()
        if modo in ("emenda", "segmento", "dub", "cabeca"):
            self._reiniciar_audio()

    def _ao_arrastar_emenda(self, i, t_filme):
        """A pessoa esta arrastando a linha da emenda i ate t_filme (o mapa e refeito a partir de ANTES do arraste)."""
        d, base = self._dub_atual(), self._arraste_base
        if d is None or base is None:
            return
        m, aj = self._modelo_de(d, base), self._ajuste_fino(d, base)
        if not 0 <= i < len(m.emendas):
            return
        t = t_filme - aj
        if self.chk_ima.isChecked():
            amp, ref = self._amplitude(d)
            if amp is not None:
                t = emendas.encaixar_em_pausa(m, i, t, amp, ref)
        m.mover_emenda(i, t)
        self._gravar_modelo(d, m, aj)
        self._mostrar_edicao(d, i)

    def _ao_arrastar_segmento(self, t_clique, dx, so_este):
        d, base = self._dub_atual(), self._arraste_base
        if d is None or base is None:
            return
        m, aj = self._modelo_de(d, base), self._ajuste_fino(d, base)
        k = sum(1 for e in m.emendas if e.t + aj <= t_clique)         # trecho sob o clique
        m.deslocar_trecho(k, dx, so_este)
        self._gravar_modelo(d, m, aj)
        self._mostrar_edicao(d)

    def _ao_empurrar_emenda(self, i, dt):
        """Setas do teclado na onda: move a emenda i por dt segundos."""
        self._editar_emendas(lambda m, aj: m.mover_emenda(i, m.emendas[i].t + dt), "emenda_mover")
        self.onda.emenda_sel = i
        self._atualizar_painel_emendas(i)
        self._reiniciar_audio()

    def _empurrar_emenda_selecionada(self, dt):
        d, i = self._emenda_escolhida()
        if d is not None:
            self._ao_empurrar_emenda(i, dt)

    def _ed_emenda_tempo(self, valor):
        d, i = self._emenda_escolhida()
        if d is None or self._atualizando_emendas:
            return
        self._editar_emendas(lambda m, aj: m.mover_emenda(i, valor - aj), "emenda_mover")
        self._atualizar_painel_emendas(i)
        self._reiniciar_audio()

    def _ed_emenda_quantia(self, valor):
        d, i = self._emenda_escolhida()
        if d is None or self._atualizando_emendas:
            return
        if valor == 0:                      # quantia zero nao existe (a emenda seria inutil): pula para o lado oposto
            self.sp_em_quantia.setValue(1 if getattr(self, "_quantia_ant", 1) < 0 else -1)
            return
        self._quantia_ant = valor
        self._editar_emendas(lambda m, aj: m.definir_quantia(i, valor / 1000.0), "emenda_quantia")
        self._atualizar_painel_emendas(i)
        self._reiniciar_audio()

    def acao_add_emenda(self, *_, t=None):
        d = self._dub_atual()
        if d is None or self._ocupado():
            return
        if t is None:
            t = self.onda.cabeca if self.onda.cabeca is not None else max(0.0, self.onda.t0)
        q, ok = QInputDialog.getInt(
            self, tr("Adicionar emenda"),
            tr("Emenda em %s.\n\nQuantos milissegundos?\n  + (positivo): entra silêncio e o resto da dublagem fica "
               "mais tarde;\n  - (negativo): sai um pedaço da dublagem e o resto fica mais cedo.") % fmt_tempo_ms(t),
            200, -600000, 600000, 10)
        if not ok or q == 0:
            return
        i = self._editar_emendas(lambda m, aj: m.inserir_emenda(t - aj, q / 1000.0), "emenda_nova", forcar=True)
        if i is None:
            self.aviso(tr("Não coube uma emenda nesse ponto: precisa haver pelo menos 50 ms de dublagem de cada "
                          "lado (e a emenda não pode ficar antes de a dublagem começar)."))
            return
        self.onda.emenda_sel = i
        self._atualizar_painel_emendas(i)
        self.abas.setCurrentIndex(1)
        self._reiniciar_audio()

    def acao_remover_emenda(self, *_):
        d, i = self._emenda_escolhida()
        if d is None or self._ocupado():
            return
        if self._editar_emendas(lambda m, aj: m.remover_emenda(i) and True, "emenda_rem", forcar=True):
            self.onda.emenda_sel = min(i, len(d.trechos or []) - 2) if d.trechos else -1
            self._atualizar_painel_emendas(self.onda.emenda_sel)
            self._reiniciar_audio()

    def acao_pausa(self, *_):
        d, i = self._emenda_escolhida()
        if d is None or self._ocupado():
            return
        amp, ref = self._amplitude(d)
        if amp is None:
            self.aviso(tr("A onda da dublagem ainda não carregou: sem ela não dá para saber onde há pausas."))
            return
        def mover(m, aj):
            m.mover_emenda(i, emendas.melhor_posicao(m, i, amp, ref))
            return True
        self._editar_emendas(mover, "emenda_mover", forcar=True)
        self._atualizar_painel_emendas(i)
        self._reiniciar_audio()

    def acao_ir_para_emenda(self, *_):
        d, i = self._emenda_escolhida()
        if d is None:
            return
        t = self._emendas_da_onda(d)[i]["t"]
        self.onda.centralizar(t)
        self.onda.set_cabeca(max(0.0, t - 2.0))

    def acao_ouvir_emenda(self, *_):
        d, i = self._emenda_escolhida()
        if d is None:
            return
        t = self._emendas_da_onda(d)[i]["t"]
        self.onda.set_cabeca(max(0.0, t - 3.0))
        self._iniciar_audio(max(0.0, t - 3.0), t + 3.0)

    def _menu_da_onda(self, t, i, pos):
        m = QMenu(self)
        m.addAction(tr("Ouvir a partir daqui")).triggered.connect(lambda *_: self._ouvir_daqui(t))
        if self._dub_atual() is not None and not self._ocupado():
            m.addAction(tr("Adicionar emenda aqui...")).triggered.connect(lambda *_: self.acao_add_emenda(t=t))
            if i >= 0:
                self.onda.emenda_sel = i
                self._atualizar_painel_emendas(i)
                m.addSeparator()
                m.addAction(tr("Ouvir a emenda %d") % (i + 1)).triggered.connect(self.acao_ouvir_emenda)
                m.addAction(tr("Procurar uma pausa perto da emenda %d") % (i + 1)).triggered.connect(self.acao_pausa)
                m.addAction(tr("Remover a emenda %d") % (i + 1)).triggered.connect(self.acao_remover_emenda)
        m.exec(pos)

    # ------------------------------------------------ ouvir
    def _ouvir_daqui(self, t):
        self.onda.set_cabeca(t)
        self._iniciar_audio(t)

    def _ao_mover_cabeca(self, t):
        self.lbl_cabeca.setText("  " + fmt_tempo_ms(t) + "  ")

    def _ao_mudar_volume(self, v):
        self.player.definir_volume(v / 100.0)
        self.cfg.setValue("volume", v / 100.0)

    def acao_modo_audio(self, modo):
        if modo not in previa_audio.MODOS:
            return
        self._modo_audio = modo
        self.cfg.setValue("modo_audio", modo)
        self.cmb_modo.blockSignals(True)
        self.cmb_modo.setCurrentIndex(max(0, self.cmb_modo.findData(modo)))
        self.cmb_modo.blockSignals(False)
        self.a_modos[modo].setChecked(True)
        self._reiniciar_audio()

    def acao_inicio_audio(self, *_):
        self.player.parar()
        self.onda.set_cabeca(0.0)
        self._ao_mover_cabeca(0.0)
        self.onda.ver_inicio()

    def acao_tocar(self, *_):
        if self.player.tocando():
            t = self.player.parar()
            self.onda.set_cabeca(t)
            return
        t = self.onda.cabeca if self.onda.cabeca is not None else max(0.0, self.onda.t0)
        self._iniciar_audio(t)

    def _iniciar_audio(self, t_ini, t_fim=None):
        modo = self._modo_audio
        d = self._dub_atual()
        if modo in ("dub", "mix") and d is None:
            self.aviso(tr("Selecione uma dublagem na lista para ouvir."))
            return
        if modo in ("filme", "mix") and not self.film:
            self.aviso(tr("Abra o filme primeiro."))
            return
        ref = self._ref_pos()
        filme = None
        if self.film and modo in ("filme", "mix"):
            filme = (self.film.caminho, ref, self.film.audios[ref].codec)
        dub = copy.deepcopy(d) if d is not None and modo in ("dub", "mix") else None
        limite = core.limite_da_faixa(dub, self.film) if dub is not None and dub.eh_musica() and self.film else None
        if t_fim is None:
            t_fim = self.film.duracao if self.film and self.film.duracao else 1e5
        if t_ini >= t_fim - 0.2:
            t_ini = 0.0
        self._t_fim_audio = t_fim
        ferr = self.ferr
        self.onda.set_cabeca(t_ini)
        original = self._original_para_previa(d) if dub is not None else None     # 1.6.8
        self.player.tocar(lambda cancelar: previa_audio.Previa(ferr, modo, t_ini, t_fim, filme=filme, dub=dub,
                                                                 cancelar=cancelar, limite_s=limite,
                                                                 original=original), t_ini)

    def _reiniciar_audio(self):
        """Depois de uma edicao: se estava tocando, recomeca do ponto atual com o novo mapa."""
        if self.player.tocando():
            self._iniciar_audio(self.player.tempo_atual(), getattr(self, "_t_fim_audio", None))

    def _ao_posicao_audio(self, t):
        self.onda.set_cabeca(t, seguir=True)
        self._ao_mover_cabeca(t)

    def _ao_fim_audio(self):
        self.onda.set_cabeca(self.player.tempo_atual())

    def _ao_falha_audio(self, texto):
        self.log(tr("Não consegui tocar: %s") % texto)
        self.aviso(tr("Não consegui tocar o áudio:\n%s") % texto)

    def _ao_mudar_reproducao(self, tocando):
        S = QStyle.StandardPixmap
        self.a_tocar.setIcon(self.style().standardIcon(S.SP_MediaStop if tocando else S.SP_MediaPlay))
        if tocando:
            if self.carregador.ocupado():
                self.carregador.pausar()               # um disco so: a previa tem prioridade sobre a leitura das ondas
        elif not self._ocupado():
            self.carregador.retomar()
        self._atualizar_estado()

    # ------------------------------------------------ montagem
    def _descrever_saida(self, film, dubs, legs, org):
        """Linhas para o Registro: cada faixa do arquivo final, na ordem, com as marcas que vai ter."""
        itens = core.itens_saida(film, dubs, legs, org)
        pa, pl = core.padroes_efetivos(itens, org)
        fx = {f.idx: f for f in film.faixas}
        linhas, n = [], 1
        for t in core.TIPOS_ESCOLHIVEIS:
            for k in itens[t]:
                if k[0] == "filme":
                    f = fx[k[1]]
                    desc = tr("do filme: %s") % f.rotulo()
                elif k[0] == "dub":
                    desc = (tr("música: %s (%s)") if k[1].eh_musica() else tr("dublagem: %s (%s)")) % (
                        k[1].nome, k[1].idioma or "und")
                else:
                    desc = tr("externa: %s (%s)") % (k[1].nome or os.path.basename(k[1].arquivo), k[1].idioma or "und")
                marcas = core.disposicao(film, k, k in (pa, pl), fx)
                nomes = [self._nome_marca(m) for m in marcas.split("+")] if marcas != "0" else []
                linhas.append("  %d. %s - %s%s" % (n, rot_tipo(t), desc, "  [%s]" % ", ".join(nomes) if nomes else ""))
                n += 1
        return linhas

    @staticmethod
    def _nome_marca(m):
        """Nome de uma marca (disposition) do MKV para mostrar."""
        return {"default": tr("padrão"), "forced": tr("forçada"), "comment": tr("comentário"),
                "hearing_impaired": tr("para surdos"), "visual_impaired": tr("audiodescrição"),
                "attached_pic": tr("capa (imagem fixa)")}.get(m, m)

    SEM_BATER_MAX = 0.3       # conferencia final: mais que isto da musica sem bater com o clipe e um problema

    def _idiomas_antes_de_gerar(self):
        """Avisa das faixas de audio e legenda que iriam para o arquivo final sem idioma (und). True = pode gerar."""
        sem = [x for x in core.idiomas_planejados(self.film, self.dubs, self.legendas, self._organizacao())
               if x["tipo"] in ("audio", "subtitle") and x["idioma"] == "und"]
        if not sem:
            return True
        nomes = "\n".join("   %s %d: %s" % (rot_tipo(x["tipo"]), x["pos"] + 1, x["nome"]) for x in sem[:10])
        return self._confirmar(
            tr("Estas faixas vão para o arquivo final SEM IDIOMA (und):\n%s\n\nO player não vai saber dizer o idioma "
               "delas nem escolhê-las pelo idioma. Para definir: o campo Idioma (faixas adicionadas) ou o botão "
               "\"Idioma...\" da aba Arquivo final (faixas do filme).\n\nGerar assim mesmo?") % nomes)

    @staticmethod
    def _linhas_da_conferencia(idiomas, sinc):
        """
        O que a conferencia do arquivo gerado achou sobre os idiomas gravados e a sincronia de cada musica.
        Devolve (linhas, graves): todas as linhas do resumo e, a parte, as que sao um PROBLEMA (idioma que nao ficou
        como pedido; musica mais de 5 ms fora do som do clipe).
        """
        linhas, graves = [], []
        for x in idiomas:
            if not x["ok"]:
                graves.append(tr("ATENÇÃO: idioma da faixa de %s %d (%s): devia ser %s e ficou %s")
                              % (rot_tipo(x["tipo"]), x["pos"] + 1, x["nome"], x["idioma"], x["gravado"] or "?"))
                linhas.append(graves[-1])
        if idiomas and all(x["ok"] for x in idiomas):
            partes = ["%s %d: %s" % (rot_tipo(x["tipo"]), x["pos"] + 1, x["gravado"]) for x in idiomas
                      if x["tipo"] in ("audio", "subtitle")]
            if partes:
                linhas.append(tr("idiomas gravados e conferidos no arquivo: %s") % "; ".join(partes))
        for nome, c in sinc:
            if not c.get("ok"):
                linhas.append(tr("%s: a sincronia não pôde ser medida pela forma de onda no arquivo gerado (o clipe "
                                 "quase não tem a música?)") % nome)
            elif c["fora"]:
                graves.append(tr("%s: ATENÇÃO, mais de 5 ms fora do som do clipe em %s")
                              % (nome, ", ".join("%s (%+.0f ms)" % (fmt_tempo(t), ms) for t, ms in c["fora"][:8])))
                linhas.append(graves[-1])
            elif c.get("janelas") and c["sem_musica"] > Janela.SEM_BATER_MAX * c["janelas"]:
                graves.append(tr("%s: ATENÇÃO, em %d dos %d s com música ela não bate com o som do clipe: ou ele "
                                 "não a tem ali, ou ela está fora do lugar (um corte do clipe não aplicado?). No "
                                 "resto: de %+.1f a %+.1f ms")
                              % (nome, c["sem_musica"], c["janelas"], c["min_ms"], c["max_ms"]))
                linhas.append(graves[-1])
            else:
                linhas.append(tr("%s: sincronia medida no arquivo gerado, a cada segundo (%d pontos): de %+.1f a %+.1f "
                                 "ms (mediana %+.1f ms)") % (nome, c["n"], c["min_ms"], c["max_ms"], c["mediana_ms"])
                              + (" " + tr("[contra o som do clipe original, que não entrou no arquivo]")
                                 if c.get("referencia") == "original" else ""))
        return linhas, graves

    def _corrigir_pela_conferencia(self, teste, saida, sinc, pares, resumo):
        """
        1.6.1: a conferencia achou uma musica fora do som do clipe E a causa foi achada e provada (trechos curtos do
        clipe com a musica deslocada: core.micro_desvios_da_musica). Mostra o que foi achado e oferece a correcao;
        aceita, ela vai para as musicas da lista e o arquivo e gerado de novo no mesmo lugar (e conferido outra vez).
        pares: [(musica da lista, copia usada ao gerar)]. Devolve 'aplicada', 'recusada' ou None (nada a oferecer).
        """
        propostas = [(nome, c, p, usada) for nome, c, p, usada in sinc if p and p.get("trechos")]
        if not propostas:
            return None
        linhas = []
        for nome, c, p, _u in propostas:
            if c.get("fora"):
                pior = max(c["fora"], key=lambda x: abs(x[1]))
                linhas.append(tr("%s: %d ponto(s) mais de 5 ms fora do som do clipe (até %+.0f ms, em %s).")
                              % (nome, len(c["fora"]), pior[1], fmt_tempo(pior[0])))
            else:
                linhas.append(tr("%s: trechos curtos demais para a medida a cada segundo, achados quadro a quadro:")
                              % nome)
            for x in p["achados"]:
                linhas.append("   " + tr("de %s a %s: o som do clipe está %+.1f ms fora do resto")
                              % (fmt_tempo_ms(x["ini"]), fmt_tempo_ms(x["fim"]), 1000.0 * x["d"]))
        if not self._perguntar_correcao(linhas, saida, resumo):
            self.log(tr("Correção não aplicada: o arquivo gerado continua com a música fora nesses pontos (gere de "
                        "novo para ver a correção outra vez)."))
            return "recusada"
        aplicadas = []
        for nome, _c, p, usada in propostas:
            orig = next((o for o, u in pares if u is usada), None)
            if orig is None or orig not in self.dubs:
                continue
            self._guardar_historico(orig, "correcao", forcar=True)
            if core.aplicar_micro(orig, p):
                aplicadas.append(nome)
                self.log(tr("Correção de %s: %d trecho(s) do clipe deslocado(s); micro-cortes:") % (nome, len(p["achados"])))
                for corte in p["cortes"]:
                    self.log("   " + self._descrever_corte(corte))
        if not aplicadas:
            self.aviso(tr("Não deu para aplicar a correção: a sincronia da música mudou enquanto o arquivo era gerado. "
                          "Gere o arquivo de novo (a conferência procura a causa outra vez)."))
            return "recusada"
        self._refresh_tabela()
        self._ao_selecionar()
        self.log(tr("Gerando de novo, no mesmo arquivo, com a correção: %s") % saida)
        self.acao_gerar(teste, caminho=saida, correcao=True)
        return "aplicada"

    def _perguntar_correcao(self, linhas, saida, resumo):
        """A causa achada pela conferencia e a correcao: True = corrigir e gerar de novo."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(NOME_APP)
        box.setText(tr("A conferência achou a música fora do lugar em alguns segundos. Achei a causa e a correção."))
        box.setInformativeText(
            "\n".join(linhas) + "\n\n" +
            tr("CAUSA: nesses trechos o próprio som do clipe está alguns milissegundos fora do resto dele (quadros "
               "perdidos ou repetidos na captura, ou uma emenda da fita). Cada trecho foi provado pelo som do clipe, "
               "quadro a quadro, dos dois lados, e confirmado em todas as frequências.\n\nCORREÇÃO: a master "
               "acompanha esses saltos, com um micro-corte de alguns milissegundos em cada ponta. Todo o resto continua "
               "idêntico. O arquivo é gerado de novo no mesmo lugar e conferido outra vez."))
        box.setDetailedText(tr("Arquivo gerado:\n%s\n\nConferência completa:\n%s") % (saida, resumo))
        b_sim = box.addButton(tr("Corrigir e gerar de novo"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Agora não"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_sim)
        box.exec()
        return box.clickedButton() is b_sim

    def _problema_na_conferencia(self, saida, idiomas, sinc, graves, resumo, correcao=False, recusada=False,
                                 img=None):
        """
        O que a conferencia achou e NAO foi corrigido, com o que fazer em cada caso (1.6.1: antes so dizia "nao
        publique"; o que fazer ficava escondido nos detalhes). Devolve True se mostrou a janela de erro (False: o
        unico problema era uma correcao que a pessoa acabou de ver e deixou para depois).
        """
        partes = []
        for x in idiomas:
            if not x["ok"]:
                partes.append(tr("Idioma da faixa de %s %d (%s): devia ser %s e ficou %s.\nO que fazer: na aba Arquivo "
                                 "final, selecione a faixa e use \"Idioma...\"; depois gere de novo.")
                              % (rot_tipo(x["tipo"]), x["pos"] + 1, x["nome"], x["idioma"], x["gravado"] or "?"))
        if img is not None and not img["ok"]:
            partes.append(tr("Proporção da imagem: devia ser %s e ficou %s.\nO que fazer: abra o arquivo no player e "
                             "veja se a imagem está na forma certa. Se não estiver, gere de novo; se continuar, "
                             "atualize o FFmpeg (é ele que grava a marcação).") % (img["pedida"], img["gravada"] or "?"))
        for nome, c, p, _u in sinc:
            if not c.get("ok"):
                continue
            if c["fora"]:
                if recusada and p and p.get("trechos"):
                    continue                             # (a pessoa viu a correcao e preferiu deixar para depois)
                t0, t1 = min(t for t, _ in c["fora"]), max(t for t, _ in c["fora"])
                pior = max(c["fora"], key=lambda x: abs(x[1]))
                txt = tr("%s: a música ficou mais de 5 ms fora do som do clipe entre %s e %s (até %+.0f ms).") % (
                    nome, fmt_tempo(max(0.0, t0 - 2.0)), fmt_tempo(t1 + 2.0), pior[1])
                if correcao:
                    txt += "\n" + tr("(A correção dos trechos deslocados já foi aplicada; isto sobrou.)")
                elif p is not None:
                    txt += "\n" + tr("Procurei a causa no som do clipe (trechos curtos deslocados) e não achei nada que "
                                     "desse para provar: o som do clipe ali é fraco, tem outro som por cima ou é outra "
                                     "mixagem.")
                txt += "\n" + tr("O que fazer:\n1. Abra o arquivo gerado e ouça esse trecho, olhando a imagem.\n2. Se a "
                                 "música estiver no lugar: a medida ali não é confiável (o som do clipe atrapalha). Pode "
                                 "publicar.\n3. Se estiver fora: na aba Emendas, confira o corte mais perto desse ponto "
                                 "(F9 ouve 3 s antes e depois) ou refaça Detectar atraso.")
                partes.append(txt)
            elif c.get("janelas") and c["sem_musica"] > Janela.SEM_BATER_MAX * c["janelas"]:
                partes.append(tr("%s: em %d dos %d segundos com música, ela não bate com o som do clipe.\nO que fazer: "
                                 "se, ao detectar, você escolheu \"Não cortar\", a música sai do lugar a partir do "
                                 "primeiro corte do clipe: use Detectar atraso e \"Aplicar os cortes do clipe\". Se o "
                                 "clipe não tem a música nesses trechos (fala, vinheta, outra versão), está certo: pode "
                                 "publicar.") % (nome, c["sem_musica"], c["janelas"]))
        if not partes:
            return False
        self.erro(tr("A conferência do arquivo gerado achou um problema. O arquivo foi gerado, mas confira antes de "
                     "publicar:"),
                  tr("Arquivo gerado:\n%s\n\nO que foi achado:\n%s\n\nO que fazer:\n%s\n\nConferência completa:\n%s")
                  % (saida, "\n".join(graves), "\n\n".join(partes), resumo),
                  visivel="\n\n".join(partes), abrir=saida)
        return True

    def acao_gerar(self, teste, caminho=None, correcao=False):
        """
        Gera o arquivo (teste de 5 min ou final). caminho/correcao (1.6.1): gerar de novo no MESMO arquivo, logo depois
        de aplicar a correcao achada pela conferencia (sem perguntar o nome de novo; a conferencia nao propoe outra
        correcao, para nao andar em circulos).
        """
        if (self._ocupado() and not correcao) or not self.film:
            return
        try:
            core.validar(self.film, self.dubs, self.legendas)
        except Exception as e:
            self.aviso(str(e))
            return
        if not correcao and not self._idiomas_antes_de_gerar():
            return
        if caminho is None:
            caminho = self._caminho_de_saida(teste)
            if not caminho:
                return
        # 1.6.3: as musicas ainda nao comparadas (ou com outra sincronia) procuram falas do clipe que a master nao
        # tem; trechos novos sao perguntados antes de gerar (na regeracao da correcao, nao)
        ref = self._ref_pos()
        pendentes = [d for d in self.dubs if d.eh_musica() and not core.camadas_valem(d, ref)]
        if pendentes:
            self._procurar_camadas(pendentes, lambda: self._gerar(teste, caminho, correcao), perguntar=not correcao)
            return
        self._gerar(teste, caminho, correcao)

    # ------------------------------------------------ exportar so o audio (1.6.6)
    def acao_exportar_audio(self, *_):
        """
        Grava so uma faixa de audio, sem o video (core.exportar_audio). 1.6.8: a faixa e escolhida numa janela: as do
        proprio filme ou as dublagens/musicas (sincronizadas). Ja vem marcada a escolhida na tabela do arquivo final
        ou na lista de dublagens.
        """
        if self._ocupado():
            return
        if not self.film:
            self.aviso(tr("Abra o filme primeiro."))
            return
        itens = [(tr("Do filme: faixa %d (%s)") % (f.pos, f.rotulo()), ("filme", f.pos)) for f in self.film.audios]
        for i, d in enumerate(self.dubs):
            itens.append(((tr("Música: %s (sincronizada)") if d.eh_musica() else
                           tr("Dublagem: %s (sincronizada)")) % d.nome, ("dub", i)))
        if not itens:
            self.aviso(tr("Este arquivo não tem nenhuma faixa de áudio."))
            return
        escolhido = 0
        k = self._chave_escolhida_saida()
        d_atual = self._dub_atual()
        if k is not None and k[0] == "filme":
            f = next((x for x in self.film.audios if x.idx == k[1]), None)
            if f is not None:
                escolhido = f.pos
        elif k is not None and k[0] == "dub" and k[1] in self.dubs:
            escolhido = len(self.film.audios) + self.dubs.index(k[1])
        elif d_atual is not None:
            escolhido = len(self.film.audios) + self.dubs.index(d_atual)
        ultimo = self.cfg.value("formato_audio", "flac")
        if ultimo not in core.FORMATOS_AUDIO:
            ultimo = "flac"
        dlg = EscolherExportacao(self, itens, escolhido, ultimo)
        if not dlg.exec():
            return
        (tipo, i), formato = dlg.escolha()
        d = core.faixa_do_filme_como_dublagem(self.film, i) if tipo == "filme" else self.dubs[i]
        if tipo == "dub":
            try:
                core.validar(self.film, [d])
            except Exception as e:
                self.aviso(str(e))
                return
        filtros = {"flac": "FLAC (*.flac)", "wav": "WAV (*.wav)",
                   "original": tr("Formato original, cópia exata (*.mka)")}
        nome = "".join("_" if c in '\\/:*?"<>|' else c for c in d.nome).strip() or "audio"
        base = Path(self.film.caminho)
        sugestao = str(base.with_name("%s - %s%s" % (base.stem, nome, core.EXT_FORMATO[formato])))
        caminho, _ = QFileDialog.getSaveFileName(self, tr("Exportar só o áudio"), sugestao, filtros[formato])
        if not caminho:
            return
        caminho = os.path.normpath(caminho)
        pelo_nome = core.formato_do_caminho(caminho)
        if pelo_nome is None:                     # sem extensao conhecida: a do formato escolhido
            caminho += core.EXT_FORMATO[formato]
        else:
            formato = pelo_nome
        if os.path.abspath(caminho) in (os.path.abspath(self.film.caminho), os.path.abspath(d.arquivo)):
            self.aviso(tr("Escolha outro nome: o arquivo original fica como está."))
            return
        self.cfg.setValue("formato_audio", formato)
        if d.eh_musica() and not core.camadas_valem(d, self._ref_pos()):
            # como ao gerar: as falas do clipe que a master nao tem sao procuradas (e perguntadas) antes
            self._procurar_camadas([d], lambda: self._exportar_audio(d, caminho, formato))
            return
        self._exportar_audio(d, caminho, formato)

    def _exportar_audio(self, d, caminho, formato):
        film, ferr, c, ref = self.film, self.ferr, copy.deepcopy(d), self._ref_pos()

        def job(msg, prog, cancelar):
            return core.exportar_audio(film, c, caminho, formato, ferr, msg, prog, cancelar, ref_pos=ref)

        def pronto(r):
            if r.get("lpcm_em_flac"):
                como = tr("FLAC dentro do MKA, %d bits, %d Hz; as mesmas amostras do LPCM, conferidas amostra por "
                          "amostra (MD5)") % (r["bits"], r["sr"])
            elif formato == "original":
                if r["montada"]:
                    como = tr("FLAC já na linha do tempo do filme (a faixa precisou ser montada: velocidade, trechos, "
                              "pontas ou camadas)")
                elif r["copia_exata"]:
                    como = tr("cópia exata dos pacotes (conferida pelo hash); o atraso de %d ms está nas marcas de "
                              "tempo do MKA") % r["atraso_ms"]
                else:
                    como = tr("cópia exata, com o começo cortado entre quadros (como no MKV gerado)")
            elif r.get("flutuante") and formato == "wav":
                como = tr("%d bits em ponto flutuante, %d Hz; atraso de %d ms = %d amostras; conferido amostra por "
                          "amostra (MD5)") % (r["bits"], r["sr"], r["atraso_ms"], r["amostras_atraso"])
            else:
                como = tr("%d bits, %d Hz; atraso de %d ms = %d amostras; conferido amostra por amostra (MD5)") % (
                    r["bits"], r["sr"], r["atraso_ms"], r["amostras_atraso"])
            if formato != "original" and r.get("com_perdas"):
                como += "; " + tr("a fonte (%s) tem perdas: estas são as amostras decodificadas dela") % (
                    r["codec_fonte"] or "?")
            o = r.get("original")
            if o and o.get("buracos"):                # 1.6.8: onde a dublagem nao tem o trecho
                como += "; " + tr("com o áudio original em %d trecho(s), %.1f s") % (
                    len(o["buracos"]), sum(b - a for a, b in o["buracos"]))
            if r.get("aviso"):
                como += "\n\n" + r["aviso"]
            self.log(tr("Áudio exportado: %s (%s).") % (caminho, como.replace("\n\n", " ")))
            QMessageBox.information(self, NOME_APP, tr("Áudio exportado:\n%s\n\n%s\n\nO arquivo começa no instante 0 do "
                                                       "filme.") % (caminho, como))
        self._submeter(tr("Exportando só o áudio de \"%s\"") % d.nome, job, pronto)

    def _caminho_de_saida(self, teste):
        """Pergunta onde salvar (e confere o espaco livre). None = cancelado."""
        base = Path(self.film.caminho)
        if self.dubs and all(d.eh_musica() for d in self.dubs):     # videoclipe
            sufixo = tr("_musica_TESTE") if teste else tr("_musica")
        elif self.dubs:
            sufixo = tr("_dublado_TESTE") if teste else tr("_dublado")
        else:                                       # sem dublagem: so reorganiza as faixas do filme
            sufixo = tr("_remux_TESTE") if teste else tr("_remux")
        sugestao = str(base.with_name(base.stem + sufixo + ".mkv"))
        caminho, _ = QFileDialog.getSaveFileName(self, tr("Salvar como"), sugestao, "Matroska (*.mkv)")
        if not caminho:
            return None
        caminho = os.path.normpath(caminho)
        if not caminho.lower().endswith(".mkv"):
            caminho += ".mkv"
        if os.path.abspath(caminho) == os.path.abspath(self.film.caminho):
            self.aviso(tr("O arquivo de saída não pode ser o próprio filme."))
            return None
        if not teste:
            try:
                livre = shutil.disk_usage(os.path.dirname(caminho) or ".").free
                precisa = os.path.getsize(self.film.caminho) * 1.02
                if livre < precisa:
                    r = QMessageBox.question(
                        self, NOME_APP,
                        tr("Espaço livre no destino: %.1f GB. O filme tem %.1f GB.\nContinuar mesmo assim?")
                        % (livre / 1e9, precisa / 1.02e9),
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                    if r != QMessageBox.StandardButton.Yes:
                        return None
            except OSError:
                pass
        return caminho

    def _gerar(self, teste, caminho, correcao=False):
        # copias: a pessoa pode continuar mexendo na lista enquanto o arquivo e gerado
        film, ferr = self.film, self.ferr
        dubs = [core.Dublagem(**vars(d)) for d in self.dubs]
        legs = [core.LegendaExterna(**vars(x)) for x in self.legendas]
        troca = {id(a): b for a, b in zip(self.dubs + self.legendas, dubs + legs)}

        def copia(k):
            if k is None or k[0] == "filme":
                return k
            novo = troca.get(id(k[1]))
            return (k[0], novo) if novo is not None else None
        org = core.Organizacao(
            ordem=[copia(k) for k in core.completar_ordem(film, self.dubs, self.legendas, self.ordem)],
            manter=self._manter_param(), padrao_audio=copia(self.padrao_audio),
            padrao_legenda=copia(self.padrao_legenda), idiomas=dict(self.idiomas_filme), proporcao=self.proporcao)
        try:
            core.validar_manter(film, org.manter)
        except Exception as e:
            self.aviso(str(e))
            return
        posicoes, nomes, ref_saida = core.posicoes_para_conferencia(film, dubs, legs, org, self._ref_pos())
        planejados = core.idiomas_planejados(film, dubs, legs, org)     # 1.6: conferidos no arquivo gerado
        musicas_saida = [(i, k[1]) for i, k in enumerate(core.itens_saida(film, dubs, legs, org)["audio"])
                         if k[0] == "dub" and k[1].eh_musica()]
        self.log(tr("Faixas do arquivo final, nesta ordem:"))
        for linha in self._descrever_saida(film, dubs, legs, org):
            self.log(linha)
        ref_pos, originais = self._ref_pos(), list(self.dubs)
        atrasos = {id(d): d.atraso_ms for d in originais}    # (a fita medida ao gerar so volta se nada mudou)

        def job(msg, prog, cancelar):
            for i, d in enumerate(dubs, 1):              # musica: fita/pontas medidas com outra sincronia -> mede de novo
                if core.fita_desatualizada(d):
                    msg(tr("Música %d: medindo a velocidade da fita no clipe com a sincronia atual...") % i)
                    core.aplicar_fita(d, core.medir_fita(film, ref_pos, d, cancelar, msg))
                if core.pontas_desatualizadas(d):
                    msg(tr("Música %d: medindo as pontas no clipe com a sincronia atual...") % i)
                    core.aplicar_pontas(d, core.medir_pontas(film, ref_pos, d, cancelar, msg))
            saida = core.montar(film, dubs, caminho, teste, ferr, msg, prog, cancelar, org=org, legendas=legs,
                                ref_pos=ref_pos)
            msg(tr("ARQUIVO PRONTO: %s") % saida)
            idiomas = core.conferir_idiomas(saida, planejados)
            if not posicoes:
                return saida, [], False, idiomas, []
            msg(tr("Conferindo se cada dublagem tem som e está sincronizada (lê só 3 trechos curtos; o arquivo já "
                   "está pronto, mesmo que você cancele esta conferência)..."))
            conf = core.conferir_dublagens(saida, posicoes, ref_saida, nomes, ferr, teste, cancelar, msg, prog)
            consertou = False
            if any((c.get("entrelacamento_s") or 0.0) > core.LIMITE_ENTRELACAMENTO_S for c in conf):
                # rede de seguranca: faixa nova gravada longe do video -> grava de novo, lado a lado (sem recodificar)
                msg(tr("As faixas novas ficaram gravadas longe do vídeo dentro do arquivo: consertando a ordem "
                       "(cópia, sem recodificar)..."))
                try:
                    consertou = core.consertar_no_lugar(saida, ferr, msg, prog, cancelar)["consertou"]
                except core.Cancelado:
                    raise
                except Exception as e:                  # o arquivo gerado continua la; da para consertar depois
                    msg(tr("Não consegui consertar a ordem agora (%s). Use Ferramentas > Consertar a ordem das "
                           "faixas de um MKV.") % str(e).strip().splitlines()[-1][:200])
                if consertou:
                    conf = core.conferir_dublagens(saida, posicoes, ref_saida, nomes, ferr, teste, cancelar, msg, prog)
            sinc = []                                   # 1.6: a prova final de cada musica, pela forma de onda
            for pos_m, d_m in musicas_saida:            # (num teste de 5 min, o trecho gerado)
                nome_m = d_m.nome
                msg(tr("Conferindo a sincronia de %s no arquivo gerado, a cada segundo, pela forma de onda...")
                    % nome_m)
                try:
                    c = core.conferir_musica(saida, pos_m, ref_saida, ferr, cancelar, clipe=(film.caminho, ref_pos))
                except core.Cancelado:
                    raise
                except Exception as e:
                    msg(tr("   não consegui ler este trecho (%s); pulando") % str(e).strip().splitlines()[-1][:120])
                    continue
                prop = None
                if not correcao:                        # 1.6.1: trechos curtos do clipe deslocados? (em toda musica:
                    if c.get("fora"):                   # a medida de 4 s ve um trecho curto so na beira do limite)
                        msg(tr("%s ficou fora do som do clipe em alguns pontos: procurando a causa (trechos curtos do "
                               "clipe deslocados)...") % nome_m)
                    try:
                        prop = core.micro_desvios_da_musica(film, ref_pos, d_m, cancelar, msg)
                    except core.Cancelado:
                        raise
                    except Exception as e:
                        msg(tr("   não consegui procurar a causa (%s)") % str(e).strip().splitlines()[-1][:160])
                sinc.append((nome_m, c, prop, d_m))
            return saida, conf, consertou, idiomas, sinc

        def pronto(res):
            saida, conf, consertou, idiomas, sinc = res
            if consertou:
                self.log(tr("A ordem das faixas foi consertada sozinha: as faixas novas tinham ficado gravadas longe "
                            "do vídeo."))
            for orig, usada in zip(originais, dubs):     # fita e pontas medidas agora valem tambem para a lista
                if orig in self.dubs and usada.original_ganho_db is not None and \
                        usada.original_sinc == core.assinatura_original(orig, self._pos_original(orig)):
                    orig.original_ganho_db, orig.original_sinc = usada.original_ganho_db, usada.original_sinc
                if orig in self.dubs and usada.eh_musica() and orig.fita_sinc != usada.fita_sinc and \
                        usada.fita_sinc == core.assinatura_fita(orig) and orig.atraso_ms == atrasos.get(id(orig)):
                    orig.deriva, orig.fita_sinc, orig.atraso_ms = copy.deepcopy(usada.deriva), usada.fita_sinc, \
                        usada.atraso_ms
                    self.log(tr("Fita de %s: %s") % (orig.nome, self._texto_fita(orig)))
                if orig in self.dubs and usada.eh_musica() and usada.pontas_sinc == core.assinatura_sinc(orig) and \
                        orig.pontas_sinc != usada.pontas_sinc:
                    orig.fade_entrada, orig.fade_saida, orig.pontas_sinc = \
                        usada.fade_entrada, usada.fade_saida, usada.pontas_sinc
                    self.log(self._resumo_pontas(orig, {"ok": True}))
            self._ao_selecionar()
            self.log(tr("Pronto (%s): %s") % ("ffmpeg", saida))
            linhas, mudas, fora = [], [], []
            for c in conf:
                buracos = c.get("sem_audio_em") or []
                if c["com_som"] is None:
                    txt = tr("não deu para conferir (os trechos não puderam ser lidos a tempo)")
                elif not c["com_som"]:
                    txt = tr("MUDA (sem som)")
                    mudas.append(c["nome"])
                elif c["sobra_ms"] is None:
                    txt = tr("com som (sincronia não conferida: sem trecho parecido com a faixa de referência)")
                elif abs(c["sobra_ms"]) > 40:
                    txt = tr("com som, mas FORA de sincronia em %+d ms") % c["sobra_ms"]
                    fora.append(c["nome"])
                else:
                    txt = tr("com som e sincronizada (diferença %+d ms)") % c["sobra_ms"]
                if buracos:
                    txt += "; " + tr("SEM ÁUDIO por volta de %s (a dublagem acaba antes ou tem um buraco ali?)") % \
                        ", ".join(fmt_tempo(t) for t in buracos)
                if c.get("entrelacamento_s") is not None:
                    if c["entrelacamento_s"] > 2.0:
                        txt += "; " + tr("ATENÇÃO: o áudio ficou gravado até %.0f s longe do vídeo dentro do arquivo "
                                         "(alguns players ficam mudos nesses pontos)") % c["entrelacamento_s"]
                    else:
                        txt += "; " + tr("áudio bem entrelaçado com o vídeo")
                linhas.append("%s: %s" % (c["nome"], txt))
                self.log(tr("Conferência - %s") % linhas[-1])
            resumo = "\n".join(linhas) or tr("nenhuma dublagem adicionada (só a organização das faixas mudou)")
            linhas_16, graves = self._linhas_da_conferencia(idiomas, [(n, c) for n, c, _p, _d in sinc])
            img = None
            if org.proporcao:                            # 1.6.2: a proporcao pedida ficou gravada?
                try:
                    img = core.conferir_proporcao(saida, org.proporcao)
                except Exception as e:
                    self.log(tr("Não consegui conferir a proporção da imagem (%s)") % str(e).strip()[:160])
            if img is not None and img["ok"]:
                linhas_16.append(tr("proporção da imagem gravada e conferida no arquivo: %s (imagem copiada sem "
                                    "recodificar)") % img["gravada"])
            elif img is not None:
                graves.append(tr("ATENÇÃO: proporção da imagem: devia ser %s e ficou %s")
                              % (img["pedida"], img["gravada"] or "?"))
                linhas_16.append(graves[-1])
            for linha in linhas_16:
                self.log(tr("Conferência - %s") % linha)
            if linhas_16:
                resumo += "\n" + "\n".join(linhas_16)
            if mudas:
                self.erro(tr("Dublagem muda no arquivo gerado"),
                          tr("Estas dublagens saíram SEM SOM no arquivo gerado:\n%s\n\nGere o arquivo de novo. Se "
                             "continuar, relate o problema (Ajuda > Relatar um problema) com o conteúdo do "
                             "Registro.\n\n%s") % ("\n".join(mudas), resumo))
                return
            r = self._corrigir_pela_conferencia(teste, saida, sinc, list(zip(originais, dubs)), resumo)
            if r == "aplicada":                          # 1.6.1: corrigido; o arquivo esta sendo gerado de novo
                return
            if graves and self._problema_na_conferencia(saida, idiomas, sinc, graves, resumo, correcao,
                                                        r == "recusada", img):
                return                                   # 1.6: idioma ou sincronia que nao ficou como devia
            if correcao:
                self.log(tr("Correção conferida no arquivo gerado de novo: a música está no lugar."))
            if teste:
                r = QMessageBox.question(self, NOME_APP,
                                         tr("Teste gerado:\n%s\n\nConferência automática:\n%s\n\nAbrir no player "
                                            "padrão para ouvir?") % (saida, resumo),
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if r == QMessageBox.StandardButton.Yes:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(saida))
            else:
                QMessageBox.information(
                    self, NOME_APP,
                    tr("Arquivo final gerado (sem recodificar):\n%s\n\nConferência automática:\n%s\n\nPara conferir "
                       "que vídeo, áudios e legendas originais continuam IDÊNTICOS, use Ferramentas > Verificar "
                       "integridade.\n\nDica: para assistir, espere a leitura das ondas terminar (canto inferior "
                       "direito) ou use Sincronização > Parar a leitura das ondas. Num HD lento, duas leituras ao "
                       "mesmo tempo fazem o vídeo travar.") % (saida, resumo))
        self._submeter(tr("Gerando o teste de 5 minutos") if teste else tr("Gerando o arquivo final"), job, pronto)

    def acao_verificar(self, *_):
        if self._ocupado() or not self.film:
            return
        caminho, _ = QFileDialog.getOpenFileName(self, tr("Arquivo final a verificar"), self.cfg.value("pasta", ""),
                                                 "Matroska (*.mkv)")
        if not caminho:
            return
        film, ferr, manter = self.film, self.ferr, self._manter_param()

        def job(msg, prog, cancelar):
            return core.verificar_integridade(film, os.path.normpath(caminho), ferr, msg, prog, cancelar, manter)

        def pronto(res):
            ruins = [n for n, ok in res if not ok]
            for n, ok in res:
                self.log((tr("IDÊNTICO") if ok else tr("DIFERENTE")) + "  " + n)
            if ruins:
                self.aviso(tr("ATENÇÃO: estes fluxos do filme original estão DIFERENTES no arquivo final:\n\n%s\n\n"
                              "Gere o arquivo de novo e confira outra vez. Se continuar diferente, relate o problema "
                              "(Ajuda > Relatar um problema).") % "\n".join(ruins))
            else:
                self.aviso(tr("Todos os %d fluxos originais (vídeo, áudio, legendas) estão IDÊNTICOS no arquivo "
                              "final.") % len(res))
        self._submeter(tr("Verificando a integridade (lê os dois arquivos inteiros)"), job, pronto)

    def acao_consertar_ordem(self, *_):
        """
        Conserta um MKV com faixas gravadas longe do lugar (core.reintercalar): o defeito dos anexos com FFmpeg 7 ou
        mais novo nas versoes 1.4 e anteriores. Nao precisa de filme aberto; grava um arquivo novo.
        """
        if self._ocupado():
            return
        entrada, _ = QFileDialog.getOpenFileName(self, tr("MKV a consertar"), self.cfg.value("pasta", ""),
                                                 "Matroska (*.mkv)")
        if not entrada:
            return
        entrada = os.path.normpath(entrada)
        base = Path(entrada)
        sugestao = str(base.with_name(base.stem + tr("_consertado") + ".mkv"))
        saida, _ = QFileDialog.getSaveFileName(self, tr("Salvar o arquivo consertado como"), sugestao,
                                               "Matroska (*.mkv)")
        if not saida:
            return
        saida = os.path.normpath(saida)
        if not saida.lower().endswith(".mkv"):
            saida += ".mkv"
        if os.path.abspath(saida) == os.path.abspath(entrada):
            self.aviso(tr("Escolha outro nome: o arquivo original fica como está."))
            return
        ferr = self.ferr

        def job(msg, prog, cancelar):
            arq = core.sondar_arquivo(entrada)
            return arq, core.reintercalar(entrada, saida, ferr, msg, prog, cancelar)

        def pronto(r):
            arq, res = r
            if not res["consertou"]:
                self.log(tr("As faixas já estão lado a lado: nada a consertar."))
                self.aviso(tr("As faixas deste arquivo já estão lado a lado: não há nada a consertar (nenhum "
                              "arquivo novo foi criado)."))
                return
            por_idx = {f.idx: f for f in arq.faixas}
            linhas = [tr("Faixa %s: estava até %.0f s longe do vídeo dentro do arquivo")
                      % (core.nome_do_fluxo(por_idx[i]), res["antes"][i]) for i in res["fora"] if i in por_idx]
            for linha in linhas:
                self.log(linha)
            self.log(tr("Arquivo consertado: %s") % saida)
            QMessageBox.information(self, NOME_APP,
                                    tr("Arquivo consertado (cópia, sem recodificar; cada faixa conferida pelo "
                                       "hash):\n%s\n\n%s") % (saida, "\n".join(linhas)))
        self._submeter(tr("Consertando a ordem das faixas (cópia, sem recodificar)"), job, pronto)

    # ------------------------------------------------ projeto / opcoes
    def acao_salvar_projeto(self, *_):
        if not self.film:
            self.aviso(tr("Abra um filme primeiro."))
            return
        caminho, _ = QFileDialog.getSaveFileName(self, tr("Salvar projeto"), self._projeto or
                                                 str(Path(self.film.caminho).with_suffix(".eternaldub")),
                                                 tr("Projeto EternalDub (*.eternaldub)"))
        if caminho:
            core.salvar_projeto(caminho, self.film.caminho, self._ref_pos(), self.dubs, self._manter_param(),
                                self.legendas, self._organizacao(), self._idioma_original, self._org_manual)
            self._projeto = caminho
            self.log(tr("Projeto salvo: %s") % caminho)

    def acao_abrir_projeto(self, *_):
        caminho, _ = QFileDialog.getOpenFileName(self, tr("Abrir projeto"), self.cfg.value("pasta", ""),
                                                 tr("Projeto EternalDub (*.eternaldub *.dubsync)"))
        if not caminho:
            return
        try:
            p = core.abrir_projeto(caminho)
        except Exception as e:
            self.erro(tr("Não consegui abrir o projeto"), str(e))
            return
        if p["filme"] and os.path.isfile(p["filme"]):
            self._carregar_filme(p["filme"])
            if 0 <= p["ref"] < self.cmb_ref.count():
                self.cmb_ref.setCurrentIndex(p["ref"])
        elif p["filme"]:
            self.aviso(tr("O filme do projeto não foi encontrado:\n%s") % p["filme"])
        dubs = [d for d in p["dublagens"] if os.path.isfile(d.arquivo)]
        legs = [x for x in p["legendas"] if os.path.isfile(x.arquivo)]
        if len(dubs) != len(p["dublagens"]):
            self.aviso(tr("Alguns arquivos de dublagem do projeto não foram encontrados e foram ignorados."))
        if len(legs) != len(p["legendas"]):
            self.aviso(tr("Alguns arquivos de legenda do projeto não foram encontrados e foram ignorados."))
        self.dubs, self.legendas = dubs, legs
        self._projeto = caminho
        self._hist.clear()
        if self.film:
            todas = set(f.idx for f in self.film.faixas if f.tipo in core.TIPOS_ESCOLHIVEIS)
            self.idiomas_filme = {k: v for k, v in (p.get("idiomas_filme") or {}).items() if k in todas}
            self._definir_proporcao(p.get("proporcao", ""))
            self._escolher_idioma_original(p["idioma_original"])
            self.padrao_audio, self.padrao_legenda = p["padrao_audio"], p["padrao_legenda"]
            if p["ordem"] is not None:                   # projeto 1.3: a organizacao exatamente como estava
                self.ordem = p["ordem"]
                self.manter = (set(p["manter"]) & todas) if p["manter"] is not None else set(todas)
                self._org_manual = p["organizacao_manual"]
            elif p["manter"] is not None:                # projeto antigo com faixas escolhidas a mao
                self.ordem, self.manter = [], set(p["manter"]) & todas
                self._org_manual = True
            else:                                        # projeto antigo com o filme inteiro
                self.ordem, self.manter = [], set(todas)
                self._org_manual = False
            self._organizar_auto()
        self._refresh_tabela(0)

    def _escolher_idioma_original(self, codigo):
        """Poe o idioma original na caixinha (sem reorganizar nada)."""
        self._idioma_original = codigo or ""
        self.cmb_original.blockSignals(True)
        i = self.cmb_original.findData(self._idioma_original)
        if i < 0:
            self.cmb_original.addItem(self._idioma_original, self._idioma_original)
            i = self.cmb_original.count() - 1
        self.cmb_original.setCurrentIndex(i)
        self.cmb_original.blockSignals(False)

    def acao_idioma(self, codigo):
        if codigo == i18n.atual():
            return
        self.cfg.setValue("idioma", codigo)
        # mensagem nos DOIS idiomas: quem escolheu pode nao ler o atual
        QMessageBox.information(self, NOME_APP,
                                "O idioma será aplicado ao reabrir o EternalDub.\n\n"
                                "The new language will be applied when you restart EternalDub.")

    def acao_localizar(self, nome):
        caminho, _ = QFileDialog.getOpenFileName(self, tr("Localizar %s") % nome, "",
                                                 tr("Programas (*.exe);;Todos os arquivos (*)"))
        if caminho:
            self.cfg.setValue(nome, os.path.normpath(caminho))
            if nome == "ffmpeg":                      # o ffprobe costuma ficar na mesma pasta
                probe = os.path.join(os.path.dirname(caminho), "ffprobe" + os.path.splitext(caminho)[1])
                if os.path.isfile(probe):
                    self.cfg.setValue("ffprobe", probe)
            self.ferr = core.achar_ferramentas({k: self.cfg.value(k, "") for k in ("ffmpeg", "ffprobe")})
            self.log("%s: %s" % (nome, caminho))

    def acao_limpar_cache(self, *_):
        self.carregador.cancelar_tudo()
        self._envs.clear()
        self._completas.clear()
        self.onda.set_ref(None)
        self.onda.set_dub(None)
        n = core.limpar_cache()
        self.aviso(tr("%d arquivo(s) de cache removido(s).") % n)

    def acao_site(self, *_):
        QDesktopServices.openUrl(QUrl(URL_PROJETO))

    def acao_relatar(self, *_):
        r = QMessageBox.question(
            self, NOME_APP,
            tr("Para relatar um problema, abra um \"Issue\" na página do projeto e cole o conteúdo da aba Registro "
               "(e, se houver, o arquivo %s).\n\nAbrir a página agora?") % str(Path.home() / ".eternaldub" / "erro.log"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if r == QMessageBox.StandardButton.Yes:
            QDesktopServices.openUrl(QUrl(URL_PROJETO + "/issues"))

    def acao_sobre(self, *_):
        traducao = i18n.tradutores() if i18n.atual() != "pt" else []
        QMessageBox.about(
            self, tr("Sobre o EternalDub"),
            "<b>%s %s</b><br><br>" % (NOME_APP, VERSAO) +
            tr("Adiciona dublagens a releases de alta qualidade (BDRemux, WEB-DL...) <b>sem recodificar</b> o vídeo.") +
            "<br><br>" +
            tr("1) Abra o filme  2) adicione as dublagens  3) <i>Detectar atraso</i> (ou arraste a faixa laranja na "
               "onda)  4) <i>Gerar teste</i> e confira  5) <i>Gerar arquivo final</i>.") +
            "<br><br>" +
            tr("Se a dublagem tiver velocidade diferente (ex.: PAL), o programa avisa e corrige só a dublagem. "
               "Se as versões tiverem cortes diferentes, ele sincroniza a dublagem trecho por trecho, e você pode "
               "ajustar cada emenda à mão e ouvir o resultado (F8) sem gerar nada.") +
            "<br><br>" +
            tr("Videoclipes: <i>Adicionar música</i> põe a música em alta qualidade (a master: FLAC de CD ou LP) no "
               "lugar do som ruim do clipe, alinhada amostra a amostra pelo som dele. A master entra inteira e sem "
               "alteração; ela só é cortada onde o clipe foi editado de verdade, e o arquivo gerado é conferido "
               "segundo a segundo antes de ficar pronto.") +
            "<br><br><b>" + tr("Créditos") + "</b><br>" +
            tr("Criação, testes e direção do projeto: %s") % AUTOR + "<br>" +
            tr("Código escrito com auxílio de IA (Claude, da Anthropic).") + "<br>" +
            tr("Usa: FFmpeg, Qt for Python (PySide6) e NumPy.") + "<br>" +
            (tr("Tradução (%s): %s") % (dict(i18n.IDIOMAS).get(i18n.atual(), ""), ", ".join(traducao)) + "<br>"
             if traducao else "") +
            tr("Colaboradores: veja CREDITS.md e a página do projeto.") + "<br><br>" +
            tr("Software livre e de código aberto (licença %s).") % LICENCA + "<br>" +
            '<a href="%s">%s</a>' % (URL_PROJETO, URL_PROJETO))

    # ------------------------------------------------ arrastar e soltar
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        caminhos = [os.path.normpath(u.toLocalFile()) for u in ev.mimeData().urls() if u.isLocalFile()]
        if not caminhos or self._ocupado():
            return
        legendas = [c for c in caminhos if os.path.splitext(c)[1].lower() in core.EXT_LEGENDA + (".sub",)]
        outros = [c for c in caminhos if c not in legendas]
        discos = [c for c in outros if mpls.eh_blu_ray(c)]
        if discos:                                  # 1.6.7: um Blu-ray (pasta, ISO ou playlist) vira o filme
            self._abrir_blu_ray(discos[0])
            return
        if self.film is None and outros:            # o filme/clipe e o primeiro arquivo com imagem de verdade
            def com_imagem(c):
                try:
                    return musica.tem_video(core.sondar_arquivo(c))
                except Exception:
                    return False
            escolhido = next((c for c in outros if com_imagem(c)), outros[0])
            outros.remove(escolhido)
            self._carregar_filme(escolhido)
        if outros:
            self._adicionar_arquivos(outros)
        if legendas:
            self._adicionar_legendas(legendas)

    def closeEvent(self, ev):
        if self._ocupado():
            r = QMessageBox.question(self, NOME_APP, tr("Há uma tarefa em andamento. Cancelar e sair?"),
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
            self._fila.clear()
            if self._atual:
                self._atual[0].cancelar.set()
                self._atual[0].wait(5000)
        self.player.parar(silencioso=True)
        self.carregador.encerrar()        # a leitura das ondas para sem perguntar (recomeca depois)
        self._fechar_blu_ray()            # 1.6.7: uma ISO montada nao fica montada
        ev.accept()


# ============================================================ inicio
def tema_escuro(app):
    app.setStyle("Fusion")
    p = QPalette()
    R = QPalette.ColorRole
    p.setColor(R.Window, QColor(37, 37, 38))
    p.setColor(R.WindowText, QColor(225, 225, 225))
    p.setColor(R.Base, QColor(28, 28, 28))
    p.setColor(R.AlternateBase, QColor(36, 36, 38))
    p.setColor(R.ToolTipBase, QColor(50, 50, 50))
    p.setColor(R.ToolTipText, QColor(230, 230, 230))
    p.setColor(R.Text, QColor(225, 225, 225))
    p.setColor(R.Button, QColor(52, 52, 54))
    p.setColor(R.ButtonText, QColor(230, 230, 230))
    p.setColor(R.Highlight, QColor(0, 102, 180))
    p.setColor(R.HighlightedText, QColor(255, 255, 255))
    p.setColor(R.PlaceholderText, QColor(130, 130, 130))
    p.setColor(R.Link, QColor(110, 170, 255))
    # 1.6.8: sem cores proprias para o grupo Disabled, um item de menu ou botao desligado ficava igual a um ligado
    # (e parecia "decorativo": clicava e nada acontecia)
    D = QPalette.ColorGroup.Disabled
    for papel, cor in ((R.WindowText, QColor(118, 118, 118)), (R.Text, QColor(118, 118, 118)),
                       (R.ButtonText, QColor(118, 118, 118)), (R.Button, QColor(44, 44, 46)),
                       (R.Base, QColor(32, 32, 32)), (R.Light, QColor(37, 37, 38)),
                       (R.HighlightedText, QColor(160, 160, 160)), (R.Highlight, QColor(60, 60, 64))):
        p.setColor(D, papel, cor)
    app.setPalette(p)


def escolher_idioma():
    """Idioma salvo nas opcoes; senao, o do sistema (se houver traducao dele) ou o ingles."""
    salvo = QSettings("EternalDub", "EternalDub").value("idioma", "")
    if salvo and (salvo == "pt" or salvo in i18n.disponiveis()):
        return salvo
    try:
        return i18n.para_codigo(QLocale.system().name())
    except Exception:
        return i18n.do_sistema() if i18n else "pt"


def traduzir_qt(app, codigo):
    """Botoes padrao do Qt (Sim/Nao, OK/Cancelar, Mostrar detalhes) no idioma escolhido, se o Qt tiver traducao."""
    if codigo == "en":
        return
    try:
        pasta = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        t = QTranslator(app)
        nomes = ["qtbase_pt_BR", "qtbase_pt"] if codigo == "pt" else ["qtbase_" + codigo]
        if any(t.load(n, pasta) for n in nomes):
            app.installTranslator(t)
            app._tradutor_qt = t
    except Exception:
        pass


def pasta_de_recursos():
    """Onde ficam icone.png e idiomas/: ao lado dos .py, ou dentro do programa empacotado (.exe)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def problema_arquivos():
    """Texto explicando a mistura de versoes, ou None se os arquivos combinam."""
    if not ERRO_ARQUIVOS:
        return None
    pasta = os.path.dirname(os.path.abspath(__file__))
    return (tr("Os arquivos do EternalDub nesta pasta não combinam:\n%s\n\nPasta: %s\n\nComo resolver: extraia o "
               "EternalDub numa pasta NOVA e vazia, ou apague os arquivos antigos desta pasta (inclusive cópias com "
               "(1), (2) no nome, e os antigos dubsync_*.py).\nTodos estes precisam ser da versão %s: %s.")
            % (ERRO_ARQUIVOS, pasta, VERSAO_ARQUIVOS, ", ".join(ARQUIVOS)))


def autoteste(destino=None):
    """
    Confere se o programa abre e se as pecas principais funcionam, sem usar a tela nem arquivos de midia. Serve para
    testar o programa empacotado (.exe): `EternalDub.exe --autoteste resultado.txt`. Devolve 0 se tudo estiver bem.
    """
    linhas, ok = [], [True]

    def passo(nome, fn):
        try:
            linhas.append("OK      %s %s" % (nome, fn() or ""))
        except Exception:
            ok[0] = False
            linhas.append("FALHOU  %s\n%s" % (nome, traceback.format_exc()))

    def idiomas():
        assert "en" in i18n.disponiveis(), "a pasta idiomas/ nao foi encontrada"
        i18n.definir("en")
        assert i18n.tr("Abrir filme...") == "Open movie..."
        i18n.definir("pt")
        return ",".join(i18n.disponiveis())

    def modelo():
        m = emendas.MapaEditavel.de_trechos([[1.0, 50.0, 0.0], [52.0, 90.0, 49.0]], 1.0)
        assert m.para_trechos() == [[1.0, 50.0, 0.0], [52.0, 90.0, 49.0]]
        assert m.inserir_emenda(70.0, -0.5) == 1 and len(m.para_trechos()) == 3

    def volume_musica():
        # fade-in linear de 1 s a 2 s e fade-out em cosseno de 8 s a 10 s, a 100 amostras/s
        g = musica.CurvaGanho([1.0, 2.0, "lin"], [8.0, 10.0, "cos"], 100)
        assert g(300, 100) is None                                   # de 3 s a 4 s: volume normal, nada a fazer
        v = g(0, 1001)
        for i, esperado in ((50, 0.0), (150, 0.5), (200, 1.0), (900, 0.5), (1000, 0.0)):
            assert abs(float(v[i]) - esperado) < 1e-6, (i, float(v[i]), esperado)
        filtro, ef = core.filtro_velocidade(48000, 1.001, "fita", 240.0)     # velocidade "como fita"
        assert "asetrate=" in filtro and abs(ef - 1.001) < 5e-7, (filtro, ef)
        return musica.VERSAO_MUSICA

    def fita():
        # 1.5: a curva da fita (lisa, passa pelos pontos), o suavizador robusto e a reamostragem continua
        c = musica.CurvaFita({"t0": 0.0, "passo": 1.0, "d": [0.0, 0.002, 0.003, 0.001]})
        assert abs(float(c(np.array([2.0]))[0]) - 0.003) < 1e-12
        t = np.arange(0.0, 30.0, 1.0)
        verdade = 0.01 * np.sin(2 * np.pi * t / 20.0)
        y = verdade.copy()
        y[7] += 0.05                                                 # uma medida errada nao puxa a curva
        g, z, _, _ = musica.suavizar_curva(t, y, np.ones(len(t)), passo=1.0, suave=3.0)
        assert float(np.max(np.abs(np.interp(t, g, z) - verdade))) < 0.002
        sr, n = 48000, 24000
        x = np.sin(2 * np.pi * 1000.0 * np.arange(n + 8192) / sr).astype(np.float32)
        lido = [0]

        def ler(k):
            a = lido[0]
            lido[0] += k
            return x[a:a + k].reshape(-1, 1)

        p = 100.0 + np.arange(n) * 1.001                             # 0,1% mais rapido, como uma fita
        saida = musica.ReamostradorFita(ler, 1).gerar(p)[:, 0].astype(np.float64)
        esperado = np.sin(2 * np.pi * 1000.0 * p / sr)
        erro = 20 * np.log10(np.sqrt(np.mean((saida - esperado) ** 2)) / np.sqrt(np.mean(esperado ** 2)))
        assert erro < -80, erro
        return "reamostragem %.0f dB" % erro

    def fluxos():
        # 1.6: cada operacao pertence a um fluxo; a do outro fluxo levanta em vez de rodar; idioma normalizado
        fluxo.exigir(fluxo.DUBLAGEM, "mapa_trechos")
        fluxo.exigir(fluxo.MUSICA, "alinhar_referencia")
        for errado in ((fluxo.MUSICA, "mapa_trechos"), (fluxo.DUBLAGEM, "seguir_fita"), (None, "atraso_manual")):
            try:
                fluxo.exigir(*errado)
            except fluxo.FluxoInvalido:
                continue
            raise AssertionError("o fluxo %s aceitou %s" % errado)
        d = core.Dublagem(arquivo="x.flac", faixa=0, nome="x", idioma="und", atraso_ms=120, tipo=fluxo.DUBLAGEM)
        assert fluxo.estado(d) == fluxo.SINCRONIZADA
        assert fluxo.trocar(d, fluxo.MUSICA) and d.atraso_ms == 0 and fluxo.estado(d) == fluxo.IMPORTADA
        assert [core.normalizar_idioma(c) for c in ("pt-BR", "EN", "deu", "", "xx")] == \
            ["por", "eng", "ger", "und", "und"]
        return fluxo.VERSAO_FLUXO

    def master():
        # 1.6: a musica tirada da master pelo indice: copia exata de inteiros, 8 ms de cruzamento no corte
        sr = 1000
        x = (np.arange(1, 5001, dtype=np.int16) * 3).reshape(-1, 1)
        t = core.master.TocadorMusica(x, sr, [[2.0, 1e9, 0.0]])
        y = t.gerar(0, t.total)
        assert t.exato and y.dtype == np.int16 and t.total == 7000
        assert not y[:2000].any() and np.array_equal(y[2000:], x)        # nem a primeira amostra muda
        t = core.master.TocadorMusica(x, sr, [[0.0, 2.0, 0.0], [2.0, 1e9, 3.0]])   # o clipe pula 1 s da musica
        y = t.gerar(0, t.total)
        F = t.F
        assert np.array_equal(y[:2000], x[:2000]) and np.array_equal(y[2000 + F:], x[3000 + F:])
        assert t.contagem() == (4000 - F, F)
        return core.master.VERSAO_MASTER

    def alinhamento():
        # 1.6: um clipe (com chiado) que comeca 5 s dentro da musica, depois de 1,25 s de silencio: atraso -3,75 s
        al, sr = core.alinhamento, core.alinhamento.SR
        rng = np.random.default_rng(7)
        n = 40 * sr
        t = np.arange(n) / sr
        env = np.repeat(rng.uniform(0.05, 1.0, 400), n // 400)           # "notas" de 100 ms, sem repeticao
        nota = np.repeat(rng.choice([220.0, 277.2, 329.6, 440.0, 554.4, 659.3], 400), n // 400)
        mus = (env * (np.sin(2 * np.pi * np.cumsum(nota) / sr) + 0.5 * np.sin(2 * np.pi * 2.01 * np.cumsum(nota) / sr))
               + 0.02 * rng.standard_normal(n)).astype(np.float32)
        clipe = np.concatenate([np.zeros(int(1.25 * sr), np.float32), mus[5 * sr:]])
        clipe = clipe + 0.05 * rng.standard_normal(len(clipe)).astype(np.float32)
        r = al.alinhar(clipe, mus, sr)
        assert r["status"] == "OK" and not r["cortes"], (r["status"], r["cortes"])
        assert abs(r["atraso"] + 3.75) < 0.002, r["atraso"]
        c = al.conferir_sincronia(clipe, al._colocar_trilha(mus, len(clipe), sr, r["atraso"], 1.0)[0], sr)
        assert c["ok"] and not c["fora"] and abs(c["mediana_ms"]) < 1.0, c
        return "atraso %+.1f ms, sincronia %+.2f ms" % (1000 * r["atraso"], c["mediana_ms"])

    def micro():
        # 1.6.1: 3 s do clipe com a musica 30 ms adiantada (o clipe pula 30 ms e depois repete): achado e medido
        al, sr = core.alinhamento, core.alinhamento.SR
        rng = np.random.default_rng(11)
        n = 40 * sr
        env = np.repeat(rng.uniform(0.05, 1.0, 400), n // 400)
        nota = np.repeat(rng.choice([220.0, 277.2, 329.6, 440.0, 554.4, 659.3], 400), n // 400)
        mus = (env * np.sin(2 * np.pi * np.cumsum(nota) / sr) + 0.02 * rng.standard_normal(n)).astype(np.float32)
        a, b, k = 15 * sr, 18 * sr, int(0.030 * sr)
        clipe = np.concatenate([mus[:a], mus[a + k:b + k], mus[b:]])
        clipe = clipe + 0.03 * rng.standard_normal(len(clipe)).astype(np.float32)
        achados, _ = al.micro_desvios(clipe, mus, sr, 1.0, [0.0], [0.0], [len(clipe) / sr])
        assert len(achados) == 1, achados
        x = achados[0]
        assert abs(x["d"] + 0.030) < 0.001 and abs(x["ini"] - 15.0) < 0.05 and abs(x["fim"] - 18.0) < 0.05, x
        assert len(al.pedacos_com_micro([[0.0, 40.0, 0.0]], 1.0, achados)) == 3
        return "trecho de %.2f a %.2f s, %+.1f ms" % (x["ini"], x["fim"], 1000 * x["d"])

    def proporcao():
        # 1.6.2: a proporcao da imagem escrita de varios jeitos, e em inteiros para o FFmpeg
        assert [core.normalizar_proporcao(x) for x in ("4/3", "1,33", "16:9", "1.85")] == ["4:3", "4:3", "16:9",
                                                                                        "1.85:1"]
        assert core.proporcao_ffmpeg("1.85:1") == "37:20" and core.normalizar_proporcao("x") == ""
        return "4:3, 16:9, 1.85:1"

    def camadas():
        # 1.6.3: uma "fala" (tons com silabas) por cima de uma musica abaixada 12 dB: achada so ela, e separada
        cm = core.camadas
        sr = 8000
        rs = np.random.RandomState(3)
        t = np.arange(30 * sr) / sr
        mus = 0.3 * np.sin(2 * np.pi * np.cumsum(220.0 + 55.0 * np.floor(t / 0.5) % 330.0) / sr)
        mus += 0.05 * rs.randn(len(t))
        clipe = 0.6 * mus * np.where((t > 10) & (t < 20), 10 ** (-12 / 20.0), 1.0)
        fala = np.where((t > 12) & (t < 17) & (np.sin(2 * np.pi * 4 * t) > 0), 1.0, 0.0) * \
            0.3 * np.sin(2 * np.pi * np.cumsum(150.0 + 60.0 * np.sin(2 * np.pi * 0.7 * t)) / sr * 3)
        r = cm.procurar(clipe + fala, mus, sr)
        assert len(r["trechos"]) == 1, r["trechos"]
        x = r["trechos"][0]
        assert 11.0 < x["ini"] < 12.2 and 16.8 < x["fim"] < 18.0 and x["abaixa_db"] < -8, x
        assert cm.procurar(clipe, mus, sr)["trechos"] == []
        S, _ = cm.separar((clipe + fala)[:, None], mus[:, None], sr, 0.0, x["curva"], [(x["ini"], x["fim"])])
        c = float(np.corrcoef(S[12 * sr:17 * sr, 0], fala[12 * sr:17 * sr])[0, 1])
        assert c > 0.8, c
        return "fala de %.1f a %.1f s, separada (r=%.2f)" % (x["ini"], x["fim"], c)

    def blu_ray():
        """
        1.6.7: o motor do EternalRemux foi empacotado: le uma playlist escrita aqui (H.264 + LPCM, 2 capitulos) e
        abre um disco de mentira com ela (o pedaco .m2ts nao existe: a playlist fica marcada "falta").
        """
        import struct
        import tempfile
        import EternalRemux_bd as bd
        import EternalRemux_udf as udf              # o leitor de ISO tambem precisa estar no pacote
        assert hasattr(udf, "ISO")
        video = struct.pack(">BBH", 9, 1, 0x1011) + b"\0" * 6 + struct.pack(">BBB", 5, 0x1B, (6 << 4) | 1) + b"\0" * 3
        audio = struct.pack(">BBH", 9, 1, 0x1100) + b"\0" * 6 + struct.pack(">BBB", 5, 0x80, (3 << 4) | 1) + b"por"
        stn = b"\0\0" + bytes([1, 1, 0, 0, 0, 0, 0, 0]) + b"\0" * 4 + video + audio
        stn = struct.pack(">H", len(stn)) + stn
        entrada = 600 * 45000
        item = b"00001M2TS" + struct.pack(">HBII", 1, 0, entrada, entrada + 450000) + b"\0" * 12 + stn
        item = struct.pack(">H", len(item)) + item
        corpo = struct.pack(">HHH", 0, 1, 0) + item
        lista = struct.pack(">I", len(corpo)) + corpo
        app = struct.pack(">IBBH", 14, 0, 1, 0) + b"\0" * 10
        corpo_m = struct.pack(">H", 2) + b"".join(struct.pack(">BBHIHI", 0, 1, 0, t, 0xFFFF, 0)
                                                  for t in (entrada, entrada + 225000))
        marcas = struct.pack(">I", len(corpo_m)) + corpo_m
        pos = 40 + len(app)
        dados = b"MPLS0200" + struct.pack(">III", pos, pos + len(lista), 0) + b"\0" * 20 + app + lista + marcas
        pl = bd.ler_mpls(dados, "00000.mpls")
        assert pl.duracao == 450000 and pl.capitulos() == [0, 225000], (pl.duracao, pl.capitulos())
        assert "LPCM" in pl.resumo_faixas() and "H.264" in pl.resumo_faixas(), pl.resumo_faixas()
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "DISCO" / "BDMV"
            (pasta / "PLAYLIST").mkdir(parents=True)
            (pasta / "STREAM").mkdir()
            (pasta / "PLAYLIST" / "00000.mpls").write_bytes(dados)
            assert mpls.eh_blu_ray(str(Path(tmp) / "DISCO")) and mpls.eh_blu_ray(str(pasta / "PLAYLIST" / "00000.mpls"))
            disco, pedida = mpls.abrir(str(pasta / "PLAYLIST" / "00000.mpls"))
            try:
                lista_pl = mpls.playlists(disco)
            finally:
                mpls.fechar(disco)
        assert pedida == "00000" and len(lista_pl) == 1 and lista_pl[0]["falta"], lista_pl
        return "%d pedaco, %.1f s, %d capitulos; disco aberto (%s)" % (
            len(pl.itens), pl.duracao / 45000.0, len(pl.capitulos()), lista_pl[0]["nota"])

    def original():
        """
        1.6.8: a dublagem montada com o audio original no buraco: fora do buraco (e das rampas de 8 ms) as amostras
        sao as da dublagem, iguais; no buraco, as do original vezes o ganho; o original segue junto com a saida.
        """
        sr, C = 1000, 1
        dub = (np.arange(1, 4001, dtype=np.float32) / 8000.0).reshape(-1, 1)
        orig = (-np.arange(1, 9001, dtype=np.float32) / 9000.0).reshape(-1, 1)

        class Fonte:
            terminou, pos = False, 0

            def ler(self, n):
                a = self.pos
                self.pos = min(len(orig), a + n)
                self.terminou = self.pos >= len(orig)
                return orig[a:self.pos]
        dados = dub.astype("<f4").tobytes()
        lido = [0]

        def ler(n):
            a = lido[0]
            lido[0] += n
            return dados[a:a + n]
        saida = []
        pre = core.Preenchedor(Fonte(), 2.0)
        m = core.MontadorPedacos([[1000, 3000, 0], [5000, 6000, 2000]], C, sr, ler, saida.append, preencher=pre,
                                 bloco=300)
        m.executar()
        m.completar(7000)
        y = np.concatenate(saida)[:, 0]
        F = m.F
        assert len(y) == 7000, len(y)
        assert np.array_equal(y[:1000], 2.0 * orig[:1000, 0])                      # antes do primeiro pedaco
        assert np.array_equal(y[1000 + F:3000 - F], dub[F:2000 - F, 0])           # a dublagem, igual
        assert np.array_equal(y[3000:5000], 2.0 * orig[3000:5000, 0])             # o buraco: o original
        assert np.array_equal(y[6000:], 2.0 * orig[6000:7000, 0])                 # depois do fim
        return "buracos 1 s + 2 s + 1 s, rampas de %d amostras" % F

    def show():
        """
        1.7: o show. O video tem 10 s de outra coisa (a abertura da TV) e depois 25 s do show; o alinhamento poderia
        achar um pedaco falso na abertura: so fica o que a forma de onda prova (e a ponta, no lugar certo). Os textos
        de clipe viram de video.
        """
        al, sr = core.alinhamento, core.alinhamento.SR
        rng = np.random.default_rng(17)

        def som(seg, semente):
            r = np.random.default_rng(semente)
            n = int(seg * sr)
            env = np.repeat(r.uniform(0.05, 1.0, int(seg * 10)), n // int(seg * 10))
            nota = np.repeat(r.choice([220.0, 277.2, 329.6, 440.0, 554.4, 659.3], int(seg * 10)), n // int(seg * 10))
            return (env * np.sin(2 * np.pi * np.cumsum(nota) / sr)).astype(np.float32)
        show_ = som(30.0, 1)
        video_ = np.concatenate([som(10.0, 2), show_[:25 * sr]])
        video_ = video_ + 0.03 * rng.standard_normal(len(video_)).astype(np.float32)
        novos, rel = al.provar_pedacos_ao_vivo(video_, show_, [[0.0, 4.0, 26.0], [2.0, 35.0, -8.0]])
        assert len(novos) == 1 and len(rel["tirados"]) == 1, (novos, rel)
        ini, _fim, di = novos[0]
        assert 9.8 <= ini <= 10.2 and abs(di - (ini - 10.0)) < 1e-3, novos
        era = i18n.em_show()
        try:
            i18n.definir_show(True)
            assert "clipe" not in tr("Falas do clipe...") or i18n.atual() != "pt"
        finally:
            i18n.definir_show(era)
        return "pedaco falso tirado, show desde %.2f s do video" % ini

    def video():
        # 1.6.8: a divisao A | Y | B de uma sequencia de semelhancas (o ponto exato de uma emenda pela imagem)
        sA = np.array([0.95] * 30 + [0.1] * 5 + [0.0] * 40)
        sB = np.array([0.0] * 35 + [0.97] * 40)
        assert core.video_mod.dividir(sA, sB) == (30, 35)
        q = np.zeros((3, 48, 64), np.uint8)
        q[:, :, 8:56] = np.arange(48 * 48, dtype=np.int64).reshape(48, 48) % 200 + 30   # tarjas pretas dos lados
        M = core.video_mod.miniaturas(q)
        assert M.shape == (3, 192) and abs(float((M[0] * M[1]).sum()) - 1.0) < 1e-3
        return core.video_mod.VERSAO_VIDEO

    def legendas():
        # 1.6.9: PGS (a legenda em imagem do Blu-ray): ler, montar a imagem e recortar; SRT; a regra dos trechos
        import struct
        L = legendas_mod

        def seg(tipo, pts, d):
            p = int(round(pts * 90000))
            return b"PG" + struct.pack(">IIBH", p, p, tipo, len(d)) + d

        def pcs(n, estado, objs):
            d = struct.pack(">HHBHBBBB", 1920, 1080, 0x10, n, estado, 0, 0, len(objs))
            return d + b"".join(struct.pack(">HBBHH", 0, 0, 0, x, y) for x, y in objs)
        rle = (bytes([0, 0x80 | 8, 1]) + b"\0\0") * 2                  # 8 x 2, tudo na cor 1
        ods = struct.pack(">HBB", 0, 0, 0xC0) + struct.pack(">I", len(rle) + 4)[1:] + struct.pack(">HH", 8, 2) + rle
        wds = struct.pack(">BBHHHH", 1, 0, 100, 900, 8, 2)
        pal = bytes([0, 0, 1, 235, 128, 128, 255])
        dados = (seg(0x16, 10.0, pcs(0, 0x80, [(100, 900)])) + seg(0x17, 10.0, wds) + seg(0x14, 10.0, pal) +
                 seg(0x15, 10.0, ods) + seg(0x80, 10.0, b"") +
                 seg(0x16, 12.5, pcs(1, 0x00, [])) + seg(0x17, 12.5, wds) + seg(0x80, 12.5, b""))
        conj = L.conjuntos_pgs(L.ler_sup(dados))
        falas = L.falas_pgs(conj)
        assert len(falas) == 1 and abs(falas[0].ini - 10.0) < 1e-9 and abs(falas[0].fim - 12.5) < 1e-9, falas
        img = falas[0].imagem
        assert img.shape == (2, 8, 4) and int(img[0, 0, 3]) == 255 and int(img[0, 0, 0]) > 230, img[0, 0]
        f2 = L.falas_pgs(L.conjuntos_pgs(L.ler_sup(L.recortar_pgs(conj, falas))))
        assert len(f2) == 1 and np.array_equal(f2[0].imagem, img) and abs(f2[0].ini - 10.0) < 1e-9
        srt = L.escrever_srt([(1.0, 2.5, "Olá\nmundo")])
        assert [(f.ini, f.fim, f.texto) for f in L.ler_srt(srt)] == [(1.0, 2.5, "Olá\nmundo")]
        # 1.6.10: a leitura pelo indice do MKV (numeros do EBML; tempos como o FFmpeg: ms -> 90 kHz) e a imagem so
        # quando pedida
        assert L._vint(b"\x81", 0) == (1, 1) and L._vint(b"\x40\x02", 0) == (2, 2) and L._vint(b"\xff", 0)[0] is None
        assert L.sup_dos_blocos(1000000, [(5758, None, bytes([0x80, 0, 0]))], 0.0) == \
            b"PG" + struct.pack(">II", 518220, 518220) + bytes([0x80, 0, 0])
        assert L.falas_pgs(conj)[0]._imagem is None
        its = L.itens_do_editor(falas, [(9.0, 11.5)])             # 1,5 s dos 2,5 s da fala sem dublagem: entra
        assert len(its) == 1 and its[0]["incluir"] and not L.itens_do_editor(falas, [(30.0, 40.0)])
        return L.VERSAO_LEGENDAS

    def janela():
        j = Janela()
        j.show()
        QApplication.processEvents()
        j.close()
        QApplication.processEvents()

    def ferramentas():
        f = core.achar_ferramentas()
        return core.versoes(f) if core.ffmpeg_ok(f) else "(FFmpeg nao encontrado: normal neste teste)"

    passo("versao", lambda: VERSAO)
    passo("idiomas", idiomas)
    passo("emendas", modelo)
    passo("musica", volume_musica)
    passo("fita", fita)
    passo("fluxos", fluxos)
    passo("master", master)
    passo("alinhamento", alinhamento)
    passo("blu-ray", blu_ray)
    passo("micro", micro)
    passo("proporcao", proporcao)
    passo("camadas", camadas)
    passo("original", original)
    passo("show", show)
    passo("video", video)
    passo("legendas", legendas)
    passo("audio-qt", lambda: "QtMultimedia " + ("ok" if TEM_AUDIO else "AUSENTE"))
    passo("janela", janela)
    passo("ffmpeg", ferramentas)
    texto = "\n".join(linhas) + "\n" + ("AUTOTESTE OK" if ok[0] else "AUTOTESTE FALHOU") + "\n"
    if destino:
        try:
            Path(destino).write_text(texto, encoding="utf-8")
        except OSError:
            pass
    try:
        if sys.stdout:
            print(texto)
    except Exception:
        pass
    return 0 if ok[0] else 1


def principal():
    app = QApplication(sys.argv)
    app.setApplicationName(NOME_APP)
    app.setApplicationVersion(VERSAO)
    icone = pasta_de_recursos() / "icone.png"
    if icone.is_file():
        app.setWindowIcon(QIcon(str(icone)))
    codigo = escolher_idioma() if i18n else "pt"
    if i18n:
        i18n.definir(codigo)
    traduzir_qt(app, codigo)
    tema_escuro(app)
    texto = problema_arquivos()
    if texto:
        try:
            if sys.stderr:
                print(texto, file=sys.stderr)
        except Exception:
            pass
        QMessageBox.critical(None, NOME_APP + " - " + tr("arquivos de versões diferentes"), texto)
        sys.exit(2)
    if "--autoteste" in sys.argv:
        resto = sys.argv[sys.argv.index("--autoteste") + 1:]
        sys.exit(autoteste(resto[0] if resto and not resto[0].startswith("-") else None))

    def gancho(tipo, valor, tb):
        texto = "".join(traceback.format_exception(tipo, valor, tb))
        try:
            pasta = Path.home() / ".eternaldub"
            pasta.mkdir(exist_ok=True)
            (pasta / "erro.log").write_text(texto, encoding="utf-8")
        except OSError:
            pass
        try:
            if sys.stderr:
                print(texto, file=sys.stderr)
        except Exception:
            pass
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setText(tr("Ocorreu um erro inesperado."))
        box.setInformativeText(tr("Copie o texto dos detalhes e relate o problema na página do projeto:\n%s")
                               % (URL_PROJETO + "/issues"))
        box.setDetailedText(texto)
        box.exec()
    sys.excepthook = gancho
    j = Janela()
    j.show()
    if i18n and not i18n.PASTA_OK:
        QMessageBox.warning(j, NOME_APP, "A pasta 'idiomas' não foi encontrada ao lado do programa: a interface "
                                         "fica só em português.\nThe 'idiomas' folder was not found next to the "
                                         "program: the interface is available in Portuguese only.")
    for a in sys.argv[1:]:                       # arquivos passados na linha de comando
        if os.path.isfile(a) and j.film is None:
            j._carregar_filme(os.path.normpath(a))
    sys.exit(app.exec())


if __name__ == "__main__":
    principal()
