#!/usr/bin/env python3
"""Translate an academic document with a local LLM (default: English to Japanese).

Input is a PDF, or a UTF-8 text file (.txt / .md). Text input skips
extraction, OCR and figure embedding; chunking, glossary, cache and
checking are shared with PDF input.

Design choices (LM Studio assumed):
- Standard library only, except PDF extraction.
- Extraction: PyMuPDF if installed, otherwise the `pdftotext` command.
- Translation: any OpenAI-compatible endpoint (LM Studio by default).
- Chunks are cached as JSONL, so an interrupted run resumes where it stopped.
- A tiny preflight request verifies the exact endpoint/model route first.
- Infrastructure failures stop the run instead of failing every chunk.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

PROMPT_VERSION = "2026-12-14-v2"

TEXT_SUFFIXES = {".txt", ".md", ".markdown"}


def is_text_input(path: Path) -> bool:
    return path.suffix.lower() in TEXT_SUFFIXES


def read_text_input(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise SystemExit(
            f"テキストをUTF-8として読み取れませんでした: {path}\n"
            "UTF-8で保存し直してから、もう一度お試しください。"
        )
    if not text.strip():
        raise SystemExit(f"テキストが空です: {path}")
    return text


def external_env() -> dict:
    """外部コマンド（tesseract、pdftotext）へ渡す環境。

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

# code -> (Japanese name, English name, Tesseract language code)
LANGUAGES = {
    "en": ("英語", "English", "eng"),
    "ja": ("日本語", "Japanese", "jpn"),
    "zh": ("中国語", "Chinese", "chi_sim"),
    "ko": ("韓国語", "Korean", "kor"),
    "de": ("ドイツ語", "German", "deu"),
    "fr": ("フランス語", "French", "fra"),
    "es": ("スペイン語", "Spanish", "spa"),
}


def lang_name(code: str) -> str:
    return LANGUAGES[code][0]


def lang_name_en(code: str) -> str:
    return LANGUAGES[code][1]

# Dedicated translation models each have their own documented prompt format;
# sending them a generic chat instruction either gets translated as text
# (PLaMo) or falls outside their training format. Profiles encode those
# formats. "generic" is for ordinary instruction-tuned LLMs.
PROFILE_TEMPERATURE = {
    "generic": 0.2,
    "plamo": 0.0,        # PFN examples use temperature 0
    "hy": 0.7,           # Tencent recommendation for Hy-MT 1.8B/7B
    "index": 0.0,        # IndexTeam recommends greedy decoding
    "translategemma": 0.2,
}


def resolve_profile(profile: str, model: str | None) -> str:
    if profile != "auto":
        return profile
    name = (model or "").lower()
    if "plamo" in name:
        return "plamo"
    if "hy-mt" in name or "hunyuan-mt" in name:
        return "hy"
    if "index-translate" in name or "index_translate" in name:
        return "index"
    if "translategemma" in name or "translate-gemma" in name:
        return "translategemma"
    return "generic"


@dataclass
class Paragraph:
    page: int
    text: str


@dataclass
class Chunk:
    index: int
    page_start: int
    page_end: int
    text: str
    skip_translation: bool = False


# ---------------------------------------------------------------- extraction

def extract_page_text(page) -> str:
    """Horizontal text lines only, in reading order.

    Rotated lines are dropped: publisher watermarks such as
    "Published online by Cambridge University Press" run vertically
    along the page edge and otherwise interleave into the body text.
    """
    lines: list[tuple[float, float, str]] = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            if line["dir"] != (1.0, 0.0):
                continue
            text = "".join(span["text"] for span in line["spans"])
            if text.strip():
                x0, y0 = line["bbox"][0], line["bbox"][1]
                lines.append((round(y0 / 3), x0, text))
    lines.sort(key=lambda item: (item[0], item[1]))
    return "\n".join(text for _, _, text in lines)


def load_pymupdf():
    try:
        import pymupdf
        if not hasattr(pymupdf, "open"):
            raise ImportError("pymupdfにopenがありません")
        return pymupdf
    except ImportError:
        try:
            import fitz as pymupdf  # older PyMuPDF
            return pymupdf
        except ImportError:
            return None


