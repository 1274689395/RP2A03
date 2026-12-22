#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
python3 -m pip install --upgrade pyinstaller numpy soundfile
python3 -m PyInstaller --noconfirm --clean --onefile --windowed --name RP2A03 \
  --add-data "Scores:Scores" \
  --collect-data soundfile --collect-binaries soundfile Launcher.py
echo "Done: dist/RP2A03"
