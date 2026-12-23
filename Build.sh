#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
python3 -m pip install --upgrade pyinstaller numpy soundfile pillow
python3 -m PyInstaller --noconfirm --clean RP2A03.spec
echo "Done: dist/RP2A03"
