#!/usr/bin/env python3
"""翻訳から点検までを一括実行する。

段階:
  1. translate_pdf.py で翻訳（PLaMo）
  2. check_translation.py で機械的検査 + 逆翻訳照合（PLaMoのまま）
  3. 任意: 判定モデルへ入れ替えてLLM判定を追加

判定モデル（既定 gpt-oss-20b）はPLaMoと同時常駐できないため、
段階3の前に自動でモデルを入れ替える。
--no-judge で段階2まで、--manual-judge で手動入れ替え、
--yes で入れ替え済みとしてそのまま進む。
各段階はキャッシュから再開できるので、途中で止めても同じ
コマンドで続きから実行できる。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_lms() -> str:
    """LM Studioの lms コマンドの場所をOSごとに解決する。"""
    for name in ("lms", "lms.exe"):
        found = shutil.which(name)
        if found:
            return found
    home = Path.home()
    candidates = [
        home / ".lmstudio" / "bin" / "lms",
        home / ".lmstudio" / "bin" / "lms.exe",
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "LM Studio" / "lms.exe")
        candidates.append(Path(local_app_data) / "Programs" / "LM Studio" / "lms.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return "lms.exe" if sys.platform.startswith("win") else "lms"


def external_env() -> dict:
    """外部コマンド（lms等）へ渡す環境。

    PyInstallerが同梱物への道筋をLD_LIBRARY_PATH等へ入れるため、そのまま
    渡すと外部コマンドが同梱の古いOpenSSL等を拾って動かなくなることがある
    （2026-12-23、debianarmのllmster導入で確認）。起動前の値に戻す。
    """
    env = dict(os.environ)
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = env.pop(var + "_ORIG", None)
        if orig:
            env[var] = orig
        elif getattr(sys, "frozen", False):
            env.pop(var, None)
    return env


def script_cmd(script_name: str) -> list[str]:
    """子スクリプトの起動コマンド。単体実行ファイル（PyInstaller）では
    自分自身の隠しモードで同じスクリプトを実行する。"""
    if getattr(sys, "frozen", False):
        mode = {
            "translate_pdf.py": "--run-translate",
            "check_translation.py": "--run-check",
        }[script_name]
        return [sys.executable, mode]
    return [sys.executable, str(HERE / script_name)]


def run(cmd: list[str], label: str) -> None:
    print(f"\n=== {label} ===", flush=True)
    print("+ " + " ".join(cmd), flush=True)
    result = subprocess.run(cmd)
    if result.returncode != 0:
        raise SystemExit(
            f"{label}が失敗しました（終了コード{result.returncode}）。"
            "完了分はキャッシュに残っておりますので、原因を直して"
            "同じコマンドを再実行してください。"
        )


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        description="文書（PDF・テキスト）の翻訳から点検までを一括実行する"
                    "（既定: 英語→日本語）"
    )
    parser.add_argument("input", type=Path,
                        help="入力ファイル（PDF、またはUTF-8の.txt／.md）")
    parser.add_argument("--model", default="plamo-3-translate-8b",
                        help="翻訳・逆翻訳モデル（既定 plamo-3-translate-8b）")
    parser.add_argument("--judge-model", default="openai/gpt-oss-20b",
                        help="判定モデル（既定 openai/gpt-oss-20b）")
    parser.add_argument("--no-judge", action="store_true",
                        help="LLM判定を行わず、逆翻訳照合までで終える")
    parser.add_argument("--yes", action="store_true",
                        help="モデル入れ替えの確認で待たない")
    parser.add_argument("--manual-judge", action="store_true",
                        help="判定モデルへの入れ替えを手動で行う（既定は自動）")
    parser.add_argument("--base-url", default="http://127.0.0.1:1234/v1")
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--style", choices=["dearu", "desumasu"],
                        default="dearu")
    parser.add_argument("--pages", help="対象ページ。例: 1-3,5")
    parser.add_argument("--limit-chunks", type=int,
                        help="試行用に先頭Nチャンクだけ処理する")
    parser.add_argument("--chunk-chars", type=int, default=3000)
    parser.add_argument("--keep-references", action="store_true")
    parser.add_argument("--no-figures", action="store_true")
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--force", action="store_true",
                        help="キャッシュを使わず訳し直す・点検し直す")
    parser.add_argument("--source-lang",
                        choices=["de", "en", "es", "fr", "ja", "ko", "zh"],
                        default="en", help="原文の言語（既定 en）")
    parser.add_argument("--target-lang",
                        choices=["de", "en", "es", "fr", "ja", "ko", "zh"],
                        default="ja", help="訳文の言語（既定 ja）")
    args = parser.parse_args()
    if args.source_lang == args.target_lang:
        raise SystemExit("原文の言語と訳文の言語が同じです。")

    args.pdf = args.input  # 以下の処理は入力の種類によらず共通
    if not args.pdf.is_file():
        raise SystemExit(f"入力ファイルが見つかりません: {args.pdf}")
    out_dir = args.out_dir or args.pdf.parent
    stem = args.pdf.stem
    bilingual = out_dir / f"{stem}_bilingual.md"

    translate_cmd = [
        *script_cmd("translate_pdf.py"), str(args.pdf),
        "--model", args.model, "--base-url", args.base_url,
        "--out-dir", str(out_dir), "--style", args.style,
        "--chunk-chars", str(args.chunk_chars),
        "--source-lang", args.source_lang,
        "--target-lang", args.target_lang,
    ]
    if args.glossary:
        translate_cmd += ["--glossary", str(args.glossary)]
    if args.pages:
        translate_cmd += ["--pages", args.pages]
    if args.limit_chunks:
        translate_cmd += ["--limit-chunks", str(args.limit_chunks)]
    if args.keep_references:
        translate_cmd.append("--keep-references")
    if args.no_figures:
        translate_cmd.append("--no-figures")
    if args.no_ocr:
        translate_cmd.append("--no-ocr")
    if args.force:
        translate_cmd.append("--force")
    run(translate_cmd, "段階1/3 翻訳")

    check_cmd = [
        *script_cmd("check_translation.py"), str(bilingual),
        "--model", args.model, "--base-url", args.base_url,
        "--source-lang", args.source_lang,
        "--target-lang", args.target_lang,
    ]
    if args.limit_chunks:
        check_cmd += ["--limit-chunks", str(args.limit_chunks)]
    if args.force:
        check_cmd.append("--force")
    run(check_cmd, "段階2/3 点検（機械的検査 + 逆翻訳照合）")

    if args.no_judge:
        print("\n完了: 翻訳と逆翻訳照合まで終わりました。")
        print(f"点検報告: {out_dir / (stem + '_check_report.md')}")
        return 0

    if not args.yes and not args.manual_judge:
        # 判定モデルへの入れ替えを自動で行う
        lms = find_lms()
        print("\n判定モデルへ自動で切り替えています。お待ちください。", flush=True)
        subprocess.run([lms, "unload", args.model],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=external_env())
        loaded = subprocess.run(
            [lms, "load", args.judge_model, "--context-length", "8192", "-y"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", env=external_env())
        if loaded.returncode != 0:
            print("判定モデルを読み込めませんでした（メモリ不足の可能性があります）。")
            print("翻訳と逆翻訳照合の結果は出力済みです。判定だけ後で実行できます。")
            print(f"点検報告: {out_dir / (stem + '_check_report.md')}")
            return 0
        print("判定モデルへ切り替えました。", flush=True)
    elif not args.yes:
        print(
            "\n段階3では判定モデルを使います。モデルを入れ替えてください。\n"
            f"  lms unload {args.model}\n"
            "  lms load   （対話選択で判定モデルをLocal側で読み込む）\n"
            f"判定モデル: {args.judge_model}（文脈8192で可）\n"
            "入れ替えが済んだらEnterキーを押してください。"
            "中止する場合はCtrl-Cです（段階2までの結果は残ります）。",
            flush=True,
        )
        try:
            input()
        except EOFError:
            pass

    judge_cmd = check_cmd + ["--judge-model", args.judge_model]
    run(judge_cmd, "段階3/3 LLM判定")

    print("\n完了: 翻訳・逆翻訳照合・LLM判定まで終わりました。")
    label = "日本語訳" if args.target_lang == "ja" else "訳文"
    print(f"{label}: {out_dir / (stem + '_' + args.target_lang + '.md')}")
    print(f"対訳: {bilingual}")
    print(f"点検報告: {out_dir / (stem + '_check_report.md')}")
    print(f"判定モデルを使い終わりましたら取り外してください: "
          f"lms unload {args.judge_model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
