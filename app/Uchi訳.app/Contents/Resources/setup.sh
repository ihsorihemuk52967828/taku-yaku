#!/bin/bash
# Uchi訳 前提一式インストーラ
#
# ダブルクリックで、次をまとめて用意します。
#   1. Uchi訳.app を /Applications へ
#   2. 翻訳スクリプト一式を ~/pdf-translate へ
#   3. Python仮想環境 ~/venvs/pdf-translate（PyMuPDF入り）
#   4. LM Studio（画面なし版 llmster。既にあればそれを使う）
#   5. 翻訳モデル PLaMo 3 Translate 8B（GGUF Q4_K_M、約5.3GB）
#   6. 小さなPDFで動作確認
#
# 何度実行しても大丈夫です。済んでいる段階は飛ばします。
# 既存ファイルは上書き前に .bak-日時 へ退避します。削除はしません。
# LLM判定モデル（gpt-oss-20b）は入れません。判定は既定でオフです。
#
# 使い方:
#   インストール.command をダブルクリック
#   bash install.command --check   … 何も変えず、現在の状態だけ表示
#   bash install.command --yes     … 確認なしで実行

set -u
cd "$(dirname "$0")"
HERE="$PWD"
STAMP="$(date +%Y%m%d-%H%M%S)"
MODEL="plamo-3-translate-8b"
MODEL_SPEC="https://huggingface.co/pfnet/plamo-3-translate-8b-GGUF@Q4_K_M"
LMS="$HOME/.lmstudio/bin/lms"
VENV="$HOME/venvs/pdf-translate"
DEST_SCRIPTS="$HOME/pdf-translate"
CHECK_ONLY=0
ASSUME_YES=0
FROM_APP=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    --yes) ASSUME_YES=1 ;;
    --from-app) FROM_APP=1; ASSUME_YES=1 ;;
  esac
done

# 同梱物の場所（アプリ内では Contents/Resources/payload/、
# dmg内では隠しフォルダ .payload/ と .Uchi訳.app、
# リポジトリ内では親フォルダと Uchi訳.app）
if [ -f "$HERE/payload/pipeline.py" ] && [ "$(basename "$HERE")" = "Resources" ]; then
  PAYLOAD="$HERE/payload"
elif [ -f "$HERE/.payload/pipeline.py" ]; then
  PAYLOAD="$HERE/.payload"
elif [ -f "$HERE/payload/pipeline.py" ]; then
  PAYLOAD="$HERE/payload"
elif [ -f "$HERE/../pipeline.py" ]; then
  PAYLOAD="$(cd "$HERE/.." && pwd)"
else
  PAYLOAD=""
fi
if [[ "$HERE" == *"/Uchi訳.app/Contents/Resources" ]]; then
  APP_SRC="$(cd "$HERE/../.." && pwd)"
elif [ -d "$HERE/.Uchi訳.app" ]; then
  APP_SRC="$HERE/.Uchi訳.app"
elif [ -d "$HERE/Uchi訳.app" ]; then
  APP_SRC="$HERE/Uchi訳.app"
else
  APP_SRC=""
fi

say()  { printf '%s\n' "$*"; }
step() { printf '\n【%s】%s\n' "$1" "$2"; }
warn() { printf '注意: %s\n' "$*"; }
die()  { printf '\n止めました: %s\n' "$*"; printf '直したら、このインストーラをもう一度実行してください。済んだ段階は飛ばします。\n'; exit 1; }

# 記録（--check では書かない）
if [ "$CHECK_ONLY" -eq 0 ]; then
  mkdir -p "$HOME/Library/Logs"
  exec > >(tee -a "$HOME/Library/Logs/uchi-yaku-install.log") 2>&1
fi

say "Uchi訳 前提一式インストーラ"
say "日時: $(date '+%Y-%m-%d %H:%M:%S')"

