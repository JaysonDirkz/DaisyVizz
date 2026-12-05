@echo off
rem Bouwt dist\DaisyVizz.exe (een los bestand) uit editor\editor.py met PyInstaller.
rem Vereist: pip install dearpygui pyserial pyinstaller
cd /d "%~dp0.."
set ROOT=%CD%
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name DaisyVizz ^
  --paths "%ROOT%\editor" --add-data "%ROOT%\shared\nodes.json;shared" ^
  --distpath "%ROOT%\dist" --workpath "%ROOT%\build\pyinstaller" --specpath "%ROOT%\build\pyinstaller" ^
  "%ROOT%\editor\editor.py"
