#!/bin/bash
# 宅訳.app をこのフォルダ内に作成します。
# 翻訳スクリプト一式と初回セットアップ（install.command）を
# アプリ内に同梱します。別のMacへはドラッグ導入でき、初回起動時に
# アプリの画面から前提一式（Python環境・LM Studio・モデル）を用意します。
set -euo pipefail
cd "$(dirname "$0")"

APP="宅訳.app"

if ! command -v swiftc >/dev/null 2>&1; then
  echo "swiftc が見つかりません。次を実行してから、もう一度お試しください:"
  echo "  xcode-select --install"
  exit 1
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/ja.lproj"

swiftc -O -o "$APP/Contents/MacOS/RonbunHonyaku" main.swift -framework Cocoa
cp Info.plist "$APP/Contents/Info.plist"
cp ja.lproj/InfoPlist.strings ja.lproj/Localizable.strings \
  "$APP/Contents/Resources/ja.lproj/"

# 初回セットアップ一式を同梱（スクリプト本体は初回起動時に
# ~/pdf-translate へ配置され、以後はそちらが実体になります）
mkdir -p "$APP/Contents/Resources/payload"
for f in ../pipeline.py ../translate_pdf.py ../check_translation.py ../glossary.example.tsv; do
  if [ ! -f "$f" ]; then
    echo "同梱物が足りません: $f"
    exit 1
  fi
  cp "$f" "$APP/Contents/Resources/payload/"
done
cp install.command "$APP/Contents/Resources/setup.sh"
chmod +x "$APP/Contents/Resources/setup.sh"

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
codesign --verify --deep --strict "$APP"

echo "完成しました: $PWD/$APP"
echo "まずこのフォルダ内のアプリを開いて動作を確認してください。"
echo "問題がなければ、/Applications へ移してください。"
