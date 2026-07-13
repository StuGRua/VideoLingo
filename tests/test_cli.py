import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from videolingo_cli.cli import build_parser, main, run
from videolingo_cli.config_context import DEFAULT_CONFIG_PATH
from videolingo_cli.models import Artifact, ExitCode, JobStatus
from videolingo_cli.service import UnavailableSubtitlePipeline

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


class FakePipeline:
    def run(self, request):
        produced = request.work_dir / "fake-produced"
        produced.mkdir(parents=True, exist_ok=True)
        video = produced / "sample video.mp4"
        source = produced / "src.srt"
        translated = produced / "trans.srt"
        video.write_bytes(b"fixture")
        source.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        translated.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
        return [
            Artifact("video", str(video), 0, ""),
            Artifact("source_subtitle", str(source), 0, ""),
            Artifact("translated_subtitle", str(translated), 0, ""),
        ]


class NoisyFailingPipeline:
    def run(self, request):
        print("pipeline progress")
        raise RuntimeError("secret-from-config")


class InterruptingPipeline:
    def run(self, request):
        raise KeyboardInterrupt


class CliTests(unittest.TestCase):
    def test_default_config_uses_repository_selection(self):
        args = build_parser().parse_args(["--url", "https://example.com/video"])
        self.assertEqual(str(DEFAULT_CONFIG_PATH), args.config)

    def test_requires_exactly_one_source(self):
        result = run([])
        self.assertEqual(ExitCode.INVALID_ARGUMENT, result.exit_code)
        self.assertEqual("invalid_argument", result.error.code)

    def test_rejects_both_sources(self):
        result = run(["--input", "video.mp4", "--url", "https://example.com/video"])
        self.assertEqual(ExitCode.INVALID_ARGUMENT, result.exit_code)

    def test_local_request_reaches_injected_service(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            media, config = root / "sample video.mp4", root / "config.yaml"
            media.write_bytes(b"fixture")
            config.write_text("target_language: Chinese\n", encoding="utf-8")
            result = run(["--input", str(media), "--config", str(config), "--work-dir", str(root / "work"), "--output-dir", str(root / "artifacts")], FakePipeline())
        self.assertEqual(ExitCode.SUCCESS, result.exit_code)
        self.assertEqual(JobStatus.COMPLETED, result.status)
        self.assertEqual("local", result.manifest.to_dict()["source"]["type"])

    def test_module_entrypoint_is_cwd_independent_and_json(self):
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(REPOSITORY_ROOT)
        with tempfile.TemporaryDirectory() as temporary_directory:
            completed = subprocess.run([sys.executable, "-m", "videolingo_cli", "--url", "not-a-url"], cwd=temporary_directory, env=environment, capture_output=True, text=True, check=False)
        payload = json.loads(completed.stdout)
        self.assertEqual(ExitCode.INVALID_ARGUMENT, completed.returncode)
        self.assertEqual("invalid_argument", payload["error"]["code"])

    def test_unavailable_pipeline_has_stable_error(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            config = root / "config.yaml"
            config.write_text("target_language: Chinese\n", encoding="utf-8")
            result = run(
                ["--url", "https://example.com/video", "--config", str(config), "--work-dir", str(root / "work"), "--output-dir", str(root / "output")],
                UnavailableSubtitlePipeline(),
            )
        self.assertEqual(ExitCode.EXECUTION_FAILED, result.exit_code)
        self.assertEqual("pipeline_unavailable", result.error.code)

    def test_pipeline_output_does_not_corrupt_json_or_leak_exception(self):
        stdout, stderr = StringIO(), StringIO()
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            config = root / "config.yaml"
            config.write_text("target_language: Chinese\n", encoding="utf-8")
            argv = ["--url", "https://example.com/video", "--config", str(config), "--work-dir", str(root / "work"), "--output-dir", str(root / "output")]
            with redirect_stdout(stdout), redirect_stderr(stderr):
                exit_code = main(argv, NoisyFailingPipeline())
        payload = json.loads(stdout.getvalue())
        self.assertEqual(ExitCode.EXECUTION_FAILED, exit_code)
        self.assertEqual("pipeline_failed", payload["error"]["code"])
        self.assertNotIn("secret-from-config", stdout.getvalue())
        self.assertIn("pipeline progress", stderr.getvalue())

    def test_interruption_preserves_job_manifest(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            config = root / "config.yaml"
            config.write_text("target_language: Chinese\n", encoding="utf-8")
            result = run(
                ["--url", "https://example.com/video", "--config", str(config), "--work-dir", str(root / "work"), "--output-dir", str(root / "output")],
                InterruptingPipeline(),
            )
        self.assertEqual(ExitCode.INTERRUPTED, result.exit_code)
        self.assertEqual(JobStatus.INTERRUPTED, result.manifest.status)
        self.assertEqual(result.job_id, result.manifest.job_id)

    def test_cli_import_does_not_initialize_core_pipeline(self):
        completed = subprocess.run(
            [sys.executable, "-c", "import sys; import videolingo_cli.cli; print('core' in sys.modules)"],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual("False", completed.stdout.strip())


if __name__ == "__main__":
    unittest.main()
