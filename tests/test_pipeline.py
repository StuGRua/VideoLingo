import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from videolingo_cli.cli import run
from videolingo_cli.integrity import ArtifactValidationError, sha256_file
from videolingo_cli.models import ExitCode, JobStatus
from videolingo_cli.request import CliRequest
from videolingo_cli.service import (
    PipelineInterruptedError,
    SubprocessWorkerRunner,
    SubtitlePipeline,
    WorkerExecutionError,
)
from videolingo_cli import worker as worker_module


VALID_SOURCE = "1\n00:00:00,000 --> 00:00:01,250\nHello world\n"
VALID_TRANSLATION = "1\n00:00:00,000 --> 00:00:01,250\n你好，世界\n"


class FakeWorker:
    def __init__(self, mode="success"):
        self.mode = mode
        self.calls = 0

    def run(self, request, workspace):
        self.calls += 1
        output = workspace / "output"
        output.mkdir(parents=True, exist_ok=True)
        if self.mode == "failure":
            raise RuntimeError("fake worker failed")
        if self.mode == "interrupt":
            (output / "partial.tmp").write_text("partial", encoding="utf-8")
            raise PipelineInterruptedError("fake interruption")

        video = output / "原始 video.mp4"
        video.write_bytes(b"video-fixture")
        (output / "input_manifest.json").write_text(
            json.dumps({"path": "output/原始 video.mp4", "type": "video"}, ensure_ascii=False),
            encoding="utf-8",
        )
        if self.mode != "missing_srt":
            if self.mode == "bad_srt":
                source = "not an srt"
            elif self.mode == "empty_srt":
                source = ""
            else:
                source = VALID_SOURCE
            (output / "src.srt").write_text(source, encoding="utf-8")
        (output / "trans.srt").write_text(VALID_TRANSLATION, encoding="utf-8")
        (output / "封面 image.jpg").write_bytes(b"cover-fixture")


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name) / "Unicode 工作区"
        self.root.mkdir()
        self.video = self.root / "输入 video.mp4"
        self.config = self.root / "配置 config.yaml"
        self.video.write_bytes(b"input-fixture")
        self.config.write_text("target_language: Chinese\n", encoding="utf-8")
        self.work = self.root / "work dir"
        self.output = self.root / "output dir"

    def tearDown(self):
        self.temporary_directory.cleanup()

    def argv(self):
        return [
            "--input",
            str(self.video),
            "--config",
            str(self.config),
            "--work-dir",
            str(self.work),
            "--output-dir",
            str(self.output),
        ]

    def test_success_publishes_versioned_manifest_and_verified_artifacts(self):
        worker = FakeWorker()
        result = run(self.argv(), SubtitlePipeline(worker))

        self.assertEqual(ExitCode.SUCCESS, result.exit_code)
        payload = json.loads((self.output / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(1, payload["schema_version"])
        self.assertEqual(JobStatus.COMPLETED.value, payload["status"])
        self.assertEqual({"video", "source_subtitle", "translated_subtitle", "cover"}, {item["role"] for item in payload["artifacts"]})
        for artifact in payload["artifacts"]:
            path = Path(artifact["path"])
            self.assertEqual(path.stat().st_size, artifact["size_bytes"])
            self.assertEqual(sha256_file(path), artifact["sha256"])
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("target_language: Chinese", serialized)

    def test_completed_same_fingerprint_is_reused_without_worker(self):
        worker = FakeWorker()
        pipeline = SubtitlePipeline(worker)
        first = run(self.argv(), pipeline)
        second = run(self.argv(), pipeline)

        self.assertEqual(ExitCode.SUCCESS, first.exit_code)
        self.assertEqual(ExitCode.SUCCESS, second.exit_code)
        self.assertEqual(1, worker.calls)
        self.assertIn("reused", second.message)

    def test_unsupported_persisted_manifest_schema_is_a_conflict(self):
        worker = FakeWorker()
        pipeline = SubtitlePipeline(worker)
        first = run(self.argv(), pipeline)
        manifest_path = self.output / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["schema_version"] = 2
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        second = run(self.argv(), pipeline)

        self.assertEqual(ExitCode.SUCCESS, first.exit_code)
        self.assertEqual(ExitCode.CONFLICT, second.exit_code)
        self.assertEqual("job_conflict", second.error.code)
        self.assertEqual(1, worker.calls)

    def test_changed_configuration_conflicts_without_overwrite(self):
        worker = FakeWorker()
        pipeline = SubtitlePipeline(worker)
        first = run(self.argv(), pipeline)
        original_manifest = (self.output / "manifest.json").read_bytes()
        self.config.write_text("target_language: Japanese\n", encoding="utf-8")
        second = run(self.argv(), pipeline)

        self.assertEqual(ExitCode.SUCCESS, first.exit_code)
        self.assertEqual(ExitCode.CONFLICT, second.exit_code)
        self.assertEqual("job_conflict", second.error.code)
        self.assertEqual(original_manifest, (self.output / "manifest.json").read_bytes())
        self.assertEqual(1, worker.calls)

    def test_failure_is_persisted_and_same_fingerprint_can_resume(self):
        failed = run(self.argv(), SubtitlePipeline(FakeWorker("failure")))
        state = json.loads((self.work / "job_state.json").read_text(encoding="utf-8"))
        resumed = run(self.argv(), SubtitlePipeline(FakeWorker()))

        self.assertEqual(ExitCode.EXECUTION_FAILED, failed.exit_code)
        self.assertEqual(JobStatus.FAILED.value, state["status"])
        self.assertEqual(ExitCode.SUCCESS, resumed.exit_code)

    def test_interruption_is_persisted_and_resumable(self):
        interrupted = run(self.argv(), SubtitlePipeline(FakeWorker("interrupt")))
        state = json.loads((self.work / "job_state.json").read_text(encoding="utf-8"))
        resumed = run(self.argv(), SubtitlePipeline(FakeWorker()))

        self.assertEqual(ExitCode.INTERRUPTED, interrupted.exit_code)
        self.assertEqual(JobStatus.INTERRUPTED.value, state["status"])
        self.assertEqual(ExitCode.SUCCESS, resumed.exit_code)

    def test_missing_or_bad_srt_never_completes(self):
        for mode in ("missing_srt", "empty_srt", "bad_srt"):
            with self.subTest(mode=mode):
                work = self.root / mode / "work"
                output = self.root / mode / "output"
                argv = self.argv()
                argv[argv.index(str(self.work))] = str(work)
                argv[argv.index(str(self.output))] = str(output)
                result = run(argv, SubtitlePipeline(FakeWorker(mode)))
                self.assertEqual(ExitCode.EXECUTION_FAILED, result.exit_code)
                self.assertFalse((output / "manifest.json").exists())

    def test_staging_is_fully_validated_before_output_replacement(self):
        with patch(
            "videolingo_cli.application._validate_completed_manifest",
            side_effect=ArtifactValidationError("staging corruption"),
        ):
            result = run(self.argv(), SubtitlePipeline(FakeWorker()))

        self.assertEqual(ExitCode.EXECUTION_FAILED, result.exit_code)
        self.assertFalse(self.output.exists())
        self.assertEqual([], list(self.output.parent.glob(f".{self.output.name}.*.staging")))

    def test_url_source_reaches_fake_worker_without_network(self):
        worker = FakeWorker()
        argv = self.argv()
        argv[0:2] = ["--url", "https://example.com/视频?id=1"]
        result = run(argv, SubtitlePipeline(worker))

        self.assertEqual(ExitCode.SUCCESS, result.exit_code)
        self.assertEqual("url", result.manifest.source.type.value)
        self.assertEqual(1, worker.calls)

    def test_subprocess_worker_uses_private_config_copy(self):
        request = CliRequest.create(
            str(self.video), None, str(self.config), str(self.work), str(self.output)
        )
        workspace = self.work / "worker"
        workspace.mkdir(parents=True)
        original = self.config.read_bytes()
        observed = {}

        def successful_process(command, **options):
            private_config = Path(command[command.index("--config") + 1])
            observed["config"] = private_config.read_bytes()
            return SimpleNamespace(returncode=0)

        with patch("videolingo_cli.service.subprocess.run", side_effect=successful_process) as process:
            SubprocessWorkerRunner().run(request, workspace)

        private_config = workspace / ".videolingo-config.yaml"
        self.assertEqual(original, observed["config"])
        self.assertFalse(private_config.exists())
        self.assertEqual(original, self.config.read_bytes())
        command = process.call_args.args[0]
        self.assertEqual(str(private_config), command[command.index("--config") + 1])
        self.assertEqual(subprocess.STDOUT, process.call_args.kwargs["stderr"])
        self.assertEqual(str(workspace / "worker.log"), process.call_args.kwargs["stdout"].name)

    def test_private_config_anchors_relative_model_dir_to_external_config(self):
        external = self.root / "external config"
        external.mkdir()
        config = external / "config.yaml"
        original = b"model_dir: './_model_cache'\ntarget_language: Chinese\n"
        config.write_bytes(original)
        request = CliRequest.create(
            str(self.video), None, str(config), str(self.work), str(self.output)
        )
        workspace = self.work / "worker"
        workspace.mkdir(parents=True)
        observed = {}

        def successful_process(command, **options):
            private_config = Path(command[command.index("--config") + 1])
            observed["config"] = private_config.read_text(encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with patch("videolingo_cli.service.subprocess.run", side_effect=successful_process):
            SubprocessWorkerRunner().run(request, workspace)

        expected = (external / "_model_cache").resolve().as_posix()
        self.assertIn(f'model_dir: "{expected}"', observed["config"])
        self.assertFalse((workspace / ".videolingo-config.yaml").exists())
        self.assertEqual(original, config.read_bytes())

    def test_private_worker_config_is_removed_on_every_subprocess_outcome(self):
        outcomes = [
            ("nonzero", SimpleNamespace(returncode=4), WorkerExecutionError),
            ("interrupt", KeyboardInterrupt(), KeyboardInterrupt),
            ("startup_error", OSError("cannot start worker"), OSError),
        ]
        for name, outcome, expected_error in outcomes:
            with self.subTest(name=name):
                workspace = self.work / name
                workspace.mkdir(parents=True)
                request = CliRequest.create(
                    str(self.video), None, str(self.config), str(workspace), str(self.output)
                )
                if isinstance(outcome, BaseException):
                    process = patch("videolingo_cli.service.subprocess.run", side_effect=outcome)
                else:
                    process = patch("videolingo_cli.service.subprocess.run", return_value=outcome)
                with process, self.assertRaises(expected_error):
                    SubprocessWorkerRunner().run(request, workspace)
                self.assertFalse((workspace / ".videolingo-config.yaml").exists())

    def test_nested_worker_noise_stays_out_of_cli_stdout_and_in_worker_log(self):
        argv = self.argv()
        code = (
            "from videolingo_cli.cli import main\n"
            "from videolingo_cli.service import SubprocessWorkerRunner, SubtitlePipeline\n"
            f"argv = {argv!r}\n"
            "pipeline = SubtitlePipeline(SubprocessWorkerRunner('tests.noisy_worker_fixture'))\n"
            "raise SystemExit(main(argv, pipeline))\n"
        )
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=self.root,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        payload = json.loads(completed.stdout)
        self.assertEqual(ExitCode.EXECUTION_FAILED, completed.returncode)
        self.assertEqual("pipeline_failed", payload["error"]["code"])
        self.assertNotIn("worker stdout diagnostic", completed.stdout)
        self.assertEqual(1, len(completed.stdout.strip().splitlines()))
        worker_log = (self.work / "worker" / "worker.log").read_text(encoding="utf-8")
        self.assertIn("worker stdout diagnostic", worker_log)
        self.assertIn("worker stderr diagnostic", worker_log)
        self.assertIn("RuntimeError: worker traceback diagnostic", worker_log)

    def test_worker_main_writes_traceback_to_stderr_on_failure(self):
        stderr = StringIO()
        argv = [
            "--source-type",
            "url",
            "--source",
            "https://example.com/video",
            "--config",
            str(self.config),
            "--workspace",
            str(self.work),
        ]
        with patch.object(worker_module, "run_worker", side_effect=RuntimeError("diagnostic failure")):
            with redirect_stderr(stderr):
                exit_code = worker_module.main(argv)

        self.assertEqual(1, exit_code)
        self.assertIn("Traceback", stderr.getvalue())
        self.assertIn("RuntimeError: diagnostic failure", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
