@echo off
setlocal
chcp 65001 >nul
title EternalDub
cd /d "%~dp0"

for %%F in (EternalDub_gui.py EternalDub_core.py EternalDub_emendas.py EternalDub_audio.py EternalDub_musica.py EternalDub_alinhamento.py EternalDub_master.py EternalDub_fluxo.py EternalDub_camadas.py EternalDub_mpls.py EternalDub_video.py EternalDub_legendas.py EternalDub_i18n.py detectar_atraso.py EternalRemux_bd.py EternalRemux_udf.py EternalRemux_core.py idiomas\en.json) do if not exist "%%F" (
  echo.
  echo  Falta o arquivo / Missing file: %%F
  echo  %~dp0
  echo  Coloque todos os arquivos do EternalDub na mesma pasta.
  echo  Put all EternalDub files in the same folder.
  echo.
  pause
  exit /b 1
)

call :procurar
if defined PY goto :run

rem  1.6.8 (05/12/2026): sem --upgrade (ele trocava o PySide6 que funcionava e podia deixa-lo pela metade).
rem  So instala o que falta; um PySide6 instalado que nao abre nao e mexido aqui (veja a mensagem).
python -m pip show PySide6 >nul 2>&1
if not errorlevel 1 goto :pyside_quebrado
echo.
echo  Instalando componentes (numpy, PySide6 6.12.0) - so na primeira vez...
echo  Installing components (numpy, PySide6 6.12.0) - first run only...
echo.
python -m pip install numpy "PySide6==6.12.0"
if errorlevel 1 py -3 -m pip install numpy "PySide6==6.12.0"
call :procurar
if defined PY goto :run

echo.
echo  Nao consegui instalar. Confira se o Python 3 esta instalado (python.org,
echo  marcando "Add python.exe to PATH") e rode este arquivo de novo.
echo  Could not install. Make sure Python 3 is installed (python.org, with
echo  "Add python.exe to PATH" checked) and run this file again.
echo.
pause
exit /b 1

:run
echo.
echo  Abrindo o EternalDub... / Starting EternalDub...
echo  (nao feche esta janela / do not close this window)
%PY% EternalDub_gui.py
if errorlevel 1 pause
exit /b

:pyside_quebrado
echo.
echo  O PySide6 esta instalado no Python, mas nao abre (instalacao pela metade ou versao que nao abre aqui).
echo  Feche as ferramentas abertas pelo Python e rode no Prompt de Comando:
echo     python -m pip uninstall -y PySide6 PySide6_Essentials PySide6_Addons shiboken6
echo     python -m pip install --no-cache-dir "PySide6==6.12.0"
echo  (no EternalTools: Consertar_Python_EternalTools.bat, na pasta EternalTools)
echo  PySide6 is installed but does not load. Fix it with the two commands above.
echo.
pause
exit /b 1

:procurar
set "PY="
python -c "import numpy; from PySide6 import QtCore" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY exit /b 0
py -3 -c "import numpy; from PySide6 import QtCore" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
exit /b 0