# ---- 環境確認 ----
ARCH="$(uname -m)"
OS_VER="$(sw_vers -productVersion 2>/dev/null || echo '?')"
OS_MAJOR="${OS_VER%%.*}"
MEM_GB=$(( $(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1024 / 1024 / 1024 ))
FREE_GB=$(df -Pk "$HOME" | awk 'NR==2 {printf "%d", $4/1024/1024}')
say "このMac: $ARCH / macOS $OS_VER / メモリ約${MEM_GB}GB / 空き約${FREE_GB}GB"

if [ "$ARCH" != "arm64" ]; then
  die "Apple Silicon（M1以降）のMacが必要です。このMacは $ARCH です。"
fi
case "$OS_MAJOR" in
  ''|*[!0-9]*) warn "macOSの版を確認できませんでした。" ;;
  *) if [ "$OS_MAJOR" -lt 14 ]; then die "macOS 14以降が必要です（現在 $OS_VER）。"; fi ;;
esac
if [ "$MEM_GB" -gt 0 ] && [ "$MEM_GB" -lt 16 ]; then
  warn "メモリが約${MEM_GB}GBです。翻訳モデル（約5.3GB）は動く可能性がありますが、他のアプリを閉じて使う方が安定します。"
fi
if [ "$FREE_GB" -lt 10 ]; then
  die "空き容量が約${FREE_GB}GBしかありません。モデル等で約6GB使うため、10GB以上の空きを用意してください。"
fi
[ -n "$PAYLOAD" ] || die "翻訳スクリプト一式（.payload/pipeline.py）が見つかりません。dmgの中から実行してください。"
[ -n "$APP_SRC" ] || die "Uchi訳.app が見つかりません。dmgの中から実行してください。"

# ---- --check: 状態表示だけ ----
if [ "$CHECK_ONLY" -eq 1 ]; then
  say ""
  say "状態確認（何も変更しません）"
  [ -d "/Applications/Uchi訳.app" ] && say "  アプリ: /Applications/Uchi訳.app あり" || say "  アプリ: まだ入っていません"
  [ -f "$DEST_SCRIPTS/pipeline.py" ] && say "  スクリプト: $DEST_SCRIPTS あり" || say "  スクリプト: まだ入っていません"
  if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import fitz' >/dev/null 2>&1; then
    say "  Python環境: $VENV（PyMuPDF入り）あり"
  else
    say "  Python環境: まだ用意できていません"
  fi
  if [ -x "$LMS" ]; then
    say "  LM Studio: $LMS あり"
    if "$LMS" ls 2>/dev/null | grep -qi "$MODEL"; then
      say "  翻訳モデル: $MODEL あり"
    else
      say "  翻訳モデル: まだ取得していません（約5.3GB）"
    fi
  else
    say "  LM Studio: まだ入っていません（画面なし版 llmster を入れます）"
    say "  翻訳モデル: まだ取得していません（約5.3GB）"
  fi
  if curl -s --max-time 3 http://127.0.0.1:1234/v1/models >/dev/null 2>&1; then
    say "  ローカルサーバー: 127.0.0.1:1234 応答あり"
  else
    say "  ローカルサーバー: 応答なし（インストール時に起動します）"
  fi
  exit 0
fi

if [ "$ASSUME_YES" -eq 0 ]; then
  say ""
  say "次を行います。ダウンロードは合計約6GB、回線により数十分かかることがあります。"
  say "  アプリとスクリプトの配置、Python環境の作成、"
  say "  LM Studio（画面なし版）と翻訳モデル（約5.3GB）の取得、動作確認"
  printf '始める場合はEnterキーを押してください。中止はCtrl-Cです。'
  read -r _ || true
fi

# ---- 1. アプリ ----
step "1/6" "Uchi訳.app を /Applications へ入れます"
APP_DEST="/Applications/Uchi訳.app"
if [ "$APP_SRC" = "$APP_DEST" ] || [ "$APP_SRC" = "$HOME/Applications/Uchi訳.app" ]; then
  say "アプリは既に $APP_SRC にあります。飛ばします。"
  APP_DEST="$APP_SRC"
