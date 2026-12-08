@echo off
REM ==================================================================
REM  Gera o pacote de distribuicao do SWR Falado.
REM  So e preciso Python no PC de quem faz o build. O .exe gerado ja
REM  inclui o Python, o pyserial e o pywin32: o PC do utilizador nao
REM  precisa de instalar nada.
REM ==================================================================
cd /d "%~dp0"

python -m pip install --upgrade pyserial pywin32 pyinstaller || goto :erro

python -m PyInstaller --noconfirm --clean --onefile --windowed --name SWR_Falado ^
  --hidden-import win32com.client --hidden-import pythoncom --hidden-import pywintypes ^
  --hidden-import serial.tools.list_ports ^
  --exclude-module pygame --version-file version_info.txt ^
  swr_falado.py || goto :erro

python empacotar.py || goto :erro

echo.
echo Envie o ficheiro dist\SWR_Falado.zip
pause
exit /b 0

:erro
echo.
echo ERRO no build. Veja as mensagens acima.
pause
exit /b 1
