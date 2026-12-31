import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import check_translation  # noqa: E402
import launcher  # noqa: E402
import pipeline  # noqa: E402
import translate_pdf  # noqa: E402


class LauncherTest(unittest.TestCase):
    def test_version(self):
        self.assertEqual(launcher.VERSION, "0.4.1")

    def test_data_dir_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"TAKU_YAKU_HOME": tmp}):
                self.assertEqual(launcher.data_dir(), Path(tmp))

    def test_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            job.save_settings({"source_lang": "de", "judge": True})
            again = launcher.Job(Path(tmp))
            self.assertEqual(again.settings["source_lang"], "de")
            self.assertTrue(again.settings["judge"])
            self.assertEqual(again.settings["target_lang"], "ja")

    def test_start_without_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            ok, error = job.start_translation()
            self.assertFalse(ok)
            self.assertIn("PDF", error)

    def test_start_same_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "paper.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            job = launcher.Job(root)
            job.pdf_path = pdf
            job.output_dir = root / "output" / "paper"
            job.save_settings({"source_lang": "ja", "target_lang": "ja"})
            ok, error = job.start_translation()
            self.assertFalse(ok)
            self.assertIn("同じ", error)

    def test_installer_download_sends_user_agent(self):
        # 公式サイトはPython既定の名乗りを403で断る（2026-12-23確認）。
        seen = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"#!/bin/sh\n"

        def fake_urlopen(request, timeout=None, context=None):
            seen["ua"] = request.get_header("User-agent")
            seen["context"] = context
            return FakeResponse()

        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            with mock.patch.object(launcher.urllib.request, "urlopen",
                                   fake_urlopen), \
                    mock.patch.object(job, "run_command", return_value=0):
                self.assertTrue(job._install_llmster())
        self.assertIn("Mozilla/5.0", seen["ua"])
        # 配布物のPythonには証明書の一覧がないため、同梱のcertifiで
        # 確認する文脈を渡す（2026-12-23、Windowsで確認）。
        self.assertIsNotNone(seen["context"])

    def test_daemon_up_retries(self):
        # 導入直後の起動失敗は、待って繰り返す（2026-12-23、Windows）。
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            with mock.patch.object(job, "run_command",
                                   side_effect=[1, 1, 0]) as run, \
                    mock.patch.object(launcher.time, "sleep") as sleep:
                self.assertTrue(job._daemon_up("lms"))
            self.assertEqual(run.call_count, 3)
            self.assertEqual(sleep.call_count, 2)

    @unittest.skipIf(launcher.IS_WINDOWS, "Windows以外での確認")
    def test_child_env_path_has_sbin(self):
        # Debianのldconfigは/usr/sbinにあり、llmster導入が要求する。
        parts = launcher.child_env()["PATH"].split(os.pathsep)
        self.assertIn("/usr/sbin", parts)
        self.assertIn("/sbin", parts)

    def test_child_env_restores_library_path(self):
        # 同梱物の道筋を子プロセスへ渡すと、システムのcurlが
        # 同梱の古いOpenSSLを拾って動かなくなる。
        with unittest.mock.patch.dict(
            os.environ,
            {"LD_LIBRARY_PATH": "/bundled/_internal",
             "LD_LIBRARY_PATH_ORIG": "/usr/lib"},
        ):
            env = launcher.child_env()
        self.assertEqual(env["LD_LIBRARY_PATH"], "/usr/lib")
        self.assertNotIn("LD_LIBRARY_PATH_ORIG", env)

    def test_update_check(self):
        self.assertTrue(launcher.is_newer_version("0.4.1", "0.4.0"))
        self.assertTrue(launcher.is_newer_version("v0.5.0", "0.4.9"))
        self.assertFalse(launcher.is_newer_version("0.4.0", "0.4.0"))
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            with mock.patch.object(
                    launcher, "fetch_latest_release",
                    return_value=("99.0.0", "https://example.invalid/")):
                status = job.update_action("check")
            self.assertTrue(status["update_available"])
            job.update_action("skip", "99.0.0")
            self.assertFalse(job.update_status()["update_available"])
            self.assertTrue(job.update_status(manual=True)["update_available"])
            job.update_action("disable")
            self.assertFalse(job.update_status()["enabled"])
            again = launcher.Job(Path(tmp))
            self.assertFalse(again.settings["check_updates"])
            self.assertEqual(again.settings["skipped_update_version"], "99.0.0")
            # snapshot が固まらないこと（更新状態を含む）
            self.assertIn("update", job.snapshot())

    def test_html_has_next_actions(self):
        for text in ("セットアップを開始", "③ 翻訳を開始", "中断",
                     "④ 出力フォルダを開く", "記録をすべてコピー",
                     "PDFを翻訳", "テキストを翻訳", "訳文をコピー",
                     "論文・レポートなどの文書（PDF・テキスト）"):
            self.assertIn(text, launcher.HTML)

    def test_accept_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            ok, error = job.accept_text("This is a test.\n\nSecond paragraph.")
            self.assertTrue(ok, error)
            self.assertEqual(job.input_kind, "text")
            self.assertTrue(job.pdf_path.is_file())
            self.assertIn("Second paragraph",
                          job.pdf_path.read_text(encoding="utf-8"))
            ok, error = job.accept_text("   ")
            self.assertFalse(ok)
            self.assertIn("貼り付け", error)

    def test_accept_text_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            ok, error = job.accept_input_file(
                "note.md", "# Title\n\nBody text.".encode("utf-8"))
            self.assertTrue(ok, error)
            self.assertEqual(job.input_kind, "text")
            self.assertEqual(job.pdf_name, "note.md")
            ok, error = job.accept_input_file("note.docx", b"PK\x03\x04")
            self.assertFalse(ok)
            ok, error = job.accept_input_file(
                "note.txt", "日本語".encode("shift_jis"))
            self.assertFalse(ok)
            self.assertIn("UTF-8", error)

    def test_start_text_mode_without_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp))
            ok, error = job.start_translation(mode="text", text="")
            self.assertFalse(ok)
            self.assertIn("テキスト", error)

    def test_load_result_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = launcher.Job(root)
            out = root / "output" / "text-1"
            out.mkdir(parents=True)
            (out / "text-1_ja.md").write_text(
                "# text-1（日本語訳）\n\n<!-- model: x -->\n\n訳文です。\n",
                encoding="utf-8")
            job._load_result_text(root / "text-1.txt", out,
                                  {"target_lang": "ja"})
            self.assertEqual(job.result_text, "訳文です。")
            self.assertFalse(job.result_truncated)


