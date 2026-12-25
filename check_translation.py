#!/usr/bin/env python3
"""訳文の点検: 機械的検査 + 逆翻訳による意味の照合 + 任意のLLM判定。

対訳Markdown（translate_pdf.py の *_bilingual.md）を読み、チャンクごとに
次を調べ、疑わしい順に並べた報告を出す。

1. 機械的検査: 数値の欠落、原文言語の残存、文体の混在（日本語訳のみ）、
   括弧の不対応、同じ文の重複。
2. 逆翻訳照合: 訳文をPLaMoで原文の言語へ戻し、原文と比べる（chrF、内容語の
   重なり、数値の一致）。意味の脱落や取り違えの候補を拾うためのもので、
   訳文の自然さそのものは測れない。
3. LLM判定（--judge-model 指定時のみ）: 汎用LLMに、原文と訳文を渡して
   流暢さ・忠実さ・訳語・文体を採点させる。PLaMoは翻訳専用のため
   判定には使えない。

判定は「正しさの証明」ではなく、目視確認すべき箇所の絞り込みである。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from translate_pdf import (  # noqa: E402
    LANGUAGES, InfrastructureError, chat, lang_name, lang_name_en,
    validate,
)

CHECK_VERSION = "2026-12-14-v1"


# ------------------------------------------------------------------ parsing

CHUNK_RE = re.compile(
    # テキスト入力の対訳には頁表示がない（"## chunk 1" のみ）
    r"^## chunk (\d+)(?: \(p\.(\d+)-(\d+)\))?\s*$", re.MULTILINE
)


def parse_bilingual(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    matches = list(CHUNK_RE.finditer(text))
    chunks = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end]
        parts = re.split(r"^### (?:原文|訳文)\s*$", body, flags=re.MULTILINE)
        if len(parts) < 3:
            continue
        source = parts[1].strip()
        translation = re.sub(
            r"\n> 要確認:.*$", "", parts[2].strip(), flags=re.DOTALL
        ).strip()
        # 図表・数式の画像埋め込みは点検対象から外す。
        translation = re.sub(
            r"!\[[^\]]*\]\([^)]*\)\s*", "", translation).strip()
        chunks.append(
            {
                "index": int(m.group(1)),
                "pages": [int(m.group(2) or 1), int(m.group(3) or 1)],
                "source": source,
                "translation": translation,
            }
        )
    return chunks


def japanese_ratio(text: str) -> float:
    ja = len(re.findall(r"[ぁ-んァ-ヶ一-龯]", text))
    letters = len(re.findall(r"[A-Za-zぁ-んァ-ヶ一-龯]", text))
    return ja / letters if letters else 0.0


SCRIPT_RANGES = {
    "ja": r"[ぁ-んァ-ヶ一-龯]",
    "zh": r"[一-鿿]",
    "ko": r"[가-힣]",
}


def untranslated(source: str, translation: str, target_lang: str) -> bool:
    """True for chunks left in the source language (e.g. references)."""
    if target_lang == "ja":
        return japanese_ratio(translation) < 0.3
    pattern = SCRIPT_RANGES.get(target_lang)
    if pattern:
        hits = len(re.findall(pattern, translation))
        letters = len(re.findall(r"[^\W\d_]", translation, flags=re.UNICODE))
        return (hits / letters if letters else 0.0) < 0.3
    # Latin-script targets: identical (or near-identical) text means
    # the chunk was not translated.
    norm = lambda t: re.sub(r"\s+", " ", t.strip().lower())
    return norm(source) == norm(translation)


# --------------------------------------------------------- mechanical checks

def mechanical_checks(source: str, translation: str,
                      source_lang: str = "en",
                      target_lang: str = "ja") -> list[str]:
    warnings = list(validate(source, translation, source_lang, target_lang))

    if target_lang == "ja":
        polite = len(re.findall(r"(?:です|ます|でした|ました|でしょう)[。．]", translation))
        plain = len(re.findall(r"(?:である|だった|する|した|いる|ある|ない|れる|られる)[。．]", translation))
        if polite and plain:
            warnings.append(f"文体の混在（です・ます調{polite}文／常体{plain}文）")
        elif polite >= 2 and not plain:
            warnings.append(f"です・ます調になっている（{polite}文）")

    for open_b, close_b in [("（", "）"), ("「", "」"), ("『", "』"), ("(", ")")]:
        if translation.count(open_b) != translation.count(close_b):
            warnings.append(f"括弧{open_b}{close_b}の数が対応しない")

    split_re = r"(?<=[。．])" if target_lang == "ja" else r"(?<=[.!?。．])\s+"
    sentences = [s.strip() for s in re.split(split_re, translation) if len(s.strip()) > 20]
    dupes = [s for s, n in Counter(sentences).items() if n > 1]
    if dupes:
        warnings.append(f"同じ文の重複{len(dupes)}件")

    if re.search(r"[。、]{2,}|ーーー", translation) and target_lang == "ja":
        warnings.append("句読点・長音の重なり")
    return warnings


# ------------------------------------------------------------- back-translate

def back_translate(args: argparse.Namespace, translation: str) -> str:
    lines = [
        "[plamo-translate]",
        f"target_lang={args.source_lang}",
        f"source_lang={args.target_lang}",
    ]
    if args.source_lang == "ja":
        lines.append("form=plain")
    system = "\n".join(lines)
    return chat(
        args.base_url, args.api_key, args.model, system, translation,
        temperature=0.0, timeout=args.timeout,
        stop=["<|plamo:tag|>", "<|plamo:bos|>"],
    )


def normalize_en(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^\w ]+", " ", text, flags=re.UNICODE)
    text = text.replace("_", " ")
    return re.sub(r"\s+", " ", text).strip()


def chrf(reference: str, hypothesis: str, max_n: int = 6, beta: float = 2.0) -> float:
    """Character n-gram F-score (chrF), 0..1."""
    ref = normalize_en(reference).replace(" ", "")
    hyp = normalize_en(hypothesis).replace(" ", "")
    if not ref or not hyp:
        return 0.0
    precisions, recalls = [], []
    for n in range(1, max_n + 1):
        ref_grams = Counter(ref[i:i + n] for i in range(len(ref) - n + 1))
        hyp_grams = Counter(hyp[i:i + n] for i in range(len(hyp) - n + 1))
        if not ref_grams or not hyp_grams:
            continue
        match = sum((ref_grams & hyp_grams).values())
        precisions.append(match / sum(hyp_grams.values()))
        recalls.append(match / sum(ref_grams.values()))
    if not precisions:
        return 0.0
    p = sum(precisions) / len(precisions)
    r = sum(recalls) / len(recalls)
    if p == 0 or r == 0:
        return 0.0
    return (1 + beta ** 2) * p * r / (beta ** 2 * p + r)


STOPWORDS = set(
    "the a an and or of to in on for with as by is are was were be been "
    "that this these those it its from at not but we our their they he she "
    "than then such can may also more most other into over under between".split()
)


def content_word_f1(reference: str, hypothesis: str) -> float:
    def words(text: str) -> Counter:
        tokens = [w for w in normalize_en(text).split()
                  if len(w) > 2 and w not in STOPWORDS]
        if len(tokens) < 3:
            # Scripts without spaces (Chinese/Japanese/Korean):
            # fall back to character bigrams.
            chars = normalize_en(text).replace(" ", "")
            return Counter(chars[i:i + 2] for i in range(len(chars) - 1))
        return Counter(tokens)

    ref, hyp = words(reference), words(hypothesis)
    if not ref or not hyp:
        return 0.0
    match = sum((ref & hyp).values())
    p = match / sum(hyp.values())
    r = match / sum(ref.values())
    return 2 * p * r / (p + r) if p and r else 0.0


NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> Counter:
    return Counter(n.replace(",", "") for n in NUMBER_RE.findall(text))


# ----------------------------------------------------------------- LLM judge

def judge_system(source_lang: str, target_lang: str) -> str:
    if (source_lang, target_lang) == ("en", "ja"):
        return JUDGE_SYSTEM_JA
    style = ("である調の学術文として適切か" if target_lang == "ja"
             else f"{lang_name(target_lang)}の学術文として適切か")
    return f"""あなたは学術論文の{lang_name(source_lang)}から{lang_name(target_lang)}への翻訳を点検する校閲者である。原文と訳文を比べ、次の観点で1〜5点で採点し、問題箇所を具体的に挙げること。
