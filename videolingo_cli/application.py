import hashlib
import json
import shutil
from pathlib import Path

from .config_context import use_config_path
from .integrity import ArtifactValidationError, sha256_file, validate_readable_file, validate_srt
from .models import SCHEMA_VERSION, Artifact, CliResult, ExitCode, JobManifest, JobStatus, StructuredError
from .service import PipelineInterruptedError, PipelineUnavailableError


STATE_FILENAME = "job_state.json"
MANIFEST_FILENAME = "manifest.json"
REQUIRED_ROLES = {"video", "source_subtitle", "translated_subtitle"}
ROLE_FILENAMES = {"source_subtitle": "src.srt", "translated_subtitle": "trans.srt"}


class JobConflictError(RuntimeError):
    pass


def execute(request, pipeline):
    job_id = None
    manifest = None
    state_path = request.work_dir / STATE_FILENAME
    previous_state = None

    try:
        request.work_dir.mkdir(parents=True, exist_ok=True)
        fingerprints = _fingerprints(request)
        job_id = fingerprints["request"][:32]
        manifest = _new_manifest(request, job_id, fingerprints)
        previous_state = _read_manifest(state_path)
        _ensure_compatible(previous_state, manifest)
        reusable = _read_reusable_output(request.output_dir, manifest)
        if reusable:
            _write_manifest(state_path, reusable)
            return CliResult(
                JobStatus.COMPLETED,
                ExitCode.SUCCESS,
                "Subtitle pipeline result reused",
                job_id,
                reusable,
            )
        if request.output_dir.exists() and any(request.output_dir.iterdir()):
            raise JobConflictError("Output directory contains an incomplete or unrelated result")

        manifest.status = JobStatus.RUNNING
        _write_manifest(state_path, manifest)
        with use_config_path(request.config_path):
            produced = pipeline.run(request)
        manifest.artifacts = _publish(
            request.output_dir,
            request.work_dir,
            manifest,
            produced,
        )
        _validate_completed_manifest(manifest, request.output_dir)
        _write_manifest(state_path, manifest)
        return CliResult(
            JobStatus.COMPLETED,
            ExitCode.SUCCESS,
            "Subtitle pipeline completed",
            job_id,
            manifest,
        )
    except JobConflictError as exc:
        error = StructuredError("job_conflict", str(exc))
        return CliResult(JobStatus.FAILED, ExitCode.CONFLICT, error.message, job_id, previous_state, error)
    except PipelineUnavailableError as exc:
        error = StructuredError("pipeline_unavailable", str(exc))
    except (KeyboardInterrupt, PipelineInterruptedError):
        error = StructuredError("interrupted", "Execution interrupted")
        if manifest is not None:
            manifest.status = JobStatus.INTERRUPTED
            manifest.error = error
            _write_manifest(state_path, manifest)
        return CliResult(JobStatus.INTERRUPTED, ExitCode.INTERRUPTED, error.message, job_id, manifest, error)
    except Exception:
        error = StructuredError("pipeline_failed", "Subtitle pipeline execution failed")

    if manifest is not None:
        manifest.status = JobStatus.FAILED
        manifest.error = error
        _write_manifest(state_path, manifest)
    return CliResult(JobStatus.FAILED, ExitCode.EXECUTION_FAILED, error.message, job_id, manifest, error)


def _fingerprints(request):
    if request.source.type.value == "local":
        input_fingerprint = sha256_file(request.source.value)
    else:
        input_fingerprint = hashlib.sha256(request.source.value.encode("utf-8")).hexdigest()
    config_fingerprint = sha256_file(request.config_path)
    request_value = json.dumps(
        {"input": input_fingerprint, "config": config_fingerprint},
        sort_keys=True,
        separators=(",", ":"),
    )
    return {
        "input": input_fingerprint,
        "config": config_fingerprint,
        "request": hashlib.sha256(request_value.encode("utf-8")).hexdigest(),
    }


def _new_manifest(request, job_id, fingerprints):
    return JobManifest(
        job_id=job_id,
        source=request.source,
        config_path=str(request.config_path),
        work_dir=str(request.work_dir),
        output_dir=str(request.output_dir),
        input_fingerprint=fingerprints["input"],
        config_fingerprint=fingerprints["config"],
        request_fingerprint=fingerprints["request"],
    )


