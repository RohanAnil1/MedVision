#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
.venv/bin/python -m PyInstaller --noconfirm --onedir --name medvision-backend --paths backend --collect-all pydicom --collect-all pylibjpeg --collect-all libjpeg --collect-all openjpeg --collect-all jpeg_ls --collect-all SimpleITK --collect-submodules keyring.backends --copy-metadata keyring --add-data "$PWD/backend/medvision/detect/worker.py:medvision/detect" --add-data "$PWD/backend/medvision/detect/engine.py:medvision/detect" --add-data "$PWD/backend/medvision/detect/weights.json:medvision/detect" --distpath build/backend --workpath build/pyinstaller --specpath build backend/run_backend.py
