#!/usr/bin/env python3
"""宅訳 Windows／Linux版（およびmacOSでの試行用）の起動画面。

Gyoseki方式：ローカルWeb画面を単体実行ファイルにし、翻訳の実体
（pipeline.py 一式とPyMuPDF）を同梱する。起動するとブラウザで画面が開き、
次に押すボタンを1つだけ示す。初回セットアップ（LM Studio画面なし版
llmsterと翻訳モデルの取得、動作確認）も画面内で行う。

入力はPDFとテキスト（貼り付け、または.txt／.mdファイル）の両方を受ける。
出力先は入力と同じフォルダではなく、作業フォルダの下の入力名ごとの
フォルダである（ブラウザへ落としたファイルの元の場所は分からないため）。
完了画面の「出力フォルダを開く」で開ける。テキストの訳文は画面にも
表示し、コピーできる。

隠しモード（単体実行ファイルが子スクリプトを実行するため）:
  --run-pipeline / --run-translate / --run-check
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import platform
import secrets
import shutil
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "0.4.1"
MODEL = "plamo-3-translate-8b"
MODEL_SPEC = "https://huggingface.co/pfnet/plamo-3-translate-8b-GGUF@Q4_K_M"
BASE_URL = "http://127.0.0.1:1234/v1"
LANGUAGES = [
    ("en", "英語"), ("ja", "日本語"), ("zh", "中国語"), ("ko", "韓国語"),
    ("de", "ドイツ語"), ("fr", "フランス語"), ("es", "スペイン語"),
]
DEFAULT_SETTINGS = {
    "source_lang": "en",
    "target_lang": "ja",
    "style": "dearu",
    "judge": False,
    "glossary": False,
    "translate_model": MODEL,
    "judge_model": "openai/gpt-oss-20b",
    "output_base": "",  # 空なら作業フォルダ下 output/
    "check_updates": True,       # 起動時に新しい版を確認する
    "skipped_update_version": "",  # 知らせない版
}
RELEASES_API = ("https://api.github.com/repos/"
                "ihsorihemuk52967828/taku-yaku/releases/latest")
RELEASES_PAGE = "https://github.com/ihsorihemuk52967828/taku-yaku/releases"
IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


def bundle_dir() -> Path:
    """同梱ファイル（pipeline.py等）のある場所。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    override = os.environ.get("TAKU_YAKU_HOME")
    if override:
        return Path(override).expanduser()
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "TakuYaku"
    if IS_MAC:
        return Path.home() / "Library" / "Application Support" / "TakuYaku"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "TakuYaku"


def find_lms() -> str | None:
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
    return None


