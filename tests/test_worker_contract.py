import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import core
from core.asr_backend.hf_mirror import ping_succeeds

from videolingo_cli.worker import _prepare_input, _valid_input_manifest


ROOT = Path(__file__).resolve().parents[1]


class FakeYtDlp:
    def __init__(self):
        self.options = None

    def download_video_ytdlp(self, source, **options):
        self.options = options


class WorkerContractTests(unittest.TestCase):
    def test_hf_ping_discards_non_utf8_output_without_text_decoding(self):
        def fake_run(command, **options):
            self.assertNotIn("text", options)
            self.assertNotIn("encoding", options)
            self.assertNotIn("capture_output", options)
            self.assertIs(options["stdout"], __import__("subprocess").DEVNULL)
            self.assertIs(options["stderr"], __import__("subprocess").DEVNULL)
            return SimpleNamespace(returncode=0, stdout=b"\xd5")

        with patch("core.asr_backend.hf_mirror.subprocess.run", side_effect=fake_run):
            self.assertTrue(ping_succeeds("huggingface.co"))

    def test_hf_ping_failure_is_bounded_and_nonfatal(self):
        failures = [
            OSError("ping executable unavailable"),
            __import__("subprocess").TimeoutExpired(["ping"], 5),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                with patch("core.asr_backend.hf_mirror.subprocess.run", side_effect=failure) as run:
                    self.assertFalse(ping_succeeds("huggingface.co"))
                    self.assertEqual(5, run.call_args.kwargs["timeout"])

    def test_url_worker_disables_global_ytdlp_upgrade(self):
        worker = FakeYtDlp()
        with tempfile.TemporaryDirectory() as temporary_directory:
            previous = Path.cwd()
            try:
                os.chdir(temporary_directory)
                _prepare_input("url", "https://example.com/video", worker, lambda _: "1080")
            finally:
                os.chdir(previous)

        self.assertEqual({"resolution": "1080", "update": False}, worker.options)

    def test_input_manifest_cannot_escape_worker_output(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            workspace = Path(temporary_directory)
            output = workspace / "output"
            output.mkdir()
            outside = workspace / "outside.mp4"
            outside.write_bytes(b"video")
            (output / "input_manifest.json").write_text(
                json.dumps({"path": str(outside), "type": "video"}),
                encoding="utf-8",
            )
            previous = Path.cwd()
            try:
                os.chdir(workspace)
                with self.assertRaisesRegex(RuntimeError, "escapes"):
                    _valid_input_manifest(output)
            finally:
                os.chdir(previous)

    def test_worker_source_only_references_subtitle_stages(self):
        tree = ast.parse((ROOT / "videolingo_cli/worker.py").read_text(encoding="utf-8"))
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        }
        self.assertFalse(
            any(name.startswith(("_7_", "_8_", "_9_", "_10_", "_11_", "_12_")) for name in imported)
        )
        source = (ROOT / "videolingo_cli/worker.py").read_text(encoding="utf-8")
        self.assertIn("align_timestamp_main(include_audio=False)", source)

    def test_legacy_core_exports_remain_available(self):
        required = {
            "cleanup",
            "delete_dubbing_files",
            "_1_ytdlp",
            "_6_gen_sub",
            "_7_sub_into_vid",
            "_8_1_audio_task",
            "_12_dub_to_vid",
        }
        self.assertTrue(required.issubset(set(core.__all__)))
        self.assertIn(
            "from core.subtitle_trim import check_len_then_trim",
            (ROOT / "core/_8_1_audio_task.py").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "def align_timestamp_main(include_audio=True):",
            (ROOT / "core/_6_gen_sub.py").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "def download_video_ytdlp(url, save_path='output', resolution='1080', update=True):",
            (ROOT / "core/_1_ytdlp.py").read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