class TextInputTest(unittest.TestCase):
    def test_is_text_input(self):
        self.assertTrue(translate_pdf.is_text_input(Path("a.txt")))
        self.assertTrue(translate_pdf.is_text_input(Path("a.MD")))
        self.assertFalse(translate_pdf.is_text_input(Path("a.pdf")))

    def test_read_text_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.txt"
            path.write_text("Hello.\n", encoding="utf-8")
            self.assertEqual(translate_pdf.read_text_input(path), "Hello.\n")
            path.write_bytes("日本語".encode("shift_jis"))
            with self.assertRaises(SystemExit):
                translate_pdf.read_text_input(path)
            path.write_text("  \n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                translate_pdf.read_text_input(path)


    def test_parse_bilingual_without_pages(self):
        # テキスト入力の対訳見出しには頁表示がない。
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "note_bilingual.md"
            path.write_text(
                "# note（対訳）\n\n## chunk 1\n\n### 原文\n\nHello.\n\n"
                "### 訳文\n\nこんにちは。\n", encoding="utf-8")
            chunks = check_translation.parse_bilingual(path)
            self.assertEqual(len(chunks), 1)
            self.assertEqual(chunks[0]["pages"], [1, 1])
            self.assertEqual(chunks[0]["translation"], "こんにちは。")

    def test_output_base_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = launcher.Job(Path(tmp) / "work")
            base = Path(tmp) / "out"
            job.save_settings({"output_base": str(base)})
            ok, _ = job.accept_text("Hello.")
            self.assertTrue(ok)
            self.assertEqual(job.output_dir.parent, base)
            self.assertTrue(base.is_dir())
            job.save_settings({"output_base": ""})
            self.assertEqual(job.output_dir_for("note"),
                             Path(tmp) / "work" / "output" / "note")


class PipelinePlatformTest(unittest.TestCase):
    def test_script_cmd_not_frozen(self):
        cmd = pipeline.script_cmd("translate_pdf.py")
        self.assertEqual(cmd[0], sys.executable)
        self.assertTrue(cmd[1].endswith("translate_pdf.py"))

    def test_external_env_restores_library_path(self):
        # 判定モデル切替のlmsも、同梱物の道筋を渡さない。
        with unittest.mock.patch.dict(
            os.environ,
            {"LD_LIBRARY_PATH": "/bundled/_internal",
             "LD_LIBRARY_PATH_ORIG": "/usr/lib"},
        ):
            self.assertEqual(
                pipeline.external_env()["LD_LIBRARY_PATH"], "/usr/lib")
            self.assertEqual(
                translate_pdf.external_env()["LD_LIBRARY_PATH"], "/usr/lib")

    def test_find_lms_returns_name_or_path(self):
        self.assertIn("lms", pipeline.find_lms())


if __name__ == "__main__":
    unittest.main()
