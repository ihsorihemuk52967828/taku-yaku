#!/bin/bash
# Uchi訳 dmg ファイルを作ります（ドラッグ導入の形）。
# 先に build.sh で Uchi訳.app を作っておいてください。
# 必要なもの: create-dmg（brew install create-dmg）
#
# dmg を開いたときの見え方（背景画像 dmg-background.png で案内）:
#   ①「Uchi訳」を「Applications」へドラッグ
#   ② Applications の「Uchi訳」を開く
#   ③ 初回だけ、画面の「セットアップを開始」を押す
# アプリ内には翻訳スクリプト一式とセットアップが同梱されており、
# 初回セットアップで Python環境・LM Studio（画面なし版 llmster）・
# 翻訳モデル PLaMo 3 Translate 8B（約5.3GB）を用意します。
set -euo pipefail
cd "$(dirname "$0")"

APP="Uchi訳.app"
DMG="Uchi訳.dmg"
STAGE="$(mktemp -d /tmp/uchi-yaku-dmg.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT

command -v create-dmg >/dev/null || {
  echo "create-dmg がありません。次を実行してから、もう一度お試しください:"
  echo "  brew install create-dmg"
  exit 1
}
if [ ! -d "$APP" ]; then
  echo "$APP がありません。先に次を実行してください:"
  echo "  bash build.sh"
  exit 1
fi
if [ ! -f "$APP/Contents/Resources/setup.sh" ]; then
  echo "$APP にセットアップが同梱されていません。build.sh で作り直してください。"
  exit 1
fi
for f in dmg-background.png "dmg-background@2x.png"; do
  if [ ! -f "$f" ]; then
    echo "同梱物が足りません: $f"
    exit 1
  fi
done

# 背景（Retina用に tiff へ束ねる。できなければ png のまま使う）
BACKGROUND="dmg-background.png"
if command -v tiffutil >/dev/null 2>&1; then
  if tiffutil -cathidpicheck dmg-background.png "dmg-background@2x.png" \
       -out "$STAGE/background.tiff" >/dev/null 2>&1; then
    BACKGROUND="$STAGE/background.tiff"
  fi
fi

SRC="$STAGE/src"
mkdir -p "$SRC"
cp -R "$APP" "$SRC/"

cat > "$SRC/はじめにお読みください.txt" <<'EOF'
Uchi訳 インストール

1. 「Uchi訳」を「Applications」へドラッグしてください。
2. Applications の「Uchi訳」を開いてください。
   「検証できません」と出て開けない場合は、次の順にしてください。
   (a) その画面を閉じます。
   (b) アップルメニュー →「システム設定」→「プライバシーと
       セキュリティ」を開きます。
   (c) 下の方にある「Uchi訳」の「このまま開く」を押します
       （最初の1回だけです）。
3. 初回だけ、画面右上の「セットアップを開始」を押してください。
   翻訳スクリプト、Python環境、LM Studio（画面なし版）、
   翻訳モデル（約5.3GB）をまとめて用意し、最後に小さなPDFで
   動作確認をします。ダウンロードは合計約6GBです。
4. 「セットアップ完了」と出たら、論文PDFを画面へ落として、
   ③「翻訳を開始」を押してください。

セットアップが途中で止まっても、もう一度「セットアップを開始」を
押せば続きから進みます。済んだ段階は飛ばします。

必要なもの: Apple Silicon（M1以降）、macOS 14以降、
空き容量10GB以上。メモリ16GB以上を推奨します。
EOF

# 検疫属性（quarantine）を外す。これが残っていると、開いたMacで
# 「検証できません」と止められる。dmg自体の受け渡しはUSBメモリや
# 共有フォルダで行うこと（AirDropやメール添付では属性が付き直す）。
xattr -cr "$SRC" 2>/dev/null || true

VOLICON_ARGS=()
if [ -f "$APP/Contents/Resources/AppIcon.icns" ]; then
  VOLICON_ARGS=(--volicon "$APP/Contents/Resources/AppIcon.icns")
fi

# 開いたままの同名ボリュームがあると作り直しに失敗する
hdiutil detach "/Volumes/Uchi訳" -force >/dev/null 2>&1 || true
rm -f "$DMG"
create-dmg \
  --volname "Uchi訳" \
  --background "$BACKGROUND" \
  --window-pos 200 100 --window-size 720 610 \
  --icon-size 96 --text-size 14 \
  --icon "Uchi訳.app" 190 215 \
  --app-drop-link 530 215 \
  --icon "はじめにお読みください.txt" 360 350 \
  --hide-extension "Uchi訳.app" \
  ${VOLICON_ARGS[@]+"${VOLICON_ARGS[@]}"} \
  --no-internet-enable \
  "$DMG" "$SRC" > /tmp/uchi-create-dmg.log 2>&1 || {
    echo "dmg作成に失敗しました。記録の末尾です:"
    tail -20 /tmp/uchi-create-dmg.log
    exit 1
  }

# create-dmg の作業用ボリューム（/Volumes/dmg.XXXXXX）が残っていたら取り出す
for v in /Volumes/dmg.*; do
  if [ -d "$v/Uchi訳.app" ]; then
    hdiutil detach "$v" -force >/dev/null 2>&1 || true
  fi
done

echo "完成しました: $PWD/$DMG"
ls -lh "$DMG"
echo "中身:"
hdiutil attach -nobrowse -readonly "$DMG" >/dev/null
ls -a "/Volumes/Uchi訳"
hdiutil detach "/Volumes/Uchi訳" >/dev/null