def server_models(timeout: float = 2.0) -> list[str] | None:
    """ローカルサーバーが応答すれば読み込み済みモデル名の一覧、なければNone。"""
    try:
        with urllib.request.urlopen(BASE_URL + "/models", timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return [str(item.get("id", "")) for item in payload.get("data", [])]


def model_downloaded(lms: str | None) -> bool:
    if not lms:
        return False
    try:
        result = subprocess.run(
            [lms, "ls"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            env=child_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return MODEL in (result.stdout + result.stderr).lower()


def total_memory_gb() -> float:
    try:
        if IS_WINDOWS:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined]
            return status.ullTotalPhys / 1024 ** 3
        if IS_MAC:
            out = subprocess.run(
                ["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=10,
            )
            return int(out.stdout.strip() or 0) / 1024 ** 3
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) / 1024 ** 2
    except (OSError, ValueError, AttributeError):
        pass
    return 0.0


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if IS_WINDOWS:
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif IS_MAC:
        subprocess.Popen(["open", str(path)], env=child_env())
    else:
        subprocess.Popen(["xdg-open", str(path)], env=child_env())


def child_env() -> dict:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # PyInstallerが同梱物への道筋をLD_LIBRARY_PATH等へ入れるため、
    # システムのcurl等が同梱の古いOpenSSLを拾って動かなくなる
    # （2026-12-23、debianarmのllmster導入で確認）。子プロセスへは
    # 起動前の値に戻して渡す。宅訳自身の子プロセスは、起動時に
    # PyInstallerが改めて設定する。
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = env.pop(var + "_ORIG", None)
        if orig:
            env[var] = orig
        elif getattr(sys, "frozen", False):
            env.pop(var, None)
    if not IS_WINDOWS:
        # Debianでは ldconfig が /usr/sbin にあり、通常利用者のPATHに
        # 入っていない。llmsterの導入スクリプトがそれを要求する
        # （2026-12-23、debianarmで確認）。
        parts = env.get("PATH", "").split(os.pathsep)
        for extra in ("/usr/sbin", "/sbin", "/usr/local/bin"):
            if extra not in parts:
                parts.append(extra)
        env["PATH"] = os.pathsep.join(parts)
    return env


def https_context() -> ssl.SSLContext:
    # 配布物のPythonには証明書の一覧が入っておらず、Windowsでは
    # 公式サイトの証明書を確認できない（2026-12-23、Windows ARM64で
    # CERTIFICATE_VERIFY_FAILEDを確認）。同梱したcertifiの一覧を使う。
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _version_parts(version: str) -> list[int]:
    result = []
    for piece in str(version).strip().lstrip("vV").split("."):
        digits = ""
        for ch in piece:
            if not ch.isdigit():
                break
            digits += ch
        result.append(int(digits) if digits else 0)
    return result


def is_newer_version(candidate: str, current: str) -> bool:
    a, b = _version_parts(candidate), _version_parts(current)
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else 0
        y = b[i] if i < len(b) else 0
        if x != y:
            return x > y
    return False


def fetch_latest_release(timeout: float = 10) -> tuple[str, str] | None:
    """GitHub Releases の最新版 (版, 配布ページURL)。失敗したら None。

    送るのは版の問い合わせだけで、文書は送らない。
    """
    request = urllib.request.Request(RELEASES_API, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"TakuYaku/{VERSION}",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout,
                                    context=https_context()) as response:
            if response.status != 200:
                return None
            data = json.loads(response.read())
    except Exception:
        return None
    tag = data.get("tag_name")
    if not tag:
        return None
    return tag.lstrip("vV"), data.get("html_url") or RELEASES_PAGE


class Job:
    """セットアップ／翻訳の実行状態。画面はこれを定期的に読む。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock = threading.RLock()
        self.status = "idle"  # idle/setup/running/done/failed/cancelled/partial
        self.stage = ""
        self.log_lines: list[str] = []
        self.pdf_name = ""  # 入力ファイル名（PDF・テキスト共通）
        self.pdf_path: Path | None = None
        self.input_kind = ""  # "pdf" / "text" / ""
        self.result_text = ""
        self.result_truncated = False
        self.output_dir: Path | None = None
        self.proc: subprocess.Popen | None = None
        self.cancel_requested = False
        self.settings = self._load_settings()
        self.update_latest: tuple[str, str] | None = None
        self.update_checked = False

    # -- 設定 ---------------------------------------------------------
    def _settings_path(self) -> Path:
        return self.root / "settings.json"

    def _load_settings(self) -> dict:
        settings = dict(DEFAULT_SETTINGS)
        try:
            saved = json.loads(self._settings_path().read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                settings.update({k: saved[k] for k in DEFAULT_SETTINGS if k in saved})
        except (OSError, ValueError):
            pass
        return settings

    def output_base(self) -> Path | None:
        raw = str(self.settings.get("output_base") or "").strip()
        if not raw:
            return None
        return Path(raw).expanduser()

    def output_dir_for(self, stem: str) -> Path:
        base = self.output_base()
        if base is not None:
            return base / stem
        return self.root / "output" / stem

    def save_settings(self, update: dict) -> dict:
        if "output_base" in update:
            raw = str(update.get("output_base") or "").strip()
            if raw:
                try:
                    Path(raw).expanduser().mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    self.log(f"出力先を作成できませんでした: {raw}（{exc}）")
                    update = {k: v for k, v in update.items()
                              if k != "output_base"}
                else:
                    update = dict(update, output_base=raw)
        with self.lock:
            for key in DEFAULT_SETTINGS:
                if key in update:
                    self.settings[key] = update[key]
            self.root.mkdir(parents=True, exist_ok=True)
            self._settings_path().write_text(
                json.dumps(self.settings, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return dict(self.settings)

    # -- 記録 ---------------------------------------------------------
    def log(self, text: str) -> None:
        with self.lock:
            for line in str(text).splitlines():
                self.log_lines.append(line)
            del self.log_lines[:-2000]

    def set_stage(self, stage: str) -> None:
        with self.lock:
            self.stage = stage

    # -- 新しい版の確認 -------------------------------------------------
    def start_update_check(self) -> None:
        if os.environ.get("TAKU_YAKU_UPDATE_CHECK") == "0" \
                or not self.settings.get("check_updates", True):
            with self.lock:
                self.update_checked = True
            return
        threading.Thread(target=self._run_update_check, daemon=True).start()

    def _run_update_check(self) -> None:
        result = fetch_latest_release()
        with self.lock:
            self.update_latest = result
            self.update_checked = True

    def update_status(self, manual: bool = False) -> dict:
        with self.lock:
            latest, checked = self.update_latest, self.update_checked
            settings = dict(self.settings)
        status = {
            "current": VERSION,
            "checked": checked,
            "enabled": settings.get("check_updates", True) is not False,
            "latest": latest[0] if latest else None,
            "update_available": False,
            "url": None,
        }
        if latest and is_newer_version(latest[0], VERSION) and (
                manual or settings.get("skipped_update_version") != latest[0]):
            status["update_available"] = True
            status["url"] = latest[1]
        return status

    def update_action(self, action: str, version: str = "") -> dict:
        if action == "check":
            self._run_update_check()
            return self.update_status(manual=True)
        if action == "skip" and version:
            self.save_settings({"skipped_update_version": version})
        elif action == "disable":
            self.save_settings({"check_updates": False})
        elif action == "enable":
            self.save_settings({"check_updates": True})
        return self.update_status()

    def snapshot(self) -> dict:
        lms = find_lms()
        marker = (self.root / ".setup-done").is_file()
        downloaded = marker or model_downloaded(lms)
        models = server_models()
        with self.lock:
            return {
                "version": VERSION,
                "status": self.status,
                "stage": self.stage,
                "log": "\n".join(self.log_lines),
                "pdf_name": self.pdf_name,
                "input_name": self.pdf_name,
                "input_kind": self.input_kind,
                "result_text": self.result_text,
                "result_truncated": self.result_truncated,
                "output_dir": str(self.output_dir) if self.output_dir else "",
                "data_dir": str(self.root),
                "glossary_path": str(self.root / "glossary.tsv"),
                "settings": dict(self.settings),
                "update": self.update_status(),
                "setup_needed": not (lms and downloaded),
                "lms_found": bool(lms),
                "model_downloaded": downloaded,
                "server_up": models is not None,
                "loaded_models": models or [],
                "os": platform.system(),
                "arch": platform.machine(),
            }

    # -- 子プロセス ---------------------------------------------------
    def run_command(self, cmd: list[str], label: str) -> int:
        self.log(f"\n=== {label} ===")
        self.log("+ " + " ".join(cmd))
        env = child_env()
        kwargs: dict = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if not IS_WINDOWS:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except OSError as exc:
            self.log(f"実行できませんでした: {exc}")
            return 1
        with self.lock:
            self.proc = proc
        assert proc.stdout is not None
        for line in proc.stdout:
            self.log(line.rstrip("\n"))
            self._note_stage(line)
        code = proc.wait()
        with self.lock:
            self.proc = None
        return code

    def _note_stage(self, line: str) -> None:
        if "段階1/3" in line:
            self.set_stage("段階1/3：翻訳")
        elif "段階2/3" in line:
            self.set_stage("段階2/3：点検（機械的検査と逆翻訳照合）")
        elif "段階3/3" in line:
            self.set_stage("段階3/3：LLM判定")
        elif "判定モデルへ自動で切り替え" in line or "判定モデルへ切り替えました" in line:
            self.set_stage("判定モデルへ切り替えています")

    def cancel(self) -> None:
        with self.lock:
            self.cancel_requested = True
            proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        self.log("中断しています…（完了分はキャッシュに残ります）")
        try:
            if IS_WINDOWS:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, timeout=30,
                )
            else:
                os.killpg(proc.pid, signal.SIGTERM)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.terminate()
            except OSError:
                pass

    def _begin(self, status: str) -> bool:
        with self.lock:
            if self.status in ("setup", "running"):
                return False
            self.status = status
            self.cancel_requested = False
            self.log_lines = []
            self.stage = ""
            return True

    def _finish(self, status: str, stage: str) -> None:
        with self.lock:
            if self.cancel_requested and status != "done":
                status = "cancelled"
                stage = "中断しました。完了分はキャッシュに残っておりますので、同じ入力で再開できます。"
            self.status = status
            self.stage = stage
            self.proc = None

    # -- 初回セットアップ ---------------------------------------------
    def start_setup(self) -> bool:
        if not self._begin("setup"):
            return False
        threading.Thread(target=self._setup, daemon=True).start()
        return True

    def _setup(self) -> None:
        try:
            self._setup_inner()
        except Exception as exc:  # 画面へ理由を出すため
            self.log(f"セットアップが止まりました: {exc}")
            self._finish("failed", "セットアップが止まりました。記録をご確認のうえ、「セットアップを開始」をもう一度押してください。済んだ段階は飛ばします。")

    def _setup_inner(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        free_gb = shutil.disk_usage(self.root).free / 1024 ** 3
        mem_gb = total_memory_gb()
        self.log("宅訳 初回セットアップ")
        self.log(f"このパソコン: {platform.system()} / {platform.machine()} / "
                 f"メモリ約{mem_gb:.0f}GB / 空き約{free_gb:.0f}GB")
        self.log(f"作業フォルダ: {self.root}")
        if 0 < mem_gb < 15:
            self.log("注意: メモリが16GB未満です。翻訳モデル（約5.3GB）は動く可能性がありますが、他のアプリを閉じて使う方が安定します。")
        if free_gb < 10:
            self._finish("failed", f"空き容量が約{free_gb:.0f}GBしかありません。モデル等で約6GB使うため、10GB以上の空きを用意してから、もう一度押してください。")
            return
        # 訳語集の見本を作業フォルダへ置く（既存は上書きしない）
        glossary = self.root / "glossary.tsv"
        example = bundle_dir() / "glossary.example.tsv"
        if not glossary.is_file() and example.is_file():
            shutil.copyfile(example, glossary)
            self.log(f"訳語集の見本を置きました: {glossary}")

        self.set_stage("【1/5】LM Studio（画面なし版 llmster）を用意しています")
        lms = find_lms()
        if lms:
            self.log(f"LM Studioは既に入っています: {lms}")
        else:
            if not self._install_llmster():
                self._finish("failed", "LM Studio（画面なし版 llmster）の取得に失敗しました。ネットワークを確認して、「セットアップを開始」をもう一度押してください。")
                return
            lms = find_lms()
            if not lms:
                self._finish("failed", "インストール後も lms コマンドが見つかりません。記録をご確認ください。")
                return
            self.log(f"入れました: {lms}")
        if self.cancel_requested:
            self._finish("cancelled", "")
            return

        self.set_stage("【2/5】LM Studioを起動しています")
        self._daemon_up(lms)
        self.run_command([lms, "runtime", "update", "llama.cpp"],
                         "llama.cppランタイムを更新します（失敗しても続行します）")

        self.set_stage("【3/5】翻訳モデルを用意しています（約5.3GB）")
        if model_downloaded(lms):
            self.log(f"翻訳モデル {MODEL} は既に取得済みです。飛ばします。")
        else:
            self.log("取得を始めます。終わるまでこの画面を閉じないでください。")
            code = self.run_command(
                [lms, "get", MODEL_SPEC, "--gguf", "--yes"],
                f"翻訳モデル {MODEL}（GGUF Q4_K_M、約5.3GB）を取得します")
            if code != 0 and not self.cancel_requested:
                code = self.run_command(
                    [lms, "get", MODEL_SPEC, "--gguf"],
                    "翻訳モデルをもう一度取得します")
            if self.cancel_requested:
                self._finish("cancelled", "")
                return
            if code != 0 or not model_downloaded(lms):
                self._finish("failed", "翻訳モデルの取得に失敗しました。ネットワークと空き容量を確認して、「セットアップを開始」をもう一度押してください。済んだ段階は飛ばします。")
                return
            self.log("取得できました。")

        self.set_stage("【4/5】サーバーを起動し、翻訳モデルを読み込んでいます")
        if not self._ensure_server_and_model(lms, self.settings["translate_model"]):
            self._finish("failed", "ローカルサーバーまたは翻訳モデルの読み込みに失敗しました。メモリ不足の可能性があります。他のアプリを閉じて、「セットアップを開始」をもう一度押してください。")
            return

        self.set_stage("【5/5】小さなPDFで動作確認をしています")
        test_dir = self.root / "setup-test"
        test_dir.mkdir(parents=True, exist_ok=True)
        test_pdf = test_dir / "test.pdf"
        if not self._make_test_pdf(test_pdf):
            self._finish("failed", "動作確認用PDFを作れませんでした。記録をご確認ください。")
            return
        code = self.run_command(
            self._pipeline_cmd(test_pdf, test_dir, judge=False, glossary=False),
            "動作確認の翻訳（段階1〜2）")
        if self.cancel_requested:
            self._finish("cancelled", "")
            return
        if code != 0 or not (test_dir / "test_ja.md").is_file():
            self._finish("failed", "動作確認の翻訳に失敗しました。記録をご確認のうえ、「セットアップを開始」をもう一度押してください。済んだ段階は飛ばします。")
            return
        (self.root / ".setup-done").write_text(VERSION + "\n", encoding="utf-8")
        self.log("\n■■■■ セットアップ完了 ■■■■")
        self.log("PDFを落とすか、テキストを貼って、「③ 翻訳を開始」を押してください。")
        self._finish("done", "セットアップ完了。次はPDFを落とすか、テキストを貼って、「③ 翻訳を開始」を押してください。")

    def _daemon_up(self, lms: str) -> bool:
        # 導入直後は起動が間に合わず失敗することがある
        # （2026-12-23、Windowsで確認）。少し待って繰り返す。
        for attempt in range(1, 7):
            code = self.run_command([lms, "daemon", "up"],
                                    "llmsterを起動します")
            if code == 0:
                return True
            if self.cancel_requested or attempt == 6:
                break
            self.log("起動を待っています。5秒後に、もう一度試します。")
            time.sleep(5)
        return False

    def _install_llmster(self) -> bool:
        if IS_WINDOWS:
            url = "https://lmstudio.ai/install.ps1"
            script = self.root / "llmster-install.ps1"
            cmd = ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        else:
            url = "https://lmstudio.ai/install.sh"
            script = self.root / "llmster-install.sh"
            cmd = ["bash", str(script)]
        self.log(f"画面なし版 llmster を公式サイトから取得します（{url}）。")
        # 公式サイトはPython既定の名乗りでの取得を403で断るため、
        # ブラウザ相当の名乗りを付ける（2026-12-23、debianarmで確認）。
        request = urllib.request.Request(
            url, headers={"User-Agent": f"Mozilla/5.0 TakuYaku/{VERSION}"})
        try:
            with urllib.request.urlopen(
                    request, timeout=60, context=https_context()) as resp:
                script.write_bytes(resp.read())
        except (urllib.error.URLError, OSError) as exc:
            self.log(f"取得に失敗しました: {exc}")
            return False
        return self.run_command(cmd, "llmsterをインストールします") == 0

    def _make_test_pdf(self, path: Path) -> bool:
        try:
            import pymupdf
            if not hasattr(pymupdf, "open"):
                raise ImportError("pymupdfにopenがありません")
        except ImportError:
            try:
                import fitz as pymupdf  # type: ignore[no-redef]
            except ImportError:
                self.log("PyMuPDFが見つかりません。")
                return False
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_textbox(
            pymupdf.Rect(72, 72, 520, 200),
            "This is a short test paper. The purpose of this test is to "
            "confirm that Taku-yaku can translate a PDF on this computer.",
            fontsize=12,
        )
        doc.save(str(path))
        doc.close()
        return path.is_file()

    def _ensure_server_and_model(self, lms: str, model: str) -> bool:
        models = server_models()
        if models is not None and model in models:
            self.log(f"翻訳モデル（{model}）は読み込み済みです。")
            return True
        if models is None:
            self._daemon_up(lms)
            self.run_command([lms, "server", "start", "--port", "1234"],
                             "ローカルサーバーを起動します")
            for _ in range(15):
                if self.cancel_requested:
                    return False
                if server_models() is not None:
                    break
                time.sleep(2)
            else:
                self.log("ローカルサーバー（127.0.0.1:1234）が応答しません。")
                return False
        self.log(f"翻訳モデル（{model}）を読み込んでいます…")
        code = self.run_command(
            [lms, "load", model, "--context-length", "8192", "-y"],
            "翻訳モデルを読み込みます")
        return code == 0

    # -- 翻訳 ---------------------------------------------------------
    def _pipeline_cmd(self, pdf: Path, out_dir: Path, judge: bool,
                      glossary: bool) -> list[str]:
        settings = self.settings
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--run-pipeline"]
        else:
            cmd = [sys.executable, str(bundle_dir() / "pipeline.py")]
        cmd += [
            str(pdf),
            "--model", str(settings["translate_model"]),
            "--judge-model", str(settings["judge_model"]),
            "--base-url", BASE_URL,
            "--out-dir", str(out_dir),
            "--style", str(settings["style"]),
            "--source-lang", str(settings["source_lang"]),
            "--target-lang", str(settings["target_lang"]),
        ]
        if not judge:
            cmd.append("--no-judge")
        glossary_path = self.root / "glossary.tsv"
        if glossary and glossary_path.is_file():
            cmd += ["--glossary", str(glossary_path)]
        elif glossary:
            self.log(f"訳語集 {glossary_path} がないため、訳語集なしで実行します。")
        return cmd

    # -- 入力の受け付け -------------------------------------------------
    def accept_input_file(self, filename: str,
                          data: bytes) -> tuple[bool, str]:
        """落とされたPDF／テキストファイルを受け取る。"""
        name = Path(filename).name
        suffix = Path(name).suffix.lower()
        if suffix == ".pdf":
            kind = "pdf"
            if not data.startswith(b"%PDF"):
                return False, "PDFとして読み取れませんでした。"
            if len(data) > 200 * 1024 * 1024:
                return False, "PDFの大きさが範囲外です（200MBまで）。"
        elif suffix in (".txt", ".md", ".markdown"):
            kind = "text"
            if len(data) > 20 * 1024 * 1024:
                return False, "テキストの大きさが範囲外です（20MBまで）。"
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                return False, ("テキストをUTF-8として読み取れませんでした。"
                               "UTF-8で保存し直してください。")
            if not text.strip():
                return False, "テキストが空です。"
        else:
            return False, "PDF、またはテキスト（.txt／.md）ファイルを選んでください。"
        if not data:
            return False, "ファイルが空です。"
        stem = Path(name).stem or "document"
        input_dir = self.root / "input" / stem
        output_dir = self.output_dir_for(stem)
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        input_path = input_dir / name
        input_path.write_bytes(data)
        with self.lock:
            if self.status in ("setup", "running"):
                return False, "実行中です。終わってから落としてください。"
            self.pdf_name = name
            self.pdf_path = input_path
            self.input_kind = kind
            self.result_text = ""
            self.result_truncated = False
            self.output_dir = output_dir
            self.status = "idle"
            self.stage = ""
        label = "PDF" if kind == "pdf" else "テキスト"
        self.log(f"{label}を受け取りました: {name}")
        self.log(f"出力フォルダ: {output_dir}")
        return True, ""

    def accept_text(self, text: str) -> tuple[bool, str]:
        """貼り付けられたテキストを受け取る。"""
        if not text.strip():
            return False, "テキストを貼り付けてください。"
        if len(text) > 2_000_000:
            return False, "テキストが長すぎます（200万文字まで）。"
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        stem = f"text-{stamp}"
        input_dir = self.root / "input" / stem
        output_dir = self.output_dir_for(stem)
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        input_path = input_dir / f"{stem}.txt"
        input_path.write_text(text, encoding="utf-8")
        with self.lock:
            if self.status in ("setup", "running"):
                return False, "実行中です。終わってからお試しください。"
            self.pdf_name = input_path.name
            self.pdf_path = input_path
            self.input_kind = "text"
            self.result_text = ""
            self.result_truncated = False
            self.output_dir = output_dir
            self.status = "idle"
            self.stage = ""
        self.log(f"テキストを受け取りました（{len(text):,}文字）")
        self.log(f"出力フォルダ: {output_dir}")
        return True, ""

    def start_translation(self, mode: str = "",
                          text: str = "") -> tuple[bool, str]:
        if mode == "text" and text.strip():
            ok, error = self.accept_text(text)
            if not ok:
                return False, error
        with self.lock:
            pdf_path = self.pdf_path
            output_dir = (self.output_dir_for(pdf_path.stem)
                          if pdf_path is not None else self.output_dir)
            if output_dir is not None:
                self.output_dir = output_dir
            settings = dict(self.settings)
            input_kind = self.input_kind
        if mode == "text" and input_kind != "text":
            return False, "先にテキストを貼り付けるか、テキストファイルを落としてください。"
        if mode == "pdf" and input_kind != "pdf":
            return False, "先にPDFを落としてください。"
        if pdf_path is None or not pdf_path.is_file():
            return False, "先にPDFを落とすか、テキストを貼り付けてください。"
        if settings["source_lang"] == settings["target_lang"]:
            return False, "原文の言語と訳文の言語が同じです。どちらかを変更してください。"
        if not self._begin("running"):
            return False, "実行中です。終わるまでお待ちください。"
        threading.Thread(
            target=self._translate, args=(pdf_path, output_dir, settings),
            daemon=True,
        ).start()
        return True, ""

    def _translate(self, pdf_path: Path, output_dir: Path, settings: dict) -> None:
        try:
            self._translate_inner(pdf_path, output_dir, settings)
        except Exception as exc:
            self.log(f"失敗して終了しました: {exc}")
            self._finish("failed", "失敗して終了しました。記録をご確認ください。完了分はキャッシュに残っております。")

    def _translate_inner(self, pdf_path: Path, output_dir: Path,
                         settings: dict) -> None:
        output_dir.mkdir(parents=True, exist_ok=True)
        self.log(f"入力: {pdf_path.name}")
        self.log(f"出力フォルダ: {output_dir}")
        lms = find_lms()
        if not lms:
            self._finish("failed", "LM Studio（llmster）が見つかりません。先に「セットアップを開始」を押してください。")
            return
        self.set_stage("翻訳モデルを読み込んでいます。終わると自動で翻訳を始めます")
        if not self._ensure_server_and_model(lms, str(settings["translate_model"])):
            if self.cancel_requested:
                self._finish("cancelled", "")
            else:
                self._finish("failed", "翻訳モデルを読み込めませんでした。LM Studioの状態をご確認のうえ、もう一度「③ 翻訳を開始」を押してください。")
            return
        self.set_stage("実行中です")
        code = self.run_command(
            self._pipeline_cmd(pdf_path, output_dir,
                               judge=bool(settings["judge"]),
                               glossary=bool(settings["glossary"])),
            "翻訳から点検までを実行します")
        if self.cancel_requested:
            self._finish("cancelled", "")
            return
        if code != 0:
            self.log("\n■■■■ 失敗して終了しました ■■■■")
            self._finish("failed", "失敗して終了しました。記録をご確認ください。完了分はキャッシュに残っておりますので、原因を直して同じ入力で再開できます。")
            return
        self._load_result_text(pdf_path, output_dir, settings)
        # pipeline.py は判定モデルを読み込めない場合も正常終了し、
        # その旨を記録に残す。その場合は部分完了として扱う。
        with self.lock:
            judge_failed = any("判定モデルを読み込めませんでした" in line
                               for line in self.log_lines)
        if judge_failed:
            self.log("\n■■■■ 翻訳と点検は完了しました（LLM判定は未実施） ■■■■")
            self._finish("partial", "翻訳と点検は完了しましたが、判定モデルを読み込めませんでした。次は「④ 出力フォルダを開く」を押してください。")
            return
        self.log("\n■■■■ 終了しました ■■■■")
        self.log("訳文・対訳・点検報告は、出力フォルダに出力されています。")
        self._finish("done", "翻訳と点検が完了しました。次は「④ 出力フォルダを開く」を押してください。")

    def _load_result_text(self, input_path: Path, output_dir: Path,
                          settings: dict) -> None:
        """訳文ファイルを読み、見出しと注記を除いて画面表示用に持つ。"""
        result_path = output_dir / f"{input_path.stem}_{settings['target_lang']}.md"
        try:
            raw = result_path.read_text(encoding="utf-8")
        except OSError:
            return
        lines = []
        for line in raw.splitlines():
            if line.startswith("# ") and not lines:
                continue
            if line.startswith("<!--") and line.endswith("-->"):
                continue
            lines.append(line)
        text = "\n".join(lines).strip()
        limit = 200_000
        with self.lock:
            self.result_truncated = len(text) > limit
            self.result_text = text[:limit]

    def unload_models(self) -> None:
        lms = find_lms()
        if not lms:
            self.log("LM Studio（llmster）が見つかりません。")
            return
        for model in (self.settings["translate_model"], self.settings["judge_model"]):
            subprocess.run([lms, "unload", str(model)],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60,
                           env=child_env())
        self.log("モデルを取り外しました。")


HTML = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>宅訳</title>
<style>
  body { font-family: -apple-system, "Hiragino Sans", "Yu Gothic UI", "Noto Sans JP", sans-serif;
         margin: 0; background: #f6f4ef; color: #222; }
  main { max-width: 860px; margin: 0 auto; padding: 16px 20px 40px; }
  header { display: flex; align-items: baseline; gap: 12px; }
  h1 { font-size: 26px; margin: 8px 0; }
  .version { color: #666; font-size: 14px; }
  #guide { background: #fff3cd; border: 1px solid #e0c26a; border-radius: 8px;
           padding: 12px 16px; font-size: 17px; font-weight: 600; margin: 12px 0; }
  #guide.done { background: #d9f2d9; border-color: #7cb87c; }
  #guide.failed { background: #f8d7da; border-color: #d08a91; }
  section { background: #fff; border: 1px solid #ddd; border-radius: 8px;
            padding: 14px 16px; margin: 12px 0; }
  button { font-size: 16px; padding: 9px 18px; border-radius: 8px;
           border: 1px solid #999; background: #fff; cursor: pointer; }
  button:disabled { opacity: .45; cursor: default; }
  button.next { background: #1a6fd4; border-color: #1a6fd4; color: #fff; font-weight: 700; }
  #drop { border: 2px dashed #999; border-radius: 8px; padding: 26px;
          text-align: center; font-size: 17px; background: #fcfcfa; }
  #drop.over { border-color: #1a6fd4; background: #eaf3fd; }
  .row { display: flex; flex-wrap: wrap; gap: 14px 22px; align-items: center; margin: 8px 0; }
  label { font-size: 15px; }
  select, input[type=text] { font-size: 15px; padding: 5px; }
  #log { width: 100%; height: 300px; box-sizing: border-box; font-size: 13px;
         font-family: ui-monospace, Consolas, monospace; }
  #inputText, #resultText { width: 100%; height: 180px; box-sizing: border-box;
         font-size: 15px; font-family: inherit; }
  .modeRow button[aria-pressed="true"] { background: #1a6fd4; border-color: #1a6fd4;
         color: #fff; font-weight: 700; }
  .small { color: #555; font-size: 13px; word-break: break-all; }
  #stage { font-weight: 700; font-size: 16px; }
</style>
</head>
<body>
<main>
  <header><h1>宅訳</h1><span class="version" id="version"></span>
    <button id="checkUpdate" style="font-size:13px;padding:4px 10px">新しい版を確認</button></header>
  <div class="small">論文・レポートなどの文書（PDF・テキスト）を、このパソコン上のローカルLLMで翻訳します。本文を外部サービスへ送りません。</div>
  <div id="updateBanner" style="display:none;background:#eaf3fd;border:1px solid #7aa7d9;border-radius:8px;padding:10px 14px;margin:12px 0"></div>
  <div id="guide">確認中です…</div>

  <section id="setupSection">
    <div class="row">
      <button id="setup">セットアップを開始</button>
      <span class="small">初回だけ押してください。LM Studio（画面なし版）と翻訳モデル（約5.3GB）など、合計約6GBをダウンロードし、小さなPDFで動作確認まで行います。済んだ段階は飛ばします。</span>
    </div>
    <div class="small" id="envInfo"></div>
  </section>

  <section>
    <div class="row modeRow">
      <button id="modePdf" aria-pressed="true">PDFを翻訳</button>
      <button id="modeText" aria-pressed="false">テキストを翻訳</button>
    </div>
    <div id="pdfInput">
      <div id="drop">① ここへPDFを落としてください<br>
        <span class="small">または</span><br>
        <button id="choose">① PDFを選ぶ</button>
        <input type="file" id="file" accept="application/pdf,.pdf" hidden>
      </div>
      <div class="small" id="pdfInfo">PDFはまだ選ばれていません。</div>
    </div>
    <div id="textInput" hidden>
      <div class="small">① 翻訳するテキストを貼り付けてください。テキストファイル（.txt／.md）をこの欄へ落としても同じです。</div>
      <textarea id="inputText" placeholder="ここへテキストを貼り付けてください"></textarea>
      <div class="row">
        <button id="chooseText">① テキストファイルを選ぶ</button>
        <input type="file" id="textFile" accept=".txt,.md,.markdown,text/plain" hidden>
        <span class="small" id="textInfo">テキストはまだありません。</span>
      </div>
    </div>
    <div class="row">
      <label>原文の言語 <select id="sourceLang"></select></label>
      <label>訳文の言語 <select id="targetLang"></select></label>
      <label>文体 <select id="style">
        <option value="dearu">である調</option>
        <option value="desumasu">です・ます調</option>
      </select></label>
    </div>
    <div class="row">
      <label><input type="checkbox" id="glossary"> 訳語集を使う</label>
      <label><input type="checkbox" id="judge"> LLM判定も行う（任意・既定オフ）</label>
    </div>
    <div class="row">
      <label>翻訳モデル <input type="text" id="translateModel" size="26"></label>
      <label>判定モデル <input type="text" id="judgeModel" size="26"></label>
    </div>
    <div class="row">
      <label>出力先フォルダ <input type="text" id="outputBase" size="52"
        placeholder="空欄なら作業フォルダの中の output"></label>
    </div>
    <div class="small">出力先はフォルダの場所を貼り付けてください（例: C:/Users/名前/Documents/宅訳出力、/home/名前/宅訳出力）。
      訳文などは、その下の入力名ごとのフォルダへ保存します。空欄に戻すと既定の場所になります。</div>
    <div class="small" id="glossaryInfo"></div>
    <div class="small">② モデルの読み込みは自動です。押すボタンはありません。</div>
    <div class="row">
      <button id="start">③ 翻訳を開始</button>
      <button id="cancel">中断</button>
      <button id="openOutput">④ 出力フォルダを開く</button>
      <button id="unload">モデルを取り外す</button>
    </div>
    <div id="stage"></div>
    <div class="small" id="outputInfo"></div>
  </section>

  <section id="resultSection" hidden>
    <div class="row"><strong>訳文</strong>
      <button id="copyResult">訳文をコピー</button>
      <span class="small" id="resultInfo"></span>
    </div>
    <textarea id="resultText" readonly></textarea>
  </section>

  <section>
    <div class="row"><strong>記録</strong>
      <button id="copyLog">記録をすべてコピー</button>
      <span class="small">不具合の報告には、この記録を貼ってください。</span>
    </div>
    <textarea id="log" readonly></textarea>
  </section>

  <section>
    <div class="small" id="exitInfo"></div>
    <div class="small" id="dataInfo"></div>
  </section>
</main>
<script>
const TOKEN = "__TOKEN__";
const LANGS = __LANGS__;
let state = null;
let settingsLoaded = false;
let mode = "pdf";
const $ = id => document.getElementById(id);
for (const [code, name] of LANGS) {
  $("sourceLang").add(new Option(name, code));
  $("targetLang").add(new Option(name, code));
}
async function api(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Taku-Token": TOKEN},
    body: JSON.stringify(body || {}),
  });
  return res.json();
}
function currentSettings() {
  return {
    source_lang: $("sourceLang").value,
    target_lang: $("targetLang").value,
    style: $("style").value,
    glossary: $("glossary").checked,
    judge: $("judge").checked,
    translate_model: $("translateModel").value.trim(),
    judge_model: $("judgeModel").value.trim(),
    output_base: $("outputBase").value.trim(),
  };
}
async function saveSettings() { await api("/api/settings", currentSettings()); refresh(); }
for (const id of ["sourceLang","targetLang","style","glossary","judge",
                  "translateModel","judgeModel","outputBase"]) {
  $(id).addEventListener("change", saveSettings);
}
function setMode(next) {
  mode = next;
  $("modePdf").setAttribute("aria-pressed", mode === "pdf" ? "true" : "false");
  $("modeText").setAttribute("aria-pressed", mode === "text" ? "true" : "false");
  $("pdfInput").hidden = mode !== "pdf";
  $("textInput").hidden = mode !== "text";
  refresh();
}
$("modePdf").onclick = () => setMode("pdf");
$("modeText").onclick = () => setMode("text");
$("choose").onclick = () => $("file").click();
$("file").onchange = () => { if ($("file").files[0]) upload($("file").files[0]); };
$("chooseText").onclick = () => $("textFile").click();
$("textFile").onchange = () => { if ($("textFile").files[0]) upload($("textFile").files[0]); };
$("inputText").addEventListener("input", () => refresh());
const textArea = $("inputText");
textArea.addEventListener("dragover", e => e.preventDefault());
textArea.addEventListener("drop", e => {
  const f = e.dataTransfer.files[0];
  if (f) { e.preventDefault(); upload(f); }
});
const drop = $("drop");
drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", e => {
  e.preventDefault(); drop.classList.remove("over");
  const f = e.dataTransfer.files[0];
  if (f) upload(f);
});
async function upload(file) {
  const res = await fetch("/api/upload?filename=" + encodeURIComponent(file.name), {
    method: "POST",
    headers: {"Content-Type": "application/octet-stream", "X-Taku-Token": TOKEN},
    body: file,
  });
  const data = await res.json();
  if (!data.ok) alert(data.error || "ファイルを受け取れませんでした。");
  refresh();
}
$("setup").onclick = async () => { await api("/api/setup"); refresh(); };
$("start").onclick = async () => {
  await saveSettings();
  const data = await api("/api/start",
    {mode: mode, text: mode === "text" ? $("inputText").value : ""});
  if (!data.ok) alert(data.error || "開始できませんでした。");
  refresh();
};
$("cancel").onclick = async () => { await api("/api/cancel"); refresh(); };
$("openOutput").onclick = async () => { await api("/api/open-output"); };
$("unload").onclick = async () => { await api("/api/unload"); refresh(); };
$("copyResult").onclick = async () => {
  $("resultText").select();
  try { await navigator.clipboard.writeText($("resultText").value); }
  catch (e) { document.execCommand("copy"); }
};
$("copyLog").onclick = async () => {
  $("log").select();
  try { await navigator.clipboard.writeText($("log").value); }
  catch (e) { document.execCommand("copy"); }
};
let updateBannerKey = "";
function showUpdateBanner(html, key) {
  if (updateBannerKey === key) return;
  updateBannerKey = key;
  const banner = $("updateBanner");
  banner.innerHTML = html;
  banner.style.display = html ? "" : "none";
}
function renderUpdate(s) {
  const u = s.update;
  if (!u || !u.update_available) { showUpdateBanner("", "none"); return; }
  showUpdateBanner(
    "宅訳の新しい版 " + u.latest + " があります（現在の版は " + u.current + " です）。自動では置き換えません。 " +
    '<a href="' + u.url + '" target="_blank" rel="noopener">配布ページを開く</a> ' +
    '<button type="button" id="updateLater">あとで</button> ' +
    '<button type="button" id="updateSkip">この版は知らせない</button> ' +
    '<button type="button" id="updateDisable">起動時の確認を止める</button>',
    "update:" + u.latest);
  $("updateLater").onclick = () => showUpdateBanner("", "later:" + u.latest);
  $("updateSkip").onclick = async () => { await api("/api/update-check", {action: "skip", version: u.latest}); showUpdateBanner("", "skip:" + u.latest); };
  $("updateDisable").onclick = async () => { await api("/api/update-check", {action: "disable"}); showUpdateBanner("", "disable"); };
}
$("checkUpdate").onclick = async () => {
  $("checkUpdate").disabled = true;
  showUpdateBanner("新しい版を確認しています…", "checking:" + Date.now());
  const data = await api("/api/update-check", {action: "check"});
  $("checkUpdate").disabled = false;
  const u = data.update;
  if (!u || !u.latest) {
    showUpdateBanner('新しい版を確認できませんでした。接続できない場合は、作業はそのまま続けられます。 <button type="button" id="updateClose">閉じる</button>', "failed:" + Date.now());
    $("updateClose").onclick = () => showUpdateBanner("", "closed");
  } else if (u.update_available) {
    updateBannerKey = "";
    renderUpdate({update: u});
  } else {
    showUpdateBanner("新しい版はありません。現在の版（" + u.current + "）が最新です。" +
      (u.enabled ? "" : "起動時の確認は止めてあります。") + " " +
      (u.enabled ? "" : '<button type="button" id="updateEnable">起動時に確認する</button> ') +
      '<button type="button" id="updateClose">閉じる</button>', "latest:" + Date.now());
    $("updateClose").onclick = () => showUpdateBanner("", "closed");
    const enable = $("updateEnable");
    if (enable) enable.onclick = async () => { await api("/api/update-check", {action: "enable"}); showUpdateBanner("", "enabled"); };
  }
};
function guideText(s) {
  const busy = s.status === "setup" || s.status === "running";
  if (s.status === "setup") return "セットアップ中です。終わるまでお待ちください。中断する場合は「中断」を押してください。";
  if (s.status === "running") return s.stage || "実行中です。中断する場合は「中断」を押してください。";
  if (s.status === "done" || s.status === "partial" || s.status === "failed" ||
      s.status === "cancelled") return s.stage;
  if (s.setup_needed) return "初回セットアップが必要です。「セットアップを開始」を押してください。";
  if (mode === "pdf" && s.input_kind !== "pdf")
    return "PDFを落とすか①で選んでください。";
  if (mode === "text" && !$("inputText").value.trim() && s.input_kind !== "text")
    return "テキストを貼り付けるか、テキストファイルを落としてください。";
  if (s.settings.source_lang === s.settings.target_lang)
    return "原文の言語と訳文の言語が同じです。どちらかを変更してください。";
  return "次は「③ 翻訳を開始」を押してください。モデルの読み込みも自動で行います。";
}
async function refresh() {
  const res = await fetch("/api/state", {headers: {"X-Taku-Token": TOKEN}});
  if (!res.ok) return;
  state = await res.json();
  const s = state;
  $("version").textContent = "v" + s.version + "（" + s.os + " / " + s.arch + "）";
  renderUpdate(s);
  if (!settingsLoaded) {
    $("sourceLang").value = s.settings.source_lang;
    $("targetLang").value = s.settings.target_lang;
    $("style").value = s.settings.style;
    $("glossary").checked = !!s.settings.glossary;
    $("judge").checked = !!s.settings.judge;
    $("translateModel").value = s.settings.translate_model;
    $("judgeModel").value = s.settings.judge_model;
    $("outputBase").value = s.settings.output_base || "";
    settingsLoaded = true;
  }
  const busy = s.status === "setup" || s.status === "running";
  const guide = $("guide");
  guide.textContent = guideText(s);
  guide.className = (s.status === "done" || s.status === "partial") ? "done"
                  : (s.status === "failed") ? "failed" : "";
  guide.id = "guide";
  $("setup").disabled = busy;
  $("setup").className = (!busy && s.setup_needed) ? "next" : "";
  $("choose").disabled = busy;
  $("chooseText").disabled = busy;
  $("modePdf").disabled = busy;
  $("modeText").disabled = busy;
  const sameLang = $("sourceLang").value === $("targetLang").value;
  const hasInput = mode === "pdf"
    ? s.input_kind === "pdf"
    : (!!$("inputText").value.trim() || s.input_kind === "text");
  $("start").disabled = busy || !hasInput || sameLang || s.setup_needed;
  $("start").className = (!$("start").disabled) ? "next" : "";
  $("cancel").disabled = !busy;
  $("openOutput").disabled = busy || !s.output_dir;
  $("openOutput").className =
    (!busy && s.output_dir && (s.status === "done" || s.status === "partial")) ? "next" : "";
  $("unload").disabled = busy;
  $("pdfInfo").textContent = s.input_kind === "pdf"
    ? "選んだPDF: " + s.input_name : "PDFはまだ選ばれていません。";
  $("textInfo").textContent = $("inputText").value.trim()
    ? "貼り付けたテキスト: " + $("inputText").value.length + "文字"
    : (s.input_kind === "text"
        ? "選んだテキストファイル: " + s.input_name
        : "テキストはまだありません。");
  $("resultSection").hidden = !s.result_text;
  if ($("resultText").value !== s.result_text) $("resultText").value = s.result_text;
  $("resultInfo").textContent = s.result_truncated
    ? "長いため先頭だけ表示しています。全文は出力フォルダの訳文ファイルにあります。"
    : "";
  $("stage").textContent = s.stage ? "状態: " + s.stage : "";
  $("outputInfo").textContent = s.output_dir
    ? "出力フォルダ: " + s.output_dir : "";
  $("glossaryInfo").textContent = "訳語集の場所: " + s.glossary_path +
    "（英→日のときに使います）";
  $("envInfo").textContent =
    "LM Studio: " + (s.lms_found ? "あり" : "まだ入っていません") +
    " ／ 翻訳モデル: " + (s.model_downloaded ? "取得済み" : "まだ取得していません") +
    " ／ サーバー: " + (s.server_up ? "応答あり" : "応答なし（開始時に自動で起動します）");
  $("dataInfo").textContent = "作業フォルダ: " + s.data_dir;
  $("exitInfo").textContent =
    "終了する場合は、起動したコンソールのウインドウを閉じてください" +
    "（LinuxではCtrl+Cでも終了します）。このタブを閉じても処理は続きます。" +
    "再び表示する場合は、コンソールに表示されたURLを開いてください。";
  const log = $("log");
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
  if (log.value !== s.log) {
    log.value = s.log;
    if (atBottom) log.scrollTop = log.scrollHeight;
  }
}
refresh();
setInterval(refresh, 1500);
</script>
</body>
</html>
"""


def make_handler(job: Job, token: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # コンソールを記録で埋めない
            pass

        def _authorized(self) -> bool:
            if self.headers.get("X-Taku-Token") == token:
                return True
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return query.get("token", [""])[0] == token

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: dict, code: int = 200) -> None:
            self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                if not self._authorized():
                    self._send(403, "この画面は、コンソールに表示されたURLから開いてください。".encode("utf-8"),
                               "text/plain; charset=utf-8")
                    return
                html = (HTML.replace("__TOKEN__", token)
                        .replace("__LANGS__", json.dumps(LANGUAGES, ensure_ascii=False)))
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/state":
                if not self._authorized():
                    self._send_json({"ok": False}, 403)
                    return
                self._send_json(job.snapshot())
                return
            self._send_json({"ok": False, "error": "not found"}, 404)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if not self._authorized():
                self._send_json({"ok": False, "error": "許可されていません"}, 403)
                return
            length = int(self.headers.get("Content-Length") or 0)
            if parsed.path == "/api/upload":
                self._upload(parsed, length)
                return
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError:
                payload = {}
            if parsed.path == "/api/settings":
                self._send_json({"ok": True, "settings": job.save_settings(payload)})
            elif parsed.path == "/api/update-check":
                self._send_json({"ok": True, "update": job.update_action(
                    str(payload.get("action", "")),
                    str(payload.get("version", "")))})
            elif parsed.path == "/api/setup":
                ok = job.start_setup()
                self._send_json({"ok": ok,
                                 "error": "" if ok else "実行中です。終わるまでお待ちください。"})
            elif parsed.path == "/api/start":
                ok, error = job.start_translation(
                    mode=str(payload.get("mode", "")),
                    text=str(payload.get("text", "")),
                )
                self._send_json({"ok": ok, "error": error})
            elif parsed.path == "/api/cancel":
                job.cancel()
                self._send_json({"ok": True})
            elif parsed.path == "/api/open-output":
                with job.lock:
                    output_dir = job.output_dir
                if output_dir:
                    open_folder(output_dir)
                self._send_json({"ok": bool(output_dir)})
            elif parsed.path == "/api/unload":
                threading.Thread(target=job.unload_models, daemon=True).start()
                self._send_json({"ok": True})
            else:
                self._send_json({"ok": False, "error": "not found"}, 404)

        def _upload(self, parsed, length: int) -> None:
            query = urllib.parse.parse_qs(parsed.query)
            filename = Path(query.get("filename", ["document.pdf"])[0]).name
            if length <= 0 or length > 200 * 1024 * 1024:
                self.rfile.read(length)
                self._send_json({"ok": False,
                                 "error": "ファイルの大きさが範囲外です（200MBまで）。"})
                return
            data = self.rfile.read(length)
            ok, error = job.accept_input_file(filename, data)
            self._send_json({"ok": ok, "error": error})

    return Handler


def run_hidden_mode(mode: str, rest: list[str]) -> int:
    """単体実行ファイルが子スクリプトを実行するための入口。"""
    sys.path.insert(0, str(bundle_dir()))
    if mode == "--run-pipeline":
        import pipeline
        sys.argv = ["pipeline.py"] + rest
        return pipeline.main()
    if mode == "--run-translate":
        import translate_pdf
        sys.argv = ["translate_pdf.py"] + rest
        return translate_pdf.main()
    if mode == "--run-check":
        import check_translation
        sys.argv = ["check_translation.py"] + rest
        return check_translation.main()
    raise SystemExit(f"不明なモードです: {mode}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if len(sys.argv) > 1 and sys.argv[1].startswith("--run-"):
        return run_hidden_mode(sys.argv[1], sys.argv[2:])

    parser = argparse.ArgumentParser(description="宅訳（ローカルWeb画面）")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true",
                        help="ブラウザを自動で開かない")
    args = parser.parse_args()

    root = data_dir()
    root.mkdir(parents=True, exist_ok=True)
    job = Job(root)
    job.start_update_check()
    token = secrets.token_urlsafe(24)
    server = None
    for port in range(args.port, args.port + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(job, token))
            break
        except OSError:
            continue
    if server is None:
        print("画面用のポートを開けませんでした。他の宅訳が起動していないかご確認ください。")
        return 1
    url = f"http://127.0.0.1:{server.server_address[1]}/?token={token}"
    print(f"宅訳 v{VERSION}（{platform.system()} / {platform.machine()}）", flush=True)
    print(f"作業フォルダ: {root}", flush=True)
    print(f"画面: {url}", flush=True)
    print("終了する場合は、このコンソールのウインドウを閉じてください"
          "（Ctrl+Cでも終了します）。ブラウザのタブを閉じても処理は続きます。")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n終了しました。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
