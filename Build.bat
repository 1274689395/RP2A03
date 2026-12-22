@echo off
cd /d "%~dp0"

echo [1/2] Installing PyInstaller...
python -m pip install --upgrade pyinstaller
if errorlevel 1 goto fail

echo [2/2] Building dist\RP2A03.exe ...
python -m pyinstaller --noconfirm --clean --onefile --windowed --name RP2A03 --add-data "Scores;Scores" Launcher.py
if errorlevel 1 goto fail

echo.
echo Done: dist\RP2A03.exe
echo First run creates a Scores folder next to the exe.
pause
exit /b 0

:fail
echo Build failed. Make sure Python 3.8+ is installed and online.
pause
exit /b 1
