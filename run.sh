#!/usr/bin/env sh
# APK Preview launcher
# -I keeps the interpreter isolated from PYTHONPATH/user site-packages;
# apk_preview.py adds its own directory to sys.path for the utils import.
SCRIPT_DIR="$(dirname "$0")"
exec python3 -I "$SCRIPT_DIR/apk_preview.py" "$@"
