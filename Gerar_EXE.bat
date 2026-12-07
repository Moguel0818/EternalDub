@echo off
setlocal
chcp 65001 >nul
title Gerar o EternalDub.exe
cd /d "%~dp0"

rem  Uso:  Gerar_EXE.bat            -> pasta dist\EternalDub com o EternalDub.exe (recomendado)
rem         Gerar_EXE.bat arquivo    -> um unico dist\EternalDub.exe
rem  Usage: Gerar_EXE.bat            -> folder dist\EternalDub with EternalDub.exe (recommended)
rem         Gerar_EXE.bat arquivo    -> a single dist\EternalDub.exe

if /i "%~1"=="arquivo" set "ETERNALDUB_UM_ARQUIVO=1"

for %%F in (EternalDub_gui.py EternalDub_core.py EternalDub_emendas.py EternalDub_audio.py EternalDub_musica.py EternalDub_alinhamento.py EternalDub_master.py EternalDub_fluxo.py EternalDub_camadas.py EternalDub_mpls.py EternalDub_video.py EternalDub_legendas.py EternalDub_i18n.py detectar_atraso.py EternalRemux_bd.py EternalRemux_udf.py EternalRemux_core.py EternalDub.spec icone.png EternalDub.ico idiomas\en.json) do if not exist "%%F" (
  echo.
  echo  Falta o arquivo / Missing file: %%F
  echo  Coloque todos os arquivos do EternalDub na mesma pasta.
  echo  Put all EternalDub files in the same folder.
  echo.
  pause
  exit /b 1
)

set "PY="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY (
  py -3 -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  echo.
  echo  Python 3 nao encontrado. Instale em python.org marcando "Add python.exe to PATH".
  echo  Python 3 not found. Install it from python.org with "Add python.exe to PATH" checked.
  echo.
  pause
  exit /b 1
)

rem  1.6.8 (corrigido em 05/12/2026): NUNCA "pip install --upgrade" aqui. O --upgrade trocava o PySide6 que
rem  funcionava por um mais novo; com uma ferramenta aberta pelo Python, a troca ficava pela metade (sem o
rem  shiboken6) e todas as ferramentas que abrem pelo Python paravam. Agora so instala o que FALTA, e o
rem  PySide6 na versao 6.12.0 (a que funciona nos .exe do EternalTools).
%PY% -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
  echo.
  echo  Instalando o PyInstaller (so na primeira vez)...
  echo  Installing PyInstaller (first time only)...
  %PY% -m pip install pyinstaller
  if errorlevel 1 goto :erro
)
%PY% -c "import numpy" >nul 2>&1
if errorlevel 1 (
  echo.
  echo  Instalando o numpy (so na primeira vez)...
  %PY% -m pip install numpy
  if errorlevel 1 goto :erro
)
%PY% -c "from PySide6 import QtCore, QtWidgets, QtMultimedia" >nul 2>&1
if not errorlevel 1 goto :construir
%PY% -m pip show PySide6 >nul 2>&1
if not errorlevel 1 goto :pyside_quebrado
%PY% -m pip show shiboken6 >nul 2>&1
if not errorlevel 1 goto :pyside_quebrado
echo.
echo  Instalando o PySide6 6.12.0 (so na primeira vez)...
echo  Installing PySide6 6.12.0 (first time only)...
%PY% -m pip install "PySide6==6.12.0"
if errorlevel 1 goto :erro
%PY% -c "from PySide6 import QtCore, QtWidgets, QtMultimedia" >nul 2>&1
if errorlevel 1 goto :pyside_quebrado

:construir

echo.
echo  Gerando o programa (pode levar alguns minutos)...
echo  Building the program (this can take a few minutes)...
%PY% -m PyInstaller EternalDub.spec --noconfirm --clean
if errorlevel 1 goto :erro

echo.
echo  Pronto! / Done!
if defined ETERNALDUB_UM_ARQUIVO (
  echo  dist\EternalDub.exe
  explorer dist
) else (
  echo  dist\EternalDub\EternalDub.exe
  explorer dist\EternalDub
)
echo.
echo  O FFmpeg nao vai junto: coloque ffmpeg.exe e ffprobe.exe ao lado do EternalDub.exe,
echo  ou rode no Prompt de Comando:  winget install Gyan.FFmpeg
echo  FFmpeg is not included: put ffmpeg.exe and ffprobe.exe next to EternalDub.exe,
echo  or run in a Command Prompt:  winget install Gyan.FFmpeg
echo.
pause
exit /b 0

:pyside_quebrado
echo.
echo  O PySide6 esta instalado no Python, mas nao abre (instalacao pela metade ou versao que nao abre aqui).
echo  O EternalDub.exe sairia quebrado: nada foi gerado.
echo  Conserte primeiro: feche as ferramentas abertas pelo Python e rode no Prompt de Comando
echo     python -m pip uninstall -y PySide6 PySide6_Essentials PySide6_Addons shiboken6
echo     python -m pip install --no-cache-dir "PySide6==6.12.0"
echo  (no EternalTools: Consertar_Python_EternalTools.bat, na pasta EternalTools)
echo  PySide6 is installed but does not load. Fix it first with the two commands above.
echo.
pause
exit /b 1

:erro
echo.
echo  Deu erro. Copie o texto acima e relate em github.com/Moguel0818/EternalDub/issues
echo  Something went wrong. Copy the text above and report it at github.com/Moguel0818/EternalDub/issues
echo.
pause
exit /b 1
