import importlib.metadata
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import fitz

from doc_pdf_sanitizer import sanitize_pdf, _sanitize_stream


class PdfSanitizerTests(unittest.TestCase):
    def test_zero_area_w_clip_removes_only_text_show(self):
        source = b"q 10 10 0 20 re W n BT /F1 12 Tf 1 0 0 1 20 20 Tm (hidden) Tj ET Q BT /F1 12 Tf (visible) Tj ET"
        cleaned, count = _sanitize_stream(source)
        self.assertEqual(count, 1)
        self.assertNotIn(b"(hidden)", cleaned)
        self.assertIn(b"(visible)", cleaned)
        self.assertIn(b"W n", cleaned)

    def test_nonzero_rect_and_curved_clip_fail_closed(self):
        for stream in (
            b"q 10 10 20 20 re W n BT (text) Tj ET Q",
            b"q 0 0 m 10 0 10 10 0 10 c W n BT (text) Tj ET Q",
        ):
            cleaned, count = _sanitize_stream(stream)
            self.assertEqual((cleaned, count), (stream, 0))

    def test_tj_is_removed_as_a_whole_and_q_restores_clip(self):
        source = b"q 0 0 10 0 re W n BT [(hidden) -120 (hidden2)] TJ ET Q BT (visible) Tj ET"
        cleaned, count = _sanitize_stream(source)
        self.assertEqual(count, 1)
        self.assertNotIn(b"hidden", cleaned)
        # Dropping a whole TJ preserves neighboring show operations; its kerning
        # number must not be reattached to a visible fragment.
        self.assertIn(b"(visible)", cleaned)

    def test_worker_preprocesses_before_babeldoc_and_cleans_temp(self):
        import server
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, "source.pdf")
            output_dir, upload_dir = server.OUTPUT_DIR, server.UPLOAD_DIR
            server.OUTPUT_DIR, server.UPLOAD_DIR = directory, directory
            task_id = "sanitizer-test"
            server.TASKS[task_id] = {"logs": []}
            order = []
            seen_cmds = []
            env_patch = patch.dict(
                os.environ,
                {"INSITUCAD_DOC_PDF_SANITIZE": "1", "INSITUCAD_BABELDOC_TIMEOUT": "600"},
            )
            def sanitize(src, dst):
                order.append("sanitize")
                self.assertEqual(src, source)
                with open(dst, "wb") as f:
                    f.write(b"sanitized")
                return {"removed_text_show_ops": 2, "changed_pages": 1}
            def run(cmd, **kwargs):
                order.append("babeldoc")
                seen_cmds.append(cmd)
                self.assertIn("_sanitized_", cmd[cmd.index("--files") + 1])
                self.assertEqual(kwargs.get("timeout"), 600.0)
                return SimpleNamespace(returncode=1, stderr="no output", stdout="")
            try:
                with env_patch, \
                     patch.object(server.doc_pdf_sanitizer, "sanitize_pdf", side_effect=sanitize), \
                     patch.object(server.subprocess, "run", side_effect=run), \
                     patch.object(server, "update_history"), \
                     patch.object(server, "_babeldoc_clipping_compat_available", return_value=False), \
                     patch.object(server, "_babeldoc_child_command", side_effect=lambda exe, args: [exe, *args]):
                    server.run_doc_task_worker(task_id, source, "upload-base", "out", "mono", {}, "zh")
                self.assertEqual(order, ["sanitize", "babeldoc"])
                self.assertFalse(any("_sanitized_" in name for name in os.listdir(directory)))
                expected_suffix = os.path.join(
                    "venv",
                    "Scripts" if os.name == "nt" else "bin",
                    "babeldoc.exe" if os.name == "nt" else "babeldoc",
                )
                self.assertTrue(seen_cmds[0][0].endswith(expected_suffix))
            finally:
                server.OUTPUT_DIR, server.UPLOAD_DIR = output_dir, upload_dir
                server.TASKS.pop(task_id, None)

    def test_babeldoc_064_child_command_bootstrap_is_optional_and_versioned(self):
        import server
        args = ["--openai", "--openai-model", "mock"]
        with patch.object(server, "_babeldoc_clipping_compat_available", return_value=False):
            self.assertEqual(server._babeldoc_child_command("babeldoc", args), ["babeldoc", *args])
        babeldoc_bin = os.path.join("venv", "Scripts" if os.name == "nt" else "bin", "babeldoc")
        expected_python = os.path.join(
            os.path.dirname(babeldoc_bin),
            "python.exe" if os.name == "nt" else "python",
        )
        with patch.object(server, "_babeldoc_clipping_compat_available", return_value=True), \
             patch.object(server.os.path, "isfile", return_value=True):
            command = server._babeldoc_child_command(babeldoc_bin, args)
        self.assertEqual(command[0], expected_python)
        self.assertEqual(command[1], "-c")
        self.assertIn("compat.install()", command[2])
        self.assertEqual(command[3:], args)

    def test_worker_keeps_default_babeldoc_flags_and_uses_child_command(self):
        import server
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, "source.pdf")
            with open(source, "wb") as f:
                f.write(b"%PDF-1.4\n")
            output_dir, upload_dir = server.OUTPUT_DIR, server.UPLOAD_DIR
            server.OUTPUT_DIR, server.UPLOAD_DIR = directory, directory
            task_id = "default-flags-test"
            server.TASKS[task_id] = {"logs": []}
            seen_cmds = []

            def run(cmd, **kwargs):
                seen_cmds.append(cmd)
                return types.SimpleNamespace(returncode=1, stderr="no output", stdout="")

            try:
                with patch.dict(os.environ, {}, clear=False), \
                     patch.object(server.subprocess, "run", side_effect=run), \
                     patch.object(server, "update_history"), \
                     patch.object(server, "_babeldoc_child_command", side_effect=lambda exe, args: [exe, *args]):
                    server.run_doc_task_worker(task_id, source, "upload-base", "out", "mono", {}, "zh")
                self.assertEqual(len(seen_cmds), 1)
                self.assertIn("--split-short-lines", seen_cmds[0])
                self.assertIn("--translate-table-text", seen_cmds[0])
                self.assertNotIn("--disable-rich-text-translate", seen_cmds[0])
            finally:
                server.OUTPUT_DIR, server.UPLOAD_DIR = output_dir, upload_dir
                server.TASKS.pop(task_id, None)

    def test_clipping_compat_version_gating_and_identity_target_ctm(self):
        runtime_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "babeldoc_runtime"))
        sys.path.insert(0, runtime_dir)
        try:
            import babeldoc_clipping_compat as compat
        finally:
            if sys.path and sys.path[0] == runtime_dir:
                sys.path.pop(0)

        with patch.object(compat.importlib.metadata, "version", side_effect=importlib.metadata.PackageNotFoundError):
            self.assertFalse(compat.install())

        with patch.object(compat.importlib.metadata, "version", return_value="0.7.0"):
            self.assertFalse(compat.install())

        calls = []

        class FakeActiveILCreater:
            def create_graphic_state(
                self,
                gs,
                include_clipping=False,
                target_ctm=None,
                clip_paths=None,
                extra_passthrough_instruction=None,
                preserve_extgstate_ctm=False,
            ):
                calls.append((gs, include_clipping, target_ctm, clip_paths))
                return "gs-obj"

            def project_native_char(self, char):
                if getattr(char, "raise_err", False):
                    raise RuntimeError("boom")
                return self.create_graphic_state(char.graphicstate)

        fake_mod = types.ModuleType("babeldoc.format.pdf.document_il.frontend.il_creater_active")
        fake_mod.ActiveILCreater = FakeActiveILCreater

        def fake_import(name):
            if name == "babeldoc.format.pdf.document_il.frontend.il_creater_active":
                return fake_mod
            raise ImportError(name)

        with patch.object(compat.importlib.metadata, "version", return_value="0.6.4"), \
             patch.object(compat.importlib, "import_module", side_effect=fake_import):
            self.assertTrue(compat.install())
            self.assertTrue(compat.install())  # idempotent

        creater = FakeActiveILCreater()
        clip = ((("m", 0.0, 0.0), ("l", 10.0, 0.0)), (2.0, 0.0, 0.0, 2.0, 100.0, 100.0), False)
        clipped_char = types.SimpleNamespace(graphicstate="g1", clip_paths=(clip,), matrix=(12, 0, 0, 12, 110, 120))
        unclipped_char = types.SimpleNamespace(graphicstate="g2", clip_paths=(), matrix=(12, 0, 0, 12, 10, 20))
        bad_char = types.SimpleNamespace(graphicstate="g3", clip_paths=(clip,), raise_err=True)

        creater.project_native_char(clipped_char)
        creater.project_native_char(unclipped_char)
        with self.assertRaises(RuntimeError):
            creater.project_native_char(bad_char)
        # Active char must be cleared even after an exception.
        creater.create_graphic_state("g4")

        self.assertEqual(
            calls,
            [
                ("g1", True, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), (clip,)),
                ("g2", False, None, None),
                ("g4", False, None, None),
            ],
        )

    def test_real_sample_babeldoc_clipping_compat(self):
        sample = os.environ.get("YOTEL_LEFT_PDF")
        babeldoc_py = os.environ.get("YOTEL_BABELDOC_PYTHON")
        if not sample or not os.path.isfile(sample) or not babeldoc_py or not os.path.isfile(babeldoc_py):
            self.skipTest("set YOTEL_LEFT_PDF and YOTEL_BABELDOC_PYTHON to run real BabelDOC 0.6.4 regression")
        runtime_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "babeldoc_runtime"))
        bootstrap = (
            "import sys; "
            f"sys.path.insert(0, {runtime_dir!r}); "
            "import babeldoc_clipping_compat as compat; "
            "assert compat.install() is True; "
            "from babeldoc.main import cli; cli()"
        )
        with tempfile.TemporaryDirectory() as directory:
            out_dir = os.path.join(directory, "out")
            work_dir = os.path.join(directory, "work")
            os.makedirs(out_dir)
            os.makedirs(work_dir)
            subprocess.run(
                [
                    babeldoc_py, "-c", bootstrap,
                    "--files", sample, "--openai", "--openai-model", "mock",
                    "--openai-base-url", "http://127.0.0.1:9/v1", "--openai-api-key", "sk",
                    "--lang-in", "en", "--lang-out", "zh", "--only-parse-generate-pdf",
                    "--skip-scanned-detection", "--no-watermark", "--pages", "8-13",
                    "--output", out_dir, "--working-dir", work_dir,
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=300,
            )
            stem = os.path.splitext(os.path.basename(sample))[0]
            out_pdf = os.path.join(out_dir, f"{stem}.no_watermark.zh.mono.pdf")
            with fitz.open(out_pdf) as doc:
                for page_no in range(7, 13):
                    txt = doc[page_no].get_text()
                    old_cn = sum(txt.count(k) for k in ("项目名称", "钉", "仅包含包括外层", "森傲", "图纸编号"))
                    self.assertEqual(old_cn, 0, f"page {page_no + 1} leaked clipped Chinese text")
                    self.assertGreaterEqual(txt.count("Project Name"), 1, f"page {page_no + 1} lost visible title")


if __name__ == "__main__":
    unittest.main()
