#!/bin/bash
# Uchi訳.app をこのフォルダ内に作成します。
# 実体は ~/pdf-translate/pipeline.py で、アプリは画面だけを持ちます。
set -euo pipefail
cd "$(dirname "$0")"

APP="Uchi訳.app"

if ! command -v swiftc >/dev/null 2>&1; then
  echo "swiftc が見つかりません。次を実行してから、もう一度お試しください:"
  echo "  xcode-select --install"
  exit 1
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -O -o "$APP/Contents/MacOS/RonbunHonyaku" main.swift -framework Cocoa
cp Info.plist "$APP/Contents/Info.plist"

# 自分のMacで動かすための簡易署名
codesign --force --deep --sign - "$APP"

echo "完成しました: $PWD/$APP"
echo "まずこのフォルダ内のアプリを開いて動作を確認してください。"
echo "問題がなければ、/Applications へ移してください。"