else
if ! (touch /Applications/.uchi-yaku-write-test 2>/dev/null && rm -f /Applications/.uchi-yaku-write-test); then
  mkdir -p "$HOME/Applications"
  APP_DEST="$HOME/Applications/Uchi訳.app"
  warn "/Applications へ書けないため、$APP_DEST へ入れます。"
fi
if [ -d "$APP_DEST" ]; then
  mv "$APP_DEST" "$APP_DEST.bak-$STAMP" || die "既存のアプリを退避できませんでした。"
  say "既存のアプリを $APP_DEST.bak-$STAMP へ退避しました。"
fi
ditto "$APP_SRC" "$APP_DEST" || die "アプリを複写できませんでした。"
xattr -dr com.apple.quarantine "$APP_DEST" 2>/dev/null || true
say "入れました: $APP_DEST"
fi

# ---- 2. スクリプト ----
step "2/6" "翻訳スクリプト一式を $DEST_SCRIPTS へ入れます"
mkdir -p "$DEST_SCRIPTS"
for f in pipeline.py translate_pdf.py check_translation.py glossary.example.tsv; do
  src="$PAYLOAD/$f"
  dst="$DEST_SCRIPTS/$f"
  [ -f "$src" ] || die "同梱物が足りません: $f"
  if [ -f "$dst" ] && ! cmp -s "$src" "$dst"; then
    cp "$dst" "$dst.bak-$STAMP"
    say "既存の $f を $f.bak-$STAMP へ退避しました。"
  fi
  cp "$src" "$dst" || die "$f を複写できませんでした。"
done
say "入れました。訳語集を使う場合は glossary.example.tsv を glossary.tsv へ複写して編集してください。"

# ---- 3. Python環境 ----
step "3/6" "Python仮想環境 $VENV を用意します"
if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import fitz' >/dev/null 2>&1; then
  say "既に用意できています。飛ばします。"
else
  if ! xcode-select -p >/dev/null 2>&1; then
    say "開発者ツール（Command Line Tools）が必要です。インストール画面を開きます。"
    xcode-select --install || true
    die "Command Line Tools のインストールが終わったら、このインストーラをもう一度実行してください。"
  fi
  PY="$(command -v python3 || true)"
  [ -n "$PY" ] || die "python3 が見つかりません。"
  "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || die "Python 3.9以降が必要です（$PY）。"
  if [ -e "$VENV" ]; then
    mv "$VENV" "$VENV.bak-$STAMP" || die "既存の仮想環境を退避できませんでした。"
    say "既存の仮想環境を $VENV.bak-$STAMP へ退避しました。"
  fi
  mkdir -p "$(dirname "$VENV")"
  "$PY" -m venv "$VENV" || die "仮想環境を作れませんでした。"
  "$VENV/bin/python" -m pip install PyMuPDF \
    || die "PyMuPDFを入れられませんでした。ネットワークを確認してください。"
  "$VENV/bin/python" -c 'import fitz' >/dev/null 2>&1 \
    || die "PyMuPDFの読み込み確認に失敗しました。"
  say "用意できました。"
fi

# ---- 4. LM Studio（画面なし版 llmster） ----
step "4/6" "LM Studio を用意します"
if [ -x "$LMS" ]; then
  say "既に入っています: $LMS"
else
  say "画面なし版 llmster を公式サイトから取得します（https://lmstudio.ai/install.sh）。"
  TMP_INSTALL="$(mktemp /tmp/uchi-llmster-install.XXXXXX.sh)"
  curl -fsSL https://lmstudio.ai/install.sh -o "$TMP_INSTALL" \
    || die "llmster の取得に失敗しました。ネットワークを確認してください。"
  bash "$TMP_INSTALL" || die "llmster のインストールに失敗しました。"
  rm -f "$TMP_INSTALL"
  [ -x "$LMS" ] || die "インストール後も $LMS が見つかりません。"
  say "入れました。"
