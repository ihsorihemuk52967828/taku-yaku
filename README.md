# 宅訳（ローカルLLM）

論文・レポートなどの文書（PDF・テキスト）を、自分のパソコン（Mac／Windows／Linux）上のローカルLLMで翻訳する道具です。テキストは貼り付けても、.txt／.mdファイルでも受け付けます。学術的な文書に合わせて調整してあります。
本文を外部サービスへ送りません。

使うだけの場合は、[Releases](https://github.com/ihsorihemuk52967828/taku-yaku/releases)から、お使いのOSに合う配布物をダウンロードしてください。

- **macOS**：`TakuYaku-0.4.1.dmg` を開き、「宅訳」をApplicationsへドラッグして開いてください。ダウンロードした場合は、初回に「検証できません」と出ることがあります。システム設定の「プライバシーとセキュリティ」から「このまま開く」を押してください。
- **Windows**：`TakuYaku-0.4.1-windows-x64.zip`（ARM64版は `...-windows-arm64.zip`）を展開し、`TakuYaku` フォルダの中の `TakuYaku.exe` を実行してください。ブラウザで画面が開きます。終了する場合は、コンソールのウインドウを閉じてください。署名をしていないため、初回にSmartScreenの警告が出ることがあります。「詳細情報」を押してから「実行」を押してください。
- **Linux**：`TakuYaku-0.4.1-linux-x64.tar.gz`（ARM64版は `...-linux-arm64.tar.gz`）を展開し、`TakuYaku` フォルダの中の `TakuYaku` を実行してください。ブラウザで画面が開きます。終了する場合は、コンソールのウインドウを閉じるか、Ctrl+Cを押してください。

どのOSでも、初回だけ画面の「セットアップを開始」を押すと、前提一式（約6GB）を自動で用意し、小さなPDFで動作確認まで行います。ターミナル操作は不要です。

起動時に、GitHubの配布ページに新しい版があるかどうかを確認します。新しい版があるときだけ知らせ、自動では置き換えません。確認では版の情報だけを問い合わせ、文書は送りません。macOS版はメニューの「設定」から、Windows／Linux版は知らせの中から、起動時の確認を止めることができます。

Windows／Linux版はv0.3.0で追加した試行版です。画面と翻訳の流れは確認しておりますが、翻訳モデル（約5.3GB）の速度は、x64の実機（できればGPU搭載、メモリ16GB以上）での確認がまだ済んでおりません。CPUだけで動かす場合は、1本の論文に長い時間がかかる可能性があります。

- 対応言語は英語（en）、日本語（ja）、中国語（zh）、韓国語（ko）、
  ドイツ語（de）、フランス語（fr）、スペイン語（es）の7言語。
  原文と訳文の言語を選べます（既定は英語→日本語）。
- 日本語訳はである調が既定です（です・ます調にも変更できます）。
- TSV訳語集で専門用語の訳をそろえられます。
- テキスト（貼り付け、またはUTF-8の.txt／.mdファイル）も翻訳できます。訳文は画面に表示され、コピーできます。
- 図・表・別行立て数式はPNGとして切り出し、訳文Markdownへ埋め込みます（PDFの場合）。
- 画像PDF（スキャン）はTesseractで自動OCRします。
- 訳文の点検として、機械的検査、逆翻訳照合（訳文を原文の言語へ
  戻して原文と比べる）、任意のLLM判定（汎用モデルによる採点）が
  あります。
- 途中で止めても、キャッシュから続きを再開できます。

画面から操作する形（macOSは「宅訳.app」、Windows／Linuxは
ローカルWeb画面の `launcher.py` を単体実行ファイルにしたもの）と、
コマンドラインの両方があります。実体は同じ `pipeline.py` です。

## 前提

- macOS／Windows／Linux（画面を使う場合。コマンドラインはPython 3が動く環境）
- [LM Studio](https://lmstudio.ai/)（ローカルサーバーを有効化。
  既定の接続先は `http://127.0.0.1:1234/v1`）
- 翻訳モデル。動作確認は PLaMo 3 Translate 8B（Preferred Networks）です。
  LM Studioで `pfnet/plamo-3-translate-8b-GGUF` の Q4_K_M（5.28GB）を
  取得してください。BF16版（`pfnet/plamo-3-translate-8b`、約17GB）では
  ありません。モデル名は既定で `plamo-3-translate-8b` を想定します。
  他の翻訳モデル（Hy-MT、Index-Translate、TranslateGemma）や汎用LLMも
  プロファイル切り替えで使えます。
- LLM判定を使う場合は汎用モデル（既定 `openai/gpt-oss-20b`）。
  翻訳モデルとは自動で入れ替えます（同時常駐はしません）。
- Python仮想環境と PyMuPDF（PDF抽出と図表の切り出しに使います）。
  仮想環境はスクリプトを置いたフォルダの外に作る形を想定しています。

```bash
python3 -m venv ~/venvs/pdf-translate
~/venvs/pdf-translate/bin/pip install PyMuPDF
```

- Tesseract（任意。画像PDFのOCRに使います。原文の言語の
  言語データが必要です。なければ警告して英語でOCRします）

## 配置

このフォルダ一式を `~/pdf-translate/` に置いてください。
「宅訳.app」は `~/pdf-translate/pipeline.py` と
`~/venvs/pdf-translate` の仮想環境を参照します。

Windows／Linux版を自分で作る場合は、Python仮想環境で
`pip install -r requirements.txt pyinstaller` の後に
`python -m PyInstaller TakuYaku.spec --noconfirm` を実行してください。
`dist/TakuYaku/` に単体実行ファイル一式ができます。

別のMacへ入れる場合は、`app/` で `bash build.sh` の後に
`bash make_dmg.sh` を実行し、できた `宅訳.dmg` を渡してください。
受け取ったMacで「宅訳」をApplicationsへドラッグして開き、
初回起動時に画面の「セットアップを開始」を押すと、スクリプト、
Python環境、LM Studio（画面なし版 llmster）、翻訳モデル（約5.3GB）を
まとめて用意し、動作確認まで行います。
詳しくは `app/README.md` をご覧ください。

## 使い方（Windows／Linux版の画面）

`TakuYaku.exe`（Windows）または `TakuYaku`（Linux）を実行すると、
ブラウザで画面が開きます。画面上部の案内が次に押すボタンを1つだけ示します。
初回は「セットアップを開始」、次に「PDFを翻訳」「テキストを翻訳」のどちらかを選び、PDFを落とすかテキストを貼り付けて「③ 翻訳を開始」を押す形です。テキストファイル（.txt／.md）を落としても同じです。
モデルの読み込みと切り替えは自動です。言語、文体、訳語集、LLM判定の有無、
モデル名は画面上で選べます。実行中は「中断」を押せ、完了分はキャッシュから
再開できます。記録欄は選択・コピーでき、「記録をすべてコピー」もあります。

出力先は入力と同じフォルダではなく、作業フォルダ
（Windowsは `%LOCALAPPDATA%\TakuYaku`、Linuxは `~/.local/share/TakuYaku`）
の下の `output/<入力名>/` です。画面の「出力先フォルダ」に場所を貼り付けると、その下の入力名ごとのフォルダへ保存し、次回も覚えます。完了画面の「④ 出力フォルダを開く」で開けます。テキストの訳文は画面にも表示され、「訳文をコピー」で写せます。
訳語集は作業フォルダの `glossary.tsv` を使います（初回セットアップで見本を置きます）。

Windowsでは、セットアップの途中でllmsterの黒いウインドウ
（題名が `C:\Users\<名前>\.lmstudio\bin\...`）が開くことがあります。
これは宅訳ではありません。閉じずに最小化してください。

## 使い方（macOSアプリ）

```bash
cd ~/pdf-translate/app
bash build.sh
open 宅訳.app
```

PDFを画面へ落として「③ 翻訳を開始」を押す形です。画面上部の案内が
次に押すボタンを1つだけ示し、モデルの読み込みと切り替えは自動です。
言語、モデル、LLM判定の有無はメニューバーの「設定」で選びます。
詳しくは `app/README.md` をご覧ください。

## 使い方（コマンドライン）

翻訳から点検まで一括で行う場合は `pipeline.py` を使います。
段階1翻訳、段階2点検（機械的検査＋逆翻訳照合）、段階3LLM判定の
順に実行します。判定の段階では自動的に翻訳モデルを取り外し、
判定モデルを読み込んで続行します。読み込めない場合は、翻訳と
点検の結果を残してその旨を表示して終わります。
手動で入れ替えたい場合は `--manual-judge` を付けます。
LM Studioでリモートデバイスを使っている場合は、優先デバイスを
自分のパソコン（Local）側にしておいてください。

```bash
cd ~/pdf-translate
~/venvs/pdf-translate/bin/python pipeline.py ~/Downloads/paper.pdf
# 判定なし（逆翻訳照合まで）: --no-judge
# 言語を変える場合: --source-lang de --target-lang ja など
# 手動入れ替え: --manual-judge
```

翻訳だけを行う場合は `translate_pdf.py` を使います。
まず抽出だけを行い、読み順・欠落を確認し、次に先頭2チャンクだけ
試訳して訳質と速度を測ることをおすすめします。

```bash
~/venvs/pdf-translate/bin/python translate_pdf.py paper.pdf --extract-only
~/venvs/pdf-translate/bin/python translate_pdf.py paper.pdf \
  --model <読み込み中のモデル名> --limit-chunks 2
~/venvs/pdf-translate/bin/python translate_pdf.py paper.pdf \
  --model <読み込み中のモデル名> --glossary glossary.tsv
```

訳語集は `glossary.example.tsv` を複写して `glossary.tsv` とし、
論文ごとに編集してください（原文の用語、タブ、訳語）。
チャンク内に現れる語だけが指示に入ります。

点検だけを行う場合は `check_translation.py` を使います。

```bash
~/venvs/pdf-translate/bin/python check_translation.py paper_bilingual.md
```

## 出力（コマンドラインでは入力と同じフォルダ、または `--out-dir`。macOS版は「出力先を選ぶ」で指定でき、未指定なら入力と同じフォルダ。Windows／Linux版の画面では作業フォルダの下の `output/<入力名>/`、または画面で指定したフォルダの下の入力名ごとのフォルダ）

- `<名前>_source.md` … 抽出原文（チャンク番号とページ付き）
- `<名前>_<訳文言語>.md` … 訳文（既定は `<名前>_ja.md`）
- `<名前>_bilingual.md` … 対訳。点検警告のあるチャンクには「要確認」が付きます
- `<名前>_translate_report.md` … モデル、所要時間、要確認チャンク一覧
- `<名前>_check_report.md` … 点検報告（疑わしい順）
- `<名前>_figures/` … 図・表・数式の切り出しPNG
- `.<名前>_translate_cache.jsonl` ほか … 再開用キャッシュ。
  訳し直す場合は `--force` を付けるか、このファイルを退避してください

## 仕様上の判断

- 1チャンクは原文3,000文字まで（`--chunk-chars` で変更）。
- 参考文献は既定で訳さず原文のまま残します（`--keep-references` で
  訳せます）。書籍の目次にも短い "References" が現れるため、見出しの
  うち最後のものだけを参考文献の開始とします。
- 数値・引用・図表番号は原文どおり保持するよう指示し、訳後に
  数値の欠落・訳文の長さ・原文言語の残存を機械的に点検します。
- 抽出時に、縦向きの行（出版社の透かし等）、DOI行・ダウンロード表示・
  頁番号だけの行を落とします。数式用フォントの化けた記号の一部は
  置き換えます。
- 点検は正しさの証明ではなく、目視確認すべき箇所の絞り込みです。

## 限界

- 表・数式・複雑なレイアウトは抽出時点で崩れることがあります。
  図表・数式の画像埋め込みは目安であり、取りこぼしや余分な
  切り出しがありえます（`--no-figures` で無効化できます）。
- OCRの読み取り誤りは訳文に影響します。数値や専門用語は
  点検報告と原PDFで確認してください。
- 訳質はモデル依存です。全文を訳す前に、同じ2チャンクを
  候補モデルで訳し比べることをおすすめします。

## ライセンス

- 本プロジェクトは GNU Affero General Public License v3
  （AGPL v3）です。全文は `LICENSE` をご覧ください。
- PDF抽出に使う PyMuPDF も AGPL v3（または商用ライセンス）です。
  本プロジェクトと組み合わせて配布する場合は、AGPL v3の条件に
  従ってください。
- 翻訳モデル PLaMo 3 Translate は
  [PLaMoコミュニティライセンス](https://plamo.preferredai.jp/info/plamo-community-license-en)
  の下で提供されます。私的使用・学術用途は登録なしで無償です。
  商業目的（事業での利用、製品・サービスへの組み込み、組織内利用を
  含む）には、PFNへの事前登録と、直近事業年度の収入・売上が
  10億円以下であることが条件です。生成物を公開する場合は、
  モデルの出力である旨の表示が必要です。
  **本プロジェクトにモデルの重みは含まれていません。**
  利用者が各自、公式配布元から取得してください。
- LM Studio、Tesseract、Poppler（pdftotext）等は外部の道具として
  呼び出すだけで、同梱していません。

## 訳文の公開について

訳した論文の訳文を公開する場合は、原著作物の権利（著作者・出版社の
許諾、ライセンス条件）を事前に確認してください。本道具の利用が、
原著作物の利用許諾を意味するものではありません。