def ocr_pages(pdf: Path, page_numbers: list[int],
              source_lang: str = "en") -> list[str] | None:
    """OCR image-only pages with Tesseract in the source language.

    Returns a full-length page list with OCR text filled in for the
    requested pages, or None when Tesseract/PyMuPDF is unavailable.
    """
    pymupdf = load_pymupdf()
    tesseract = shutil.which("tesseract")
    if pymupdf is None or not tesseract:
        return None
    tess_lang = LANGUAGES[source_lang][2]
    try:
        listed = subprocess.run(
            [tesseract, "--list-langs"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=external_env(),
        ).stdout.split()
    except OSError:
        listed = []
    if listed and tess_lang not in listed:
        print(
            f"警告: Tesseractの{lang_name(source_lang)}データ"
            f"（{tess_lang}）がありません。英語（eng）でOCRします。"
            f"正確に読むには {tess_lang} の言語データを入れてください。",
            file=sys.stderr,
        )
        if "eng" not in listed:
            return None
        tess_lang = "eng"
    import tempfile
    pages: list[str] = []
    with pymupdf.open(pdf) as doc:
        pages = [""] * len(doc)
        with tempfile.TemporaryDirectory() as tmp:
            for page_no in page_numbers:
                pix = doc[page_no - 1].get_pixmap(dpi=300)
                image = Path(tmp) / f"page{page_no}.png"
                pix.save(image)
                result = subprocess.run(
                    [tesseract, str(image), "stdout", "-l", tess_lang,
                     "--psm", "1"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", env=external_env(),
                )
                if result.returncode == 0:
                    pages[page_no - 1] = result.stdout
                print(f"OCR p.{page_no}: "
                      f"{len(pages[page_no - 1])}文字", flush=True)
    return pages


def merge_ocr_pages(pages: list[str], page_numbers: list[int],
                    ocr: list[str]) -> list[str]:
    """Fill low-text pages from OCR, keeping embedded text elsewhere.

    A page is replaced only when OCR yields more text than the
    embedded layer, so a mixed PDF (some text pages, some scanned
    pages) keeps the better source for each page.
    """
    merged = list(pages)
    for page_no in page_numbers:
        if len(ocr[page_no - 1].strip()) > len(merged[page_no - 1].strip()):
            merged[page_no - 1] = ocr[page_no - 1]
    return merged


def extract_pages(pdf: Path) -> list[str]:
    """Return one text string per page."""
    pymupdf = load_pymupdf()
    if pymupdf is not None:
        with pymupdf.open(pdf) as doc:
            return [extract_page_text(page) for page in doc]

    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        result = subprocess.run(
            [pdftotext, "-enc", "UTF-8", str(pdf), "-"],
            check=True,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace", env=external_env(),
        )
        pages = result.stdout.split("\f")
        if pages and not pages[-1].strip():
            pages.pop()
        return pages

    raise SystemExit(
        "PDF抽出手段がありません。PyMuPDFを仮想環境へ入れるか、"
        "popplerのpdftotextを用意してください。\n"
        "例: python3 -m venv ~/venvs/pdf-translate && "
        "~/venvs/pdf-translate/bin/pip install PyMuPDF"
    )


def parse_pages(spec: str | None, total: int) -> list[int]:
    if not spec:
        return list(range(1, total + 1))
    selected: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            selected.extend(range(int(start), int(end) + 1))
        elif part:
            selected.append(int(part))
    bad = [p for p in selected if p < 1 or p > total]
    if bad:
        raise SystemExit(f"ページ指定が範囲外です: {bad}（全{total}ページ）")
    return sorted(dict.fromkeys(selected))


LIGATURES = {"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}


@dataclass
class FigureItem:
    kind: str          # "figure" / "table" / "equation"
    label: str         # "Fig. 1" / "Table 2" / "数式 p.11"
    page: int
    rect: tuple        # (x0, y0, x1, y1) in PDF points
    filename: str = ""


CAPTION_RE = re.compile(r"^(Fig\.|Figure|Table)\s*(\d+)\s*$")
MATH_FONT_RE = re.compile(r"(AdvMT|Math|CMMI|CMSY|MSAM|Symbol)", re.I)


def _page_lines(page) -> list[dict]:
    lines = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            if line["dir"] != (1.0, 0.0):
                continue
            text = "".join(s["text"] for s in line["spans"]).strip()
            if not text:
                continue
            lines.append({
                "bbox": line["bbox"], "text": text,
                "size": max(s["size"] for s in line["spans"]),
                "math": any(MATH_FONT_RE.search(s["font"])
                            for s in line["spans"]),
            })
    return lines


def _union(rects):
    x0 = min(r[0] for r in rects); y0 = min(r[1] for r in rects)
    x1 = max(r[2] for r in rects); y1 = max(r[3] for r in rects)
    return (x0, y0, x1, y1)


def detect_figure_items(pdf: Path, page_numbers: list[int]) -> list[FigureItem]:
    """Locate figures, tables and display equations for image embedding.

    Figures: vector-drawing cluster directly above the caption.
    Tables: ruled-table detection below the caption, else small-font
    lines below it. Display equations: short centred lines carrying
    math-font spans, clustered by vertical proximity.
    """
    pymupdf = load_pymupdf()
    if pymupdf is None:
        return []
    items: list[FigureItem] = []
    with pymupdf.open(pdf) as doc:
        for page_no in page_numbers:
            page = doc[page_no - 1]
            lines = _page_lines(page)
            captions = []
            for line in lines:
                m = CAPTION_RE.match(line["text"])
                if m:
                    captions.append((m.group(1), m.group(2), line))
            taken: list[tuple] = []  # rects already claimed by fig/table

            for kind_word, number, cap in captions:
                cap_y0, cap_y1 = cap["bbox"][1], cap["bbox"][3]
                if kind_word in ("Fig.", "Figure"):
                    rects = [
                        tuple(d["rect"]) for d in page.get_drawings()
                        if d["rect"].y1 <= cap_y0 + 2
                        and d["rect"].width > 2 and d["rect"].height > 2
                    ]
                    rects += [
                        tuple(r) for img in page.get_images(full=True)
                        for r in page.get_image_rects(img[0])
                        if r.y1 <= cap_y0 + 2
                    ]
                    # Keep only the cluster nearest the caption:
                    # walk upward while vertical gaps stay small.
                    rects.sort(key=lambda r: -r[3])
                    cluster, floor = [], cap_y0
                    for r in rects:
                        if floor - r[3] > 40 and cluster:
                            break
                        cluster.append(r)
                        floor = min(floor, r[1])
                    if not cluster:
                        continue
                    rect = _union(cluster)
                    # Include axis labels just outside the drawing union.
                    labels = [ln["bbox"] for ln in lines
                              if rect[1] - 14 <= ln["bbox"][1]
                              and ln["bbox"][3] <= cap_y0
                              and ln["size"] <= 9.5
                              and not CAPTION_RE.match(ln["text"])]
                    if labels:
                        rect = _union([rect] + labels)
                    kind, label = "figure", f"Fig. {number}"
                else:
                    rect = None
                    try:
                        for table in page.find_tables().tables:
                            if table.bbox[1] >= cap_y1 - 2:
                                rect = tuple(table.bbox)
                                break
                    except Exception:
                        rect = None
                    if rect is None:
                        small = [ln for ln in lines
                                 if ln["bbox"][1] >= cap_y1
                                 and ln["size"] <= 9.5]
                        small.sort(key=lambda ln: ln["bbox"][1])
                        cluster, floor = [], cap_y1
                        for ln in small:
                            if ln["bbox"][1] - floor > 24 and cluster:
                                break
                            cluster.append(ln["bbox"])
                            floor = max(floor, ln["bbox"][3])
                        if not cluster:
                            continue
                        rect = _union(cluster)
                    kind, label = "table", f"Table {number}"
                pad = 6
                rect = (max(0, rect[0] - pad), max(0, rect[1] - pad),
                        min(page.rect.width, rect[2] + pad),
                        min(page.rect.height, rect[3] + pad))
                items.append(FigureItem(kind, label, page_no, rect))
                taken.append(rect)

            # Display equations: short, indented lines with math fonts,
            # outside figure/table rects, clustered vertically.
            def inside_taken(bbox) -> bool:
                return any(bbox[0] >= r[0] - 2 and bbox[2] <= r[2] + 2
                           and bbox[1] >= r[1] - 2 and bbox[3] <= r[3] + 2
                           for r in taken)

            cands = [ln for ln in lines
                     if ln["math"] and ln["bbox"][0] > 105
                     and ln["bbox"][2] - ln["bbox"][0] < 380
                     and not inside_taken(ln["bbox"])]
            cands.sort(key=lambda ln: ln["bbox"][1])
            clusters: list[list[dict]] = []
            for ln in cands:
                if clusters and ln["bbox"][1] - max(
                        c["bbox"][3] for c in clusters[-1]) <= 28:
                    clusters[-1].append(ln)
                else:
                    clusters.append([ln])
            for cluster in clusters:
                rect = _union([ln["bbox"] for ln in cluster])
                # Widen to include an equation number at the right edge.
                numbers = [ln["bbox"] for ln in lines
                           if re.fullmatch(r"[(ð]\d+[)Þ]", ln["text"])
                           and abs(ln["bbox"][1] - rect[1]) < 30]
                if numbers:
                    rect = _union([rect] + numbers)
                pad = 6
                rect = (max(0, rect[0] - pad), max(0, rect[1] - pad),
                        min(page.rect.width, rect[2] + pad),
                        min(page.rect.height, rect[3] + pad))
                items.append(FigureItem(
                    "equation", f"数式 p.{page_no}", page_no, rect))
    items.sort(key=lambda it: (it.page, it.rect[1]))
    return items


def render_figure_items(pdf: Path, items: list[FigureItem],
                        out_dir: Path, stem: str) -> Path:
    """Render each item as a PNG under <stem>_figures/; set filenames."""
    pymupdf = load_pymupdf()
    fig_dir = out_dir / f"{stem}_figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    counters: dict[str, int] = {}
    with pymupdf.open(pdf) as doc:
        for item in items:
            counters[item.kind] = counters.get(item.kind, 0) + 1
            name = (f"{item.kind}{counters[item.kind]}"
                    f"_p{item.page}.png")
            page = doc[item.page - 1]
            pix = page.get_pixmap(
                clip=pymupdf.Rect(*item.rect), dpi=200)
            pix.save(fig_dir / name)
            item.filename = f"{stem}_figures/{name}"
    return fig_dir


# Math symbol fonts (e.g. AdvMT_SY in Cambridge PDFs) extract as
# unrelated Latin-1 characters: ð is "(", Þ is ")", ¼ is "=", þ is "+".
MATH_SYMBOLS = {"ð": "(", "Þ": ")", "¼": "=", "þ": "+"}


def clean_page(text: str) -> str:
    for src, dst in LIGATURES.items():
        text = text.replace(src, dst)
    for src, dst in MATH_SYMBOLS.items():
        text = text.replace(src, dst)
    text = unicodedata.normalize("NFKC", text)
    # Join words hyphenated across a line break: "learn-\ning" -> "learning".
    text = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", text)
    # Drop page furniture: DOI lines, download stamps, bare page numbers.
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"https?://doi\.org/\S+", stripped):
            continue
        if re.match(r"(?i)^downloaded from\b", stripped):
            continue
        if re.fullmatch(r"\d{1,4}", stripped):
            continue
        kept.append(line)
    return "\n".join(kept)


def repeated_edge_lines(pages: list[str]) -> set[str]:
    """Short first/last lines repeated on most pages: headers and footers."""
    if len(pages) < 4:
        return set()
    counts: dict[str, int] = {}
    for page in pages:
        lines = [ln.strip() for ln in page.splitlines() if ln.strip()]
        for line in set(lines[:2] + lines[-2:]):
            if len(line) <= 90:
                counts[line] = counts.get(line, 0) + 1
    threshold = max(3, int(len(pages) * 0.6))
    return {line for line, n in counts.items() if n >= threshold}


def heading_like(line: str) -> bool:
    if len(line) > 80 or line.endswith((".", ",", ";", ":")):
        return False
    if re.match(r"^\d+(\.\d+)*\.?\s+[A-Z]", line):  # "2.1 Method"
        return True
    words = line.split()
    if not words or len(words) > 10:
        return False
    capitalised = sum(1 for w in words if w[:1].isupper())
    return capitalised >= max(1, len(words) - 2)


def to_paragraphs(pages: list[str], page_numbers: list[int]) -> list[Paragraph]:
    drop = repeated_edge_lines(pages)
    paragraphs: list[Paragraph] = []
    for page_no in page_numbers:
        text = clean_page(pages[page_no - 1])
        kept_lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped in drop:
                continue
            if re.fullmatch(r"\d{1,4}", stripped):  # lone page number
                continue
            kept_lines.append(line.rstrip())

        # Typical wrapped-line length, used to spot a paragraph's short
        # final line when the extractor emitted no blank lines.
        lengths = sorted(
            len(ln.strip()) for ln in kept_lines if len(ln.strip()) > 20
        )
        median = lengths[len(lengths) // 2] if lengths else 0

        blocks: list[list[str]] = []
        current: list[str] = []
        for line in kept_lines:
            stripped = line.strip()
            if not stripped:
                if current:
                    blocks.append(current)
                    current = []
                continue
            if current:
                prev = current[-1].strip()
                prev_ends_sentence = bool(re.search(r"[.!?][\"')\]]*$", prev))
                short_final_line = median and len(prev) < median * 0.72
                if len(current) == 1 and heading_like(prev) and not heading_like(stripped):
                    # A lone heading/title line is its own paragraph.
                    blocks.append(current)
                    current = []
                elif heading_like(stripped) and (
                    prev_ends_sentence or heading_like(prev)
                ):
                    blocks.append(current)
                    current = []
                elif (
                    prev_ends_sentence
                    and short_final_line
                    and re.match(r"^[A-Z0-9\"“(\[]", stripped)
                ):
                    blocks.append(current)
                    current = []
            current.append(line)
        if current:
            blocks.append(current)

        for block in blocks:
            # Single newlines inside a paragraph are line wraps, not breaks.
            joined = re.sub(r"\s*\n\s*", " ", "\n".join(block)).strip()
            joined = re.sub(r" {2,}", " ", joined)
            if joined:
                paragraphs.append(Paragraph(page=page_no, text=joined))
    return paragraphs


# ------------------------------------------------------------------ chunking

REFERENCE_HEADING = re.compile(
    r"^(references|bibliography|literature cited|参考文献|参考資料|참고문헌|literaturverzeichnis|bibliographie|bibliografía)\b", re.IGNORECASE
)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(\[])")


def split_long(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    pieces, current = [], ""
    for sentence in SENTENCE_SPLIT.split(text):
        if current and len(current) + 1 + len(sentence) > limit:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
        while len(current) > limit:  # pathological: no sentence breaks
            pieces.append(current[:limit])
            current = current[limit:]
    if current:
        pieces.append(current)
    return pieces


def make_chunks(
    paragraphs: list[Paragraph], limit: int, skip_references: bool
) -> list[Chunk]:
    chunks: list[Chunk] = []
    buffer: list[Paragraph] = []
    in_references = False
    # A book's table of contents also contains a short "References" (or
    # "Bibliography") entry near the front. Treating that first match as
    # the start of the reference list would leave the whole body
    # untranslated (a book whose table of contents contains "References").
    # Only the last such heading starts the reference list; for a paper
    # with a single References heading this changes nothing.
    reference_heading_at = [
        i for i, para in enumerate(paragraphs)
        if REFERENCE_HEADING.match(para.text) and len(para.text) < 60
    ]
    last_reference_heading = (
        reference_heading_at[-1] if reference_heading_at else None
    )

    def flush() -> None:
        if not buffer:
            return
        chunks.append(
            Chunk(
                index=len(chunks) + 1,
                page_start=buffer[0].page,
                page_end=buffer[-1].page,
                text="\n\n".join(p.text for p in buffer),
                skip_translation=in_references and skip_references,
            )
        )
        buffer.clear()

    for i, para in enumerate(paragraphs):
        if i == last_reference_heading:
            flush()
            in_references = True
        for piece in split_long(para.text, limit):
            piece_para = Paragraph(page=para.page, text=piece)
            size = sum(len(p.text) + 2 for p in buffer)
            if buffer and size + len(piece) > limit:
                flush()
            buffer.append(piece_para)
    flush()
    return chunks


# ------------------------------------------------------------------ glossary

def load_glossary(path: Path | None) -> list[tuple[str, str]]:
    if not path:
        return []
    if not path.is_file():
        raise SystemExit(
            f"訳語集が見つかりません: {path}\n"
            "訳語集なしで訳す場合は --glossary を付けないでください。"
            "見本は glossary.example.tsv です。"
        )
    pairs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = re.split(r"\t|=>|=", line, maxsplit=1)
        if len(parts) == 2:
            pairs.append((parts[0].strip(), parts[1].strip()))
    return pairs


def relevant_glossary(
    pairs: list[tuple[str, str]], text: str
) -> list[tuple[str, str]]:
    lowered = text.lower()
    return [(en, ja) for en, ja in pairs if en.lower() in lowered]


# ----------------------------------------------------------------------- LLM

class InfrastructureError(RuntimeError):
    pass


def chat(
    base_url: str,
    api_key: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    timeout: int,
    max_tokens: int | None = None,
    top_p: float | None = None,
    stop: list[str] | None = None,
) -> str:
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": user})
    payload: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens:
        payload["max_tokens"] = max_tokens
    if top_p is not None:
        payload["top_p"] = top_p
    if stop:
        payload["stop"] = stop
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:500]
        raise InfrastructureError(f"HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise InfrastructureError(f"接続失敗: {exc}") from exc

    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise InfrastructureError(f"予期しない応答形式: {str(data)[:500]}") from exc
    return clean_translation(content or "")


def clean_translation(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = text.replace("<|plamo:tag|>", "").replace("<|plamo:bos|>", "")
    text = text.strip()
    fence = re.fullmatch(r"```(?:markdown|md)?\n(.*)\n```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    return text


def build_request(
    args: argparse.Namespace,
    text: str,
    terms: list[tuple[str, str]],
    prev_source: str,
    prev_translation: str,
    feedback: str = "",
) -> tuple[str, str, dict]:
    """Return (system, user, extra chat kwargs) for the selected profile."""
    profile = args.profile
    if profile == "plamo":
        # PFN: settings go in a [plamo-translate] system message when the
        # client cannot pass chat_template_kwargs (LM Studio included).
        lines = [
            "[plamo-translate]",
            f"target_lang={args.target_lang}",
            f"source_lang={args.source_lang}",
        ]
        if args.target_lang == "ja":
            form = "plain" if args.style == "dearu" else "polite"
            lines.append(f"form={form}")
        lines += [f"glossary={en} => {ja}" for en, ja in terms]
        system = "\n".join(lines)
        if prev_source:
            system += "\n---\n" + prev_source[-500:]
        return system, text, {"stop": ["<|plamo:tag|>", "<|plamo:bos|>"]}

    if profile == "hy":
        # Tencent: no system prompt; use the documented templates verbatim.
        if terms:
            refs = "\n".join(f"{en} translates to {ja}" for en, ja in terms)
            user = (
                "Reference the following translations:\n"
                f"{refs}\n"
                f"Translate the following text into "
                f"{lang_name_en(args.target_lang)}. Note that you "
                "must ONLY output the translated result without any "
                f"additional explanation:\n\n{text}"
            )
        else:
            if args.target_lang == "ja":
                style = (
                    "academic Japanese in plain form (dearu style), "
                    "preserving numbers, citations, and paragraph structure"
                    if args.style == "dearu"
                    else "academic Japanese in polite form (desu/masu "
                    "style), preserving numbers, citations, and paragraph "
                    "structure"
                )
            else:
                style = (
                    f"formal academic {lang_name_en(args.target_lang)}, "
                    "preserving numbers, citations, and paragraph structure"
                )
            user = (
                f"Please translate the following text into "
                f"{lang_name_en(args.target_lang)}. Note "
                "that the translation style must strictly conform to "
                f"[{style}]:\n\n{text}"
            )
        return "", user, {"top_p": 0.6}

    if profile == "index":
        # IndexTeam instTrans canonical format (Chinese prompt).
        hard = (
            "保留所有数字、单位、统计符号、公式、图表编号和引用"
            "（作者名与年份）原文不变；保留段落结构"
        )
        if terms:
            pairs = ", ".join(f"{en}:{ja}" for en, ja in terms)
            hard = f"术语强制对齐：{pairs}；" + hard
        if feedback:
            hard += f"；修正以下问题：{feedback}"
        if args.target_lang == "ja":
            style = ("日语常体（である调）" if args.style == "dearu"
                     else "日语敬体（です・ます调）")
        else:
            style = f"{lang_name_en(args.target_lang)}的正式学术文体"
        user = (
            f"请将以下{lang_name_en(args.source_lang)}学术论文翻译成"
            f"{lang_name_en(args.target_lang)}，并且严格遵循所有约束要求。\n"
            f"【源文】 {text}\n"
            "【约束要求】\n"
            f"1. 【硬性要求】{hard}\n"
            f"2. 【注意】文体为学术论文的{style}；术语在全文中保持一致\n"
            "只输出译文，不要任何解释。"
        )
        return "", user, {}

    if profile == "translategemma":
        # Google's fixed template. Glossary/context are not part of the
        # documented format, so they are not sent.
        src_en = lang_name_en(args.source_lang)
        tgt_en = lang_name_en(args.target_lang)
        user = (
            f"You are a professional {src_en} ({args.source_lang}) to "
            f"{tgt_en} ({args.target_lang}) "
            "translator. Your goal is to accurately convey the meaning and "
            f"nuances of the original {src_en} text while adhering to "
            f"{tgt_en} grammar, vocabulary, and cultural sensitivities.\n"
            f"Produce only the {tgt_en} translation, without any additional "
            "explanations or commentary. Please translate the following "
            f"{src_en} text into {tgt_en}:\n\n\n{text}"
        )
        return "", user, {}

    # generic instruction-tuned LLM
    if args.source_lang == "en" and args.target_lang == "ja":
        style = "である調" if args.style == "dearu" else "です・ます調"
        system = SYSTEM_TEMPLATE.format(style=style)
    else:
        style_line = (
            "- 文体は" + ("である調" if args.style == "dearu"
                          else "です・ます調") + "。\n"
            if args.target_lang == "ja" else
            f"- 文体は{lang_name(args.target_lang)}の学術的な文体とする。\n"
        )
        system = GENERIC_SYSTEM_TEMPLATE.format(
            source=lang_name(args.source_lang),
            target=lang_name(args.target_lang),
            style_line=style_line,
        )
    parts = []
    if terms:
        parts.append(
            "訳語集（この訳語を使うこと）:\n"
            + "\n".join(f"- {en} = {ja}" for en, ja in terms)
        )
    if prev_source:
        parts.append(
            "文脈（翻訳しない）:\n"
            f"[前段落・原文] {prev_source[-500:]}\n"
            f"[前段落・訳文] {prev_translation[-500:]}"
        )
    if feedback:
        parts.append(f"前回の訳文への指摘（必ず直すこと）: {feedback}")
    parts.append("翻訳対象:\n" + text)
    return system, "\n\n".join(parts), {}


def preflight(args: argparse.Namespace) -> None:
    # A tiny translation through the exact profile/endpoint/model route.
    system, user, extra = build_request(args, "Hello.", [], "", "")
    reply = chat(
        args.base_url, args.api_key, args.model, system, user,
        temperature=args.temperature, timeout=min(args.timeout, 180),
        max_tokens=32, **extra,
    )
    if not reply:
        raise InfrastructureError("事前確認で空の応答が返りました")


SYSTEM_TEMPLATE = """あなたは学術論文の英日翻訳者である。入力された英文を、省略も要約もせず、段落構成を保ったまま日本語へ翻訳すること。

規則:
- 文体は{style}。
- 見出し、段落の区切り、箇条書きの構造を保つ。見出しはMarkdownの見出し記号を付けず、原文の見出し行に対応する日本語の行として訳す。
- 数値、単位、統計記号（p値、標準偏差、効果量など）、数式、図表番号、引用（著者名と年）は原文どおり保持する。著者名はローマ字のまま残す。
- 専門用語は訳語集が与えられた場合はそれに従い、論文全体で一貫させる。定訳が定まらない用語は、初出で日本語訳の後に括弧で英語を添える。
- 原文にない説明、注釈、前置き、訳者注を加えない。翻訳文だけを出力する。
- 判読できない箇所や表・数式の崩れは推測で補わず、その部分を原文のまま残す。
- 「文脈」として与えられた前段落は訳語と指示対象の確認用であり、翻訳対象に含めない。"""

GENERIC_SYSTEM_TEMPLATE = """あなたは学術論文の翻訳者である。入力された{source}の文章を、省略も要約もせず、段落構成を保ったまま{target}へ翻訳すること。

規則:
{style_line}- 見出し、段落の区切り、箇条書きの構造を保つ。見出しはMarkdownの見出し記号を付けず、原文の見出し行に対応する{target}の行として訳す。
- 数値、単位、統計記号（p値、標準偏差、効果量など）、数式、図表番号、引用（著者名と年）は原文どおり保持する。著者名は原文の表記のまま残す。
- 専門用語は訳語集が与えられた場合はそれに従い、論文全体で一貫させる。定訳が定まらない用語は、初出で訳語の後に括弧で原文の用語を添える。
- 原文にない説明、注釈、前置き、訳者注を加えない。翻訳文だけを出力する。
- 判読できない箇所や表・数式の崩れは推測で補わず、その部分を原文のまま残す。
- 「文脈」として与えられた前段落は訳語と指示対象の確認用であり、翻訳対象に含めない。"""


def translate_chunk(
    args: argparse.Namespace,
    chunk: Chunk,
    glossary: list[tuple[str, str]],
    prev_source: str,
    prev_translation: str,
    feedback: str = "",
) -> str:
    terms = relevant_glossary(glossary, chunk.text)
    system, user, extra = build_request(
        args, chunk.text, terms, prev_source, prev_translation, feedback
    )
    return chat(
        args.base_url, args.api_key, args.model, system, user,
        args.temperature, args.timeout, **extra,
    )


# ---------------------------------------------------------------- validation

NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def validate(source: str, translation: str,
             source_lang: str = "en", target_lang: str = "ja") -> list[str]:
    warnings = []
    if not translation.strip():
        return ["訳文が空"]
    ratio = len(translation) / max(len(source), 1)
    # Expected character-count ratio depends on the language pair:
    # Japanese/Chinese translations are much shorter than English,
    # English translations of Japanese are much longer.
    if target_lang in ("ja", "zh", "ko"):
        low, high = 0.22, 1.15
    elif source_lang in ("ja", "zh", "ko"):
        low, high = 0.8, 4.0
    else:
        low, high = 0.5, 2.0
    if ratio < low:
        warnings.append(f"訳文が短すぎる可能性（文字数比 {ratio:.2f}）")
    if ratio > high:
        warnings.append(f"訳文が長すぎる可能性（文字数比 {ratio:.2f}）")
    source_numbers = {n.replace(",", "") for n in NUMBER_RE.findall(source)}
    translated_numbers = {
        n.replace(",", "") for n in NUMBER_RE.findall(translation)
    }
    missing = sorted(source_numbers - translated_numbers)
    # Section numbers and the like may legitimately change form; only report.
    if missing:
        warnings.append("訳文に見当たらない数値: " + ", ".join(missing[:12]))
    if target_lang != "en" and source_lang == "en":
        english_words = len(re.findall(r"[A-Za-z]{4,}", translation))
        if english_words > max(12, len(source.split()) * 0.25):
            warnings.append(
                f"英語の残存が多い可能性（英単語 {english_words}語）")
    return warnings


# --------------------------------------------------------------------- cache

def cache_key(args: argparse.Namespace, glossary_hash: str, text: str) -> str:
    parts = [PROMPT_VERSION, args.model, args.profile, args.style,
             glossary_hash, text]
    # The default en->ja key is unchanged so existing caches stay valid;
    # any other language pair gets its own key space.
    if (args.source_lang, args.target_lang) != ("en", "ja"):
        parts = [args.source_lang, args.target_lang] + parts
    raw = "\0".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_cache(path: Path) -> dict[str, dict]:
    cache = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                cache[record["key"]] = record
    return cache


# ---------------------------------------------------------------------- main

def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        description="論文などの文書（PDF・テキスト）をローカルLLMで翻訳する"
                    "（既定: 英語→日本語）"
    )
    parser.add_argument("input", type=Path,
                        help="入力ファイル（PDF、またはUTF-8の.txt／.md）")
    parser.add_argument("--out-dir", type=Path, help="既定: 入力と同じフォルダ")
    parser.add_argument(
        "--base-url", default="http://127.0.0.1:1234/v1",
        help="OpenAI互換エンドポイント（既定: LM Studio）",
    )
    parser.add_argument("--model", help="LM Studioで読み込み中のモデル名")
    parser.add_argument(
        "--profile",
        choices=["auto", "generic", "plamo", "hy", "index",
                 "translategemma"],
        default="auto",
        help="モデルの指示形式。autoはモデル名から判定する",
    )
    parser.add_argument(
        "--api-key", default=os.environ.get("LMSTUDIO_API_KEY", "lm-studio"),
        help="通常は不要。環境変数LMSTUDIO_API_KEYでも可",
    )
    parser.add_argument("--chunk-chars", type=int, default=3000,
                        help="1回に訳す原文の文字数上限（既定3000）")
    parser.add_argument("--pages", help="対象ページ。例: 1-3,5")
    parser.add_argument("--limit-chunks", type=int,
                        help="試行用に先頭Nチャンクだけ訳す")
    parser.add_argument("--extract-only", action="store_true",
                        help="抽出と分割だけ行い、翻訳しない")
    parser.add_argument("--glossary", type=Path,
                        help="訳語集TSV（原文の用語<TAB>訳語、1行1件）")
    parser.add_argument("--style", choices=["dearu", "desumasu"],
                        default="dearu",
                        help="訳文が日本語のときの文体")
    parser.add_argument("--source-lang", choices=sorted(LANGUAGES),
                        default="en", help="原文の言語（既定 en）")
    parser.add_argument("--target-lang", choices=sorted(LANGUAGES),
                        default="ja", help="訳文の言語（既定 ja）")
    parser.add_argument(
        "--temperature", type=float, default=None,
        help="省略時はプロファイルごとの推奨値を使う",
    )
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--keep-references", action="store_true",
                        help="参考文献も翻訳する（既定は原文のまま残す）")
    parser.add_argument("--no-bilingual", action="store_true",
                        help="対訳Markdownを作らない")
    parser.add_argument("--no-figures", action="store_true",
                        help="図表・数式を画像として埋め込まない")
    parser.add_argument("--no-ocr", action="store_true",
                        help="画像PDFでもOCRしない（既定はTesseractでOCR）")
    parser.add_argument("--skip-preflight", action="store_true")
    parser.add_argument("--force", action="store_true",
                        help="キャッシュを使わず訳し直す")
    args = parser.parse_args()
    if args.source_lang == args.target_lang:
        raise SystemExit("原文の言語と訳文の言語が同じです。")

    args.pdf = args.input  # 以下の処理は入力の種類によらず共通
    text_input = is_text_input(args.pdf)
    if not args.pdf.is_file():
        raise SystemExit(f"入力ファイルが見つかりません: {args.pdf}")
    if not args.extract_only and not args.model:
        raise SystemExit("--model で読み込み中のモデル名を指定してください")
    if args.glossary and not args.glossary.is_file():
        raise SystemExit(
            f"訳語集が見つかりません: {args.glossary}\n"
            "訳語集なしで訳す場合は --glossary を付けないでください。"
            "見本は glossary.example.tsv です。"
        )
    args.profile = resolve_profile(args.profile, args.model)
    if args.temperature is None:
        args.temperature = PROFILE_TEMPERATURE[args.profile]
    if args.profile == "translategemma" and args.chunk_chars > 3000:
        print(
            "警告: TranslateGemmaの入力上限は約2Kトークンです。"
            "--chunk-chars 2000以下を推奨します。",
            file=sys.stderr,
        )

    out_dir = args.out_dir or args.pdf.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.pdf.stem

    if text_input:
        # テキストは1頁として扱い、抽出・OCR・図表埋め込みを通さない。
        pages = [read_text_input(args.pdf)]
        page_numbers = [1]
        avg_chars = float(len(pages[0]))
    else:
        pages = extract_pages(args.pdf)
        page_numbers = parse_pages(args.pages, len(pages))
        avg_chars = (sum(len(pages[p - 1]) for p in page_numbers)
                     / len(page_numbers))
    # OCR only the pages whose embedded text is nearly empty, so a
    # mixed PDF keeps its text layer where it has one.
    low_pages = [p for p in page_numbers if len(pages[p - 1].strip()) < 100]
    if low_pages and not args.no_ocr and not text_input:
        print(
            f"文字の少ない頁が{len(low_pages)}頁あります"
            f"（{', '.join(str(p) for p in low_pages)}）。"
            "画像頁とみて、その頁だけTesseractでOCRします。",
            file=sys.stderr,
        )
        ocr = ocr_pages(args.pdf, low_pages, args.source_lang)
        if ocr is not None:
            pages = merge_ocr_pages(pages, low_pages, ocr)
            avg_chars = (sum(len(pages[p - 1]) for p in page_numbers)
                         / len(page_numbers))
    if avg_chars < 100 and not text_input:
        raise SystemExit(
            f"1ページ平均{avg_chars:.0f}文字しか抽出できませんでした。"
            "画像PDFの可能性があり、OCRが先に必要です。"
            "Tesseractが使えるかご確認ください"
            "。"
        )

    paragraphs = to_paragraphs(pages, page_numbers)
    chunks = make_chunks(paragraphs, args.chunk_chars,
                         skip_references=not args.keep_references)
    if not chunks:
        raise SystemExit(
            "翻訳対象の文章を抽出できませんでした。"
            "抽出原文をご確認ください。"
        )
    if args.limit_chunks:
        chunks = chunks[: args.limit_chunks]

    figure_items: list[FigureItem] = []
    items_by_chunk: dict[int, list[FigureItem]] = {}
    if not args.no_figures and not text_input:
        figure_items = detect_figure_items(args.pdf, page_numbers)
        if figure_items:
            render_figure_items(args.pdf, figure_items, out_dir, stem)
            for item in figure_items:
                for chunk in chunks:
                    if chunk.page_start <= item.page <= chunk.page_end:
                        items_by_chunk.setdefault(
                            chunk.index, []).append(item)
                        break
            kinds = {}
            for item in figure_items:
                kinds[item.kind] = kinds.get(item.kind, 0) + 1
            print("図表・数式の画像: " + "、".join(
                f"{k} {v}件" for k, v in sorted(kinds.items()))
                + f" -> {out_dir / (stem + '_figures')}")

    def embeds(chunk_index: int) -> str:
        return "".join(
            f"![{item.label} (p.{item.page})]({item.filename})\n\n"
            for item in items_by_chunk.get(chunk_index, [])
        )

    source_path = out_dir / f"{stem}_source.md"
    with source_path.open("w", encoding="utf-8") as fh:
        fh.write(f"# {stem}（{'原文' if text_input else '抽出原文'}）\n\n")
        for chunk in chunks:
            fh.write(
                f"<!-- chunk {chunk.index} / p.{chunk.page_start}"
                f"-{chunk.page_end} -->\n\n{chunk.text}\n\n"
                + embeds(chunk.index)
            )
    total_chars = sum(len(c.text) for c in chunks)
    if text_input:
        print(f"入力: テキスト、{len(chunks)}チャンク、"
              f"{'英文' if args.source_lang == 'en' else '原文'}"
              f"{total_chars:,}文字 -> {source_path}")
    else:
        print(f"抽出: {len(page_numbers)}ページ、{len(chunks)}チャンク、"
              f"{'英文' if args.source_lang == 'en' else '原文'}"
              f"{total_chars:,}文字 -> {source_path}")
    if args.extract_only:
        print("抽出のみで終了します。原文の読み順と欠落をご確認ください。")
        return 0

    glossary = load_glossary(args.glossary)
    glossary_hash = hashlib.sha256(
        json.dumps(glossary, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:12]

    if not args.skip_preflight:
        try:
            preflight(args)
        except InfrastructureError as exc:
            raise SystemExit(
                f"事前確認に失敗しました。モデルが読み込まれているか、"
                f"エンドポイントとモデル名が合っているかご確認ください。\n{exc}"
            )
        print(f"事前確認OK: {args.base_url} / {args.model} "
              f"(profile={args.profile}, temperature={args.temperature})")

    cache_path = out_dir / f".{stem}_translate_cache.jsonl"
    cache = {} if args.force else load_cache(cache_path)
    results: dict[int, dict] = {}
    prev_source = prev_translation = ""
    started = time.time()

    with cache_path.open("a", encoding="utf-8") as cache_fh:
        for chunk in chunks:
            if chunk.skip_translation:
                results[chunk.index] = {
                    "translation": chunk.text, "warnings": [],
                    "note": "参考文献のため原文のまま",
                }
                continue
            key = cache_key(args, glossary_hash, chunk.text)
            if key in cache:
                record = cache[key]
                results[chunk.index] = record
                prev_source, prev_translation = chunk.text, record["translation"]
                print(f"[{chunk.index}/{len(chunks)}] キャッシュ使用 "
                      f"(p.{chunk.page_start}-{chunk.page_end})")
                continue

            feedback = ""
            translation, warnings = "", []
            # PLaMo/TranslateGemma have no feedback slot and run near
            # deterministically, so a retry would repeat the same output.
            attempts = 1 if args.profile in ("plamo", "translategemma") else 2
            for attempt in range(attempts):
                try:
                    translation = translate_chunk(
                        args, chunk, glossary,
                        prev_source, prev_translation, feedback,
                    )
                except InfrastructureError as exc:
                    raise SystemExit(
                        f"チャンク{chunk.index}で基盤側の失敗のため停止します。"
                        f"完了分はキャッシュに保存済みで、再実行で続きから"
                        f"再開できます。\n{exc}"
                    )
                warnings = validate(chunk.text, translation,
                                    args.source_lang, args.target_lang)
                if not warnings:
                    break
                feedback = "；".join(warnings)
                print(f"[{chunk.index}/{len(chunks)}] 点検警告: {feedback}"
                      + ("（再試行します）" if attempt + 1 < attempts else ""))
            record = {
                "key": key, "chunk": chunk.index,
                "pages": [chunk.page_start, chunk.page_end],
                "translation": translation, "warnings": warnings,
                "model": args.model,
            }
            cache_fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            cache_fh.flush()
            results[chunk.index] = record
            prev_source, prev_translation = chunk.text, translation
            elapsed = time.time() - started
            print(f"[{chunk.index}/{len(chunks)}] 完了 "
                  f"(p.{chunk.page_start}-{chunk.page_end}, "
                  f"経過{elapsed:.0f}秒)")

    ja_path = out_dir / f"{stem}_{args.target_lang}.md"
    with ja_path.open("w", encoding="utf-8") as fh:
        fh.write(f"# {stem}（{lang_name(args.target_lang)}訳）\n\n")
        fh.write(f"<!-- model: {args.model} / prompt: {PROMPT_VERSION} -->\n\n")
        last_page = None
        for chunk in chunks:
            if not text_input and chunk.page_start != last_page:
                fh.write(f"<!-- p.{chunk.page_start} -->\n\n")
                last_page = chunk.page_start
            fh.write(results[chunk.index]["translation"].strip() + "\n\n")
            fh.write(embeds(chunk.index))

    if not args.no_bilingual:
        bilingual_path = out_dir / f"{stem}_bilingual.md"
        with bilingual_path.open("w", encoding="utf-8") as fh:
            fh.write(f"# {stem}（対訳）\n\n")
            for chunk in chunks:
                if text_input:
                    fh.write(f"## chunk {chunk.index}\n\n")
                else:
                    fh.write(f"## chunk {chunk.index} "
                             f"(p.{chunk.page_start}-{chunk.page_end})\n\n")
                fh.write("### 原文\n\n" + chunk.text + "\n\n")
                fh.write("### 訳文\n\n"
                         + results[chunk.index]["translation"].strip() + "\n\n")
                fh.write(embeds(chunk.index))
                warnings = results[chunk.index].get("warnings") or []
                if warnings:
                    fh.write("> 要確認: " + "；".join(warnings) + "\n\n")

    report_path = out_dir / f"{stem}_translate_report.md"
    warned = [c for c in chunks if results[c.index].get("warnings")]
    with report_path.open("w", encoding="utf-8") as fh:
        fh.write(f"# 翻訳報告: {stem}\n\n")
        fh.write(f"- モデル: {args.model}\n- エンドポイント: {args.base_url}\n")
        if (args.source_lang, args.target_lang) != ("en", "ja"):
            fh.write(f"- 言語: {lang_name(args.source_lang)}"
                     f"（{args.source_lang}）→"
                     f"{lang_name(args.target_lang)}"
                     f"（{args.target_lang}）\n")
        fh.write(f"- プロファイル: {args.profile} / "
                 f"temperature: {args.temperature}\n")
        fh.write(f"- チャンク: {len(chunks)}件（警告 {len(warned)}件）\n")
        fh.write(f"- 所要時間: {time.time() - started:.0f}秒\n\n")
        fh.write("## 要確認チャンク\n\n")
        if warned:
            for chunk in warned:
                fh.write(f"- chunk {chunk.index} "
                         f"(p.{chunk.page_start}-{chunk.page_end}): "
                         + "；".join(results[chunk.index]["warnings"]) + "\n")
        else:
            fh.write("なし\n")
        if text_input:
            fh.write("\n## 注意\n\n段落の区切りは空行で判定しています。"
                     "対訳ファイルと原文でご確認ください。\n")
        else:
            fh.write("\n## 注意\n\n表・数式・図のキャプションは抽出時点で崩れている"
                     "場合があります。対訳ファイルと原PDFでご確認ください。\n")

    print(f"完了: {ja_path}")
    print(f"報告: {report_path}（警告{len(warned)}件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