fi
# GUI版があるMacではGUI側に任せ、画面なし版だけ常駐を起こす
if [ ! -d "/Applications/LM Studio.app" ]; then
  "$LMS" daemon up || warn "llmster の起動に失敗しました。次の段階で再試行します。"
fi
"$LMS" runtime update llama.cpp || warn "llama.cpp ランタイムの更新に失敗しました（既存のもので続行します）。"

# ---- 5. 翻訳モデル ----
step "5/6" "翻訳モデル $MODEL（GGUF Q4_K_M、約5.3GB）を用意します"
if "$LMS" ls 2>/dev/null | grep -qi "$MODEL"; then
  say "既に取得済みです。飛ばします。"
else
  say "取得を始めます。終わるまでこの画面を閉じないでください。"
  if ! "$LMS" get "$MODEL_SPEC" --gguf --yes; then
    "$LMS" get "$MODEL_SPEC" --gguf \
      || die "翻訳モデルの取得に失敗しました。ネットワークと空き容量を確認してください。"
  fi
  "$LMS" ls 2>/dev/null | grep -qi "$MODEL" \
    || die "取得後にモデル一覧で $MODEL を確認できませんでした。"
  say "取得できました。"
fi

# ---- 6. サーバー起動と動作確認 ----
step "6/6" "サーバーを起動し、小さなPDFで動作確認をします"
"$LMS" server start --port 1234 || warn "サーバー起動で警告が出ました。応答を確認します。"
ok=0
for _ in 1 2 3 4 5 6 7 8 9 10; do
  if curl -s --max-time 3 http://127.0.0.1:1234/v1/models >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
[ "$ok" -eq 1 ] || die "ローカルサーバー（127.0.0.1:1234）が応答しません。LM Studioの状態をご確認ください。"
say "サーバーが応答しました。モデルを読み込みます（少し時間がかかります）。"
"$LMS" load "$MODEL" --context-length 8192 -y \
  || die "翻訳モデルを読み込めませんでした。メモリ不足の可能性があります。他のアプリを閉じて再実行してください。"

TEST_DIR="$(mktemp -d /tmp/uchi-yaku-test.XXXXXX)"
"$VENV/bin/python" - "$TEST_DIR/test.pdf" <<'PYEOF'
import sys
import fitz
doc = fitz.open()
page = doc.new_page()
page.insert_textbox(fitz.Rect(72, 72, 520, 200),
    "This is a short test paper. The purpose of this test is to confirm "
    "that Uchi-yaku can translate a PDF on this Mac.", fontsize=12)
doc.save(sys.argv[1])
PYEOF
[ -f "$TEST_DIR/test.pdf" ] || die "動作確認用PDFを作れませんでした。"
if "$VENV/bin/python" "$DEST_SCRIPTS/pipeline.py" "$TEST_DIR/test.pdf" --no-judge --force \
     && [ -f "$TEST_DIR/test_ja.md" ]; then
  say ""
  say "動作確認できました。訳文の冒頭:"
  head -c 400 "$TEST_DIR/test_ja.md"; say ""
else
  die "動作確認の翻訳に失敗しました。記録は ~/Library/Logs/uchi-yaku-install.log にあります。"
fi

# アプリが次回起動時に「セットアップ済み」と判定するための印
touch "$DEST_SCRIPTS/.setup-done"

say ""
say "■■■■ インストール完了 ■■■■"
if [ "$FROM_APP" -eq 1 ]; then
  say "アプリの画面に戻り、論文PDFを落として③「翻訳を開始」を押してください。"
else
  say "「$APP_DEST」を開き、論文PDFを落として③「翻訳を開始」を押してください。"
fi
say "再起動後も、③を押せばサーバーとモデルの読み込みは自動で行います。"
say "記録: ~/Library/Logs/uchi-yaku-install.log"
if [ "$FROM_APP" -eq 0 ]; then
  printf 'Enterキーを押すとこの画面を閉じます。'
  read -r _ || true
fi