def _ensure_compatible(previous, current):
    if previous is None:
        return
    if previous.request_fingerprint != current.request_fingerprint:
        raise JobConflictError("Work directory belongs to a different input or configuration")
    if Path(previous.output_dir).resolve() != Path(current.output_dir).resolve():
        raise JobConflictError("Work directory belongs to a different output directory")


def _read_reusable_output(output_dir, expected):
    manifest_path = output_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        return None
    manifest = _read_manifest(manifest_path)
    if manifest.request_fingerprint != expected.request_fingerprint:
        raise JobConflictError("Output directory belongs to a different input or configuration")
    try:
        _validate_completed_manifest(manifest, output_dir)
    except (ArtifactValidationError, OSError, ValueError) as exc:
        raise JobConflictError("Existing output manifest is incomplete or invalid") from exc
    return manifest


def _publish(output_dir, allowed_root, manifest, produced):
    by_role = {}
    for artifact in produced:
        if artifact.role in by_role:
            raise ArtifactValidationError(f"Duplicate artifact role: {artifact.role}")
        by_role[artifact.role] = artifact
    missing = REQUIRED_ROLES - set(by_role)
    if missing:
        raise ArtifactValidationError(f"Missing required artifacts: {', '.join(sorted(missing))}")

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = output_dir.parent / f".{output_dir.name}.{manifest.job_id}.staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    published = []
    allowed_root = Path(allowed_root).resolve()
    try:
        for role in ("video", "source_subtitle", "translated_subtitle", "cover"):
            candidate = by_role.get(role)
            if candidate is None:
                continue
            source = Path(candidate.path).resolve()
            try:
                source.relative_to(allowed_root)
            except ValueError as exc:
                raise ArtifactValidationError(
                    "Pipeline artifact path is outside the work directory"
                ) from exc
            if role.endswith("subtitle"):
                validate_srt(source)
            else:
                validate_readable_file(source)
            filename = ROLE_FILENAMES.get(role, source.name)
            destination = staging / filename
            shutil.copy2(source, destination)
            published.append(
                Artifact(
                    role,
                    str((output_dir / filename).resolve()),
                    destination.stat().st_size,
                    sha256_file(destination),
                )
            )
        manifest.artifacts = published
        manifest.status = JobStatus.COMPLETED
        _write_manifest(staging / MANIFEST_FILENAME, manifest)
        staged_manifest = _read_manifest(staging / MANIFEST_FILENAME)
        _validate_completed_manifest(
            staged_manifest,
            output_dir,
            physical_dir=staging,
        )
        if output_dir.exists():
            output_dir.rmdir()
        staging.replace(output_dir)
        return published
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _validate_completed_manifest(manifest, output_dir, physical_dir=None):
    if manifest.schema_version != SCHEMA_VERSION:
        raise ArtifactValidationError("Manifest schema version is unsupported")
    if manifest.status != JobStatus.COMPLETED:
        raise ArtifactValidationError("Manifest is not completed")
    roles = {artifact.role for artifact in manifest.artifacts}
    if not REQUIRED_ROLES.issubset(roles):
        raise ArtifactValidationError("Manifest is missing required artifacts")
    root = output_dir.resolve()
    physical_root = Path(physical_dir).resolve() if physical_dir else root
    for artifact in manifest.artifacts:
        logical_path = Path(artifact.path).resolve()
        if logical_path.parent != root:
            raise ArtifactValidationError("Artifact path is outside the output directory")
        path = physical_root / logical_path.name
        if artifact.role.endswith("subtitle"):
            validate_srt(path)
        else:
            validate_readable_file(path)
        if path.stat().st_size != artifact.size_bytes or sha256_file(path) != artifact.sha256:
            raise ArtifactValidationError(f"Artifact digest mismatch: {path}")


def _read_manifest(path):
    path = Path(path)
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Unsupported manifest schema version")
        return JobManifest.from_dict(value)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise JobConflictError(f"Invalid persisted job data: {path}") from exc


def _write_manifest(path, manifest):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)
