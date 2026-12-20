@echo off
setlocal
cd /d "%~dp0"
uv venv --python 3.12 .venv
if errorlevel 1 exit /b 1
uv pip install --python .venv\Scripts\python.exe -r requirements-lock.txt
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe -m unittest discover -s . -p test_*.py -v
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe -m PyInstaller --noconfirm --onedir --windowed --name iPhone-Hardware-NFC-4 --distpath dist --workpath build --specpath . --hidden-import pymobiledevice3.osu.win_util --copy-metadata pymobiledevice3 app.py
if errorlevel 1 exit /b 1
echo Built: dist\iPhone-Hardware-NFC-4\iPhone-Hardware-NFC-4.exe
