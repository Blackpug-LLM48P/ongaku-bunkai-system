#!/bin/bash
# macOS launcher: only the project's own .venv is created or modified.
set -euo pipefail
app_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$app_dir"

if [ ! -x "$app_dir/.venv/bin/python" ]; then
    app_python=""
    for candidate in python3.12 python3.11 python3.13 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; assert (3,11) <= sys.version_info[:2] < (3,14); import tkinter' >/dev/null 2>&1; then
            app_python="$candidate"
            break
        fi
    done
    if [ -z "$app_python" ]; then
        echo "Python 3.11～3.13 と tkinter が必要です。"
        echo "python.org のmacOSインストーラー版 Python 3.12 を用意してください。"
        echo "OSやセキュリティ設定を自動変更することはありません。"
        read -r -p "Enterで終了します。" answer
        exit 1
    fi
    echo "初回のみ、このフォルダー内に .venv を作り、解析ライブラリをダウンロードします。"
    read -r -p "続行しますか？ [y/N] " install_answer
    case "$install_answer" in
        y|Y) "$app_python" -m venv "$app_dir/.venv" ;;
        *) exit 0 ;;
    esac
fi

if ! "$app_dir/.venv/bin/python" -c 'import numpy, scipy, soundfile, matplotlib, tkinter' >/dev/null 2>&1; then
    "$app_dir/.venv/bin/python" -m pip install --only-binary=:all: -r "$app_dir/requirements.txt" || {
        echo "依存関係を導入できませんでした。READMEの必要環境を確認してください。"
        read -r -p "Enterで終了します。" answer
        exit 1
    }
fi

"$app_dir/.venv/bin/python" "$app_dir/app.py" || {
    echo "起動できませんでした。上のエラーを確認してください。"
    read -r -p "Enterで終了します。" answer
    exit 1
}
