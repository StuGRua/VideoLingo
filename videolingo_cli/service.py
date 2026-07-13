import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .config_context import REPOSITORY_ROOT
from .integrity import sha256_file, validate_readable_file
from .models import Artifact


VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv"}
COVER_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MODEL_DIR_LINE = re.compile(r"^(model_dir\s*:\s*)(.*?)(\r?\n)?$")


class PipelineUnavailableError(RuntimeError):
    pass


class PipelineInterruptedError(RuntimeError):
    pass


class WorkerExecutionError(RuntimeError):
    pass


class WorkerRunner:
    def run(self, request, workspace):
        raise NotImplementedError


class SubprocessWorkerRunner(WorkerRunner):
    def __init__(self, worker_module="videolingo_cli.worker"):
        self.worker_module = worker_module

    def run(self, request, workspace):
        worker_config = Path(workspace) / ".videolingo-config.yaml"
        try:
            _write_private_worker_config(request.config_path, worker_config)
            environment = os.environ.copy()
            environment["PYTHONIOENCODING"] = "utf-8"
            existing_python_path = environment.get("PYTHONPATH")
            environment["PYTHONPATH"] = os.pathsep.join(
                value for value in (str(REPOSITORY_ROOT), existing_python_path) if value
            )
            command = [
                sys.executable,
                "-m",
                self.worker_module,
                "--source-type",
                request.source.type.value,
                "--source",
                request.source.value,
                "--config",
                str(worker_config),
                "--workspace",
                str(workspace),
            ]
            log_path = Path(workspace) / "worker.log"
            with log_path.open("ab") as worker_log:
                completed = subprocess.run(
                    command,
                    cwd=workspace,
                    env=environment,
                    stdout=worker_log,
                    stderr=subprocess.STDOUT,
                    check=False,
                )
        finally:
            worker_config.unlink(missing_ok=True)
        if completed.returncode == 130:
            raise PipelineInterruptedError("Subtitle worker was interrupted")
        if completed.returncode != 0:
            raise WorkerExecutionError("Subtitle worker execution failed")


def _write_private_worker_config(source, destination):
    """Copy config while anchoring relative model_dir to the source config."""
    source = Path(source).resolve()
    destination = Path(destination)
    lines = source.read_text(encoding="utf-8").splitlines(keepends=True)
    rewritten = []
    changed = False
    for line in lines:
        match = MODEL_DIR_LINE.match(line)
        if not match:
            rewritten.append(line)
            continue
        raw_value, suffix = _yaml_scalar_and_suffix(match.group(2))
        model_dir = Path(raw_value).expanduser()
        if model_dir.is_absolute():
            rewritten.append(line)
            continue
        absolute = (source.parent / model_dir).resolve().as_posix()
        rewritten.append(
            f"{match.group(1)}{json.dumps(absolute, ensure_ascii=False)}{suffix}{match.group(3) or ''}"
        )
        changed = True

    destination.parent.mkdir(parents=True, exist_ok=True)
    if not changed:
        shutil.copy2(source, destination)
        return
    temporary = destination.with_name(f".{destination.name}.tmp")
    try:
        temporary.write_text("".join(rewritten), encoding="utf-8")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def _yaml_scalar_and_suffix(value):
    value = value.strip()
    if value.startswith(("'", '"')):
        quote = value[0]
        end = value.rfind(quote)
        if end <= 0:
            raise ValueError("Invalid quoted model_dir in configuration")
        scalar = value[1:end]
        if quote == "'":
            scalar = scalar.replace("''", "'")
        else:
            scalar = json.loads(value[: end + 1])
        return scalar, value[end + 1 :]
    scalar, separator, comment = value.partition(" #")
    return scalar.strip(), f" #{comment}" if separator else ""


class SubtitlePipeline:
    """Run the legacy subtitle stages behind an isolated worker boundary."""

    def __init__(self, worker_runner=None):
        self.worker_runner = worker_runner or SubprocessWorkerRunner()

    def run(self, request):
        workspace = request.work_dir / "worker"
        workspace.mkdir(parents=True, exist_ok=True)
        self.worker_runner.run(request, workspace)
        return discover_worker_artifacts(workspace)


class UnavailableSubtitlePipeline(SubtitlePipeline):
    def run(self, request):
        raise PipelineUnavailableError(
            "Subtitle pipeline execution is not available in the CLI foundation release"
        )


def discover_worker_artifacts(workspace):
    workspace = Path(workspace).resolve()
    output = workspace / "output"
    source_subtitle = validate_readable_file(output / "src.srt")
    translated_subtitle = validate_readable_file(output / "trans.srt")
    video = _manifest_video(workspace, output)
    if video is None:
        candidates = [path for path in output.iterdir() if path.suffix.lower() in VIDEO_SUFFIXES]
        if len(candidates) != 1:
            raise WorkerExecutionError("Worker must produce exactly one original video")
        video = candidates[0]

    paths = [
        ("video", validate_readable_file(video)),
        ("source_subtitle", source_subtitle),
        ("translated_subtitle", translated_subtitle),
    ]
    covers = sorted(path for path in output.iterdir() if path.suffix.lower() in COVER_SUFFIXES)
    if covers:
        paths.append(("cover", validate_readable_file(covers[0])))
    return [_artifact(role, path) for role, path in paths]


def _manifest_video(workspace, output):
    manifest_path = output / "input_manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8")).get("path")
    except (OSError, ValueError):
        return None
    if not value:
        return None
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = workspace / candidate
    candidate = candidate.resolve()
    try:
        candidate.relative_to(workspace)
    except ValueError as exc:
        raise WorkerExecutionError("Worker media path escapes its workspace") from exc
    return candidate if candidate.parent == output and candidate.suffix.lower() in VIDEO_SUFFIXES else None


def _artifact(role, path):
    path = Path(path).resolve()
    return Artifact(role, str(path), path.stat().st_size, sha256_file(path))
