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

# アイコン（AppIcon.png から iconutil で生成）
if [ -f AppIcon.png ] && command -v iconutil >/dev/null 2>&1; then
  rm -rf AppIcon.iconset && mkdir AppIcon.iconset
  for s in 16 32 128 256 512; do
    sips -z $s $s AppIcon.png --out "AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) AppIcon.png --out "AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns AppIcon.iconset -o "$APP/Contents/Resources/AppIcon.icns"
  rm -rf AppIcon.iconset
fi

# 自分のMacで動かすための簡易署名
codesign --force --deep --sign - "$APP"

echo "完成しました: $PWD/$APP"
echo "まずこのフォルダ内のアプリを開いて動作を確認してください。"
echo "問題がなければ、/Applications へ移してください。"
