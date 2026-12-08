@echo off
REM Cria um atalho "SWR Falado" no ambiente de trabalho com a tecla
REM de atalho Ctrl+Alt+S. Corra uma vez, a partir da pasta do programa.
cd /d "%~dp0"
set PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe
if not exist "%PS%" set PS=powershell
"%PS%" -NoProfile -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\SWR Falado.lnk');" ^
  "$s.TargetPath='%~dp0SWR_Falado.exe'; $s.WorkingDirectory='%~dp0'; $s.Hotkey='CTRL+ALT+S';" ^
  "$s.Description='Medidor de SWR falado'; $s.Save()"
if errorlevel 1 (
  echo Nao foi possivel criar o atalho.
) else (
  echo Atalho criado no ambiente de trabalho. Tecla de atalho: Control Alt S.
)
pause