- fluency: {lang_name(target_lang)}としての文法・自然さ（5が最も自然）
- fidelity: 原文の意味の保持。省略、追加、取り違えがないか
- terminology: 専門用語の訳の妥当さと一貫性
- style: {style}
出力はJSONのみとし、説明文を付けない。形式:
{{"fluency": 4, "fidelity": 5, "terminology": 4, "style": 5, "issues": ["問題の説明（訳文の該当箇所を引用）"]}}
問題がなければ issues は空配列にする。"""


JUDGE_SYSTEM_JA = """あなたは学術論文の英日翻訳を点検する校閲者である。原文と訳文を比べ、次の観点で1〜5点で採点し、問題箇所を具体的に挙げること。
- fluency: 日本語としての文法・自然さ（5が最も自然）
- fidelity: 原文の意味の保持。省略、追加、取り違えがないか
- terminology: 専門用語の訳の妥当さと一貫性
- style: である調の学術文として適切か
出力はJSONのみとし、説明文を付けない。形式:
{"fluency": 4, "fidelity": 5, "terminology": 4, "style": 5, "issues": ["問題の説明（訳文の該当箇所を引用）"]}
問題がなければ issues は空配列にする。"""


def judge_chunk(args: argparse.Namespace, source: str, translation: str) -> dict:
    user = f"原文:\n{source}\n\n訳文:\n{translation}"
    last_error = ""
    for attempt in range(2):  # JSONが崩れたら1回だけ聞き直す
        prompt = user
        if attempt:
            prompt += "\n\n前回の応答はJSONとして読めなかった。JSONだけを出力すること。"
        reply = chat(
            args.base_url, args.api_key, args.judge_model,
            judge_system(args.source_lang, args.target_lang), prompt,
            temperature=0.0, timeout=args.timeout,
        )
        m = re.search(r"\{.*\}", reply, flags=re.DOTALL)
        if not m:
            last_error = f"JSONとして読めない応答: {reply[:200]}"
            continue
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError as exc:
            last_error = f"JSON解析失敗: {exc}"
    return {"error": last_error}


def infer_target_lang(bilingual: Path) -> str | None:
    """Guess the target language from a sibling <stem>_<lang>.md file."""
    stem = bilingual.name.replace("_bilingual.md", "")
    found = [
        code for code in LANGUAGES
        if (bilingual.parent / f"{stem}_{code}.md").is_file()
    ]
    return found[0] if len(found) == 1 else None


# ---------------------------------------------------------------------- main

def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        description="対訳Markdownの訳文を点検し、疑わしい順に報告する"
    )
    parser.add_argument("bilingual", type=Path, help="*_bilingual.md")
    parser.add_argument("--base-url", default="http://127.0.0.1:1234/v1")
    parser.add_argument("--model", default="plamo-3-translate-8b",
                        help="逆翻訳に使うPLaMoのモデル名")
    parser.add_argument("--api-key",
                        default=os.environ.get("LMSTUDIO_API_KEY", "lm-studio"))
    parser.add_argument("--judge-model",
                        help="判定用汎用LLMのモデル名（任意。PLaMoは不可）")
    parser.add_argument("--no-back-translate", action="store_true",
                        help="機械的検査だけ行う")
    parser.add_argument("--limit-chunks", type=int)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--force", action="store_true",
                        help="キャッシュを使わず点検し直す")
    parser.add_argument("--source-lang", choices=sorted(LANGUAGES),
                        help="原文の言語（既定 en）")
    parser.add_argument("--target-lang", choices=sorted(LANGUAGES),
                        help="訳文の言語（既定 ja。省略時は隣の訳文"
                             "ファイル名 *_<言語>.md から推定を試みる）")
    args = parser.parse_args()
    if args.source_lang is None:
        args.source_lang = "en"
    if args.target_lang is None:
        args.target_lang = infer_target_lang(args.bilingual) or "ja"
    if args.source_lang == args.target_lang:
        raise SystemExit("原文の言語と訳文の言語が同じです。")

    if not args.bilingual.is_file():
        raise SystemExit(f"対訳ファイルが見つかりません: {args.bilingual}")
    if args.judge_model and "plamo" in args.judge_model.lower():
        raise SystemExit(
            "PLaMoは翻訳専用のため判定には使えません。"
            "汎用LLMのモデル名を指定してください。"
        )

    chunks = parse_bilingual(args.bilingual)
    if not chunks:
        raise SystemExit("チャンクを読み取れませんでした。対訳Markdownの形式をご確認ください。")
    if args.limit_chunks:
        chunks = chunks[: args.limit_chunks]

    cache_path = args.bilingual.with_name(
        "." + args.bilingual.stem + "_check_cache.jsonl"
    )
    cache: dict[str, dict] = {}
    if cache_path.exists() and not args.force:
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                cache[record["key"]] = record

    results = []
    started = time.time()
    with cache_path.open("a", encoding="utf-8") as cache_fh:
        for chunk in chunks:
            source, translation = chunk["source"], chunk["translation"]
            result = {
                "index": chunk["index"],
                "pages": chunk["pages"],
                "warnings": [],
                "skipped": False,
            }
            if untranslated(source, translation, args.target_lang):
                result["skipped"] = True  # 参考文献など原文のままの部分
                results.append(result)
                continue

            result["warnings"] = mechanical_checks(
                source, translation, args.source_lang, args.target_lang)

            # 判定モデルの有無で逆翻訳キャッシュを無効化しない。
            # 判定だけ後から足せるよう、キーには判定モデルを含めない。
            key_parts = [CHECK_VERSION, args.model,
                         str(args.no_back_translate), source, translation]
            if (args.source_lang, args.target_lang) != ("en", "ja"):
                key_parts = [args.source_lang, args.target_lang] + key_parts
            key = hashlib.sha256(
                "\0".join(key_parts).encode("utf-8")
            ).hexdigest()
            legacy_key = hashlib.sha256(
                "\0".join(
                    [CHECK_VERSION, args.model, "",
                     str(args.no_back_translate), source, translation]
                ).encode("utf-8")
            ).hexdigest()
            cached = None
            if not args.force:
                cached = (cache.get(key) or cache.get(legacy_key) or {}).get("result")
            if cached:
                result.update(cached)
                judge_done = bool(result.get("judge")) and "error" not in result["judge"]
                if not args.judge_model or judge_done:
                    results.append(result)
                    print(f"[{chunk['index']}] キャッシュ使用")
                    continue
                # 逆翻訳はキャッシュ済み。判定だけ実行する。

            try:
                if not cached and not args.no_back_translate:
                    back = back_translate(args, translation)
                    result["back_translation"] = back
                    result["chrf"] = round(chrf(source, back), 3)
                    result["word_f1"] = round(content_word_f1(source, back), 3)
                    missing = numbers(source) - numbers(back)
                    if missing:
                        result["warnings"].append(
                            "逆翻訳で消えた数値: " + ", ".join(sorted(missing))
                        )
                if args.judge_model and not (result.get("judge") and "error" not in result["judge"]):
                    result["judge"] = judge_chunk(args, source, translation)
            except InfrastructureError as exc:
                raise SystemExit(
                    f"チャンク{chunk['index']}で基盤側の失敗のため停止します。"
                    f"完了分はキャッシュに保存済みです。\n{exc}"
                )

            cache_fh.write(
                json.dumps({"key": key, "result": result}, ensure_ascii=False)
                + "\n"
            )
            cache_fh.flush()
            results.append(result)
            print(
                f"[{chunk['index']}] 完了 "
                f"(p.{chunk['pages'][0]}-{chunk['pages'][1]}, "
                f"chrF={result.get('chrf', '-')}, "
                f"警告{len(result['warnings'])}件, "
                f"経過{time.time() - started:.0f}秒)"
            )

    def risk(r: dict) -> float:
        if r["skipped"]:
            return -1.0
        score = 2.0 * len(r["warnings"])
        if "chrf" in r:
            score += 3.0 * (1.0 - r["chrf"])
        judge = r.get("judge") or {}
        for axis in ("fluency", "fidelity", "terminology", "style"):
            value = judge.get(axis)
            if isinstance(value, (int, float)):
                score += max(0.0, 4.0 - value)
        return score

    for r in results:
        r["risk"] = round(risk(r), 2)
    ranked = sorted(results, key=lambda r: r["risk"], reverse=True)
    checked = [r for r in results if not r["skipped"]]

    stem = args.bilingual.name.replace("_bilingual.md", "")
    report_path = args.bilingual.with_name(f"{stem}_check_report.md")
    with report_path.open("w", encoding="utf-8") as fh:
        fh.write(f"# 訳文点検報告: {stem}\n\n")
        fh.write(f"- 逆翻訳モデル: {args.model}"
                 f"{'（なし）' if args.no_back_translate else ''}\n")
        fh.write(f"- 判定モデル: {args.judge_model or 'なし'}\n")
        if (args.source_lang, args.target_lang) != ("en", "ja"):
            fh.write(f"- 言語: {lang_name(args.source_lang)}"
                     f"（{args.source_lang}）→"
                     f"{lang_name(args.target_lang)}"
                     f"（{args.target_lang}）\n")
        fh.write(f"- 点検チャンク: {len(checked)}件"
                 f"（原文のまま{len(results) - len(checked)}件を除く）\n")
        if checked and "chrf" in checked[0]:
            values = sorted(r["chrf"] for r in checked if "chrf" in r)
            fh.write(f"- 逆翻訳chrF: 中央値{values[len(values) // 2]:.3f}、"
                     f"最小{values[0]:.3f}\n")
        fh.write(f"- 所要時間: {time.time() - started:.0f}秒\n\n")
        fh.write("疑わしい順（riskの大きい順）に並べた。chrFの絶対値より、"
                 "相対的に低いチャンクを優先して目視確認すること。\n\n")
        for r in ranked:
            if r["skipped"]:
                continue
            fh.write(f"## chunk {r['index']} (p.{r['pages'][0]}-{r['pages'][1]})"
                     f" risk={r['risk']}\n\n")
            if "chrf" in r:
                fh.write(f"- 逆翻訳chrF: {r['chrf']} / 内容語F1: {r['word_f1']}\n")
            for warning in r["warnings"]:
                fh.write(f"- 警告: {warning}\n")
            judge = r.get("judge")
            if judge:
                if "error" in judge:
                    fh.write(f"- 判定: {judge['error']}\n")
                else:
                    fh.write(
                        "- 判定: 流暢さ{fluency} / 忠実さ{fidelity} / "
                        "訳語{terminology} / 文体{style}\n".format(
                            **{k: judge.get(k, "-") for k in
                               ("fluency", "fidelity", "terminology", "style")}
                        )
                    )
                    for issue in judge.get("issues") or []:
                        fh.write(f"  - {issue}\n")
            if not r["warnings"] and not judge:
                fh.write("- 警告なし\n")
            fh.write("\n")
    print(f"完了: {report_path}")
    if ranked and not ranked[0]["skipped"]:
        top = ranked[0]
        print(f"最も疑わしいのは chunk {top['index']} "
              f"(p.{top['pages'][0]}-{top['pages'][1]}, risk={top['risk']}) です")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
