from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .config_context import DEFAULT_CONFIG_PATH, REPOSITORY_ROOT
from .models import Source, SourceType

DEFAULT_WORK_DIR = REPOSITORY_ROOT / "runtime"
DEFAULT_OUTPUT_DIR = DEFAULT_WORK_DIR / "output"


class RequestValidationError(ValueError):
    pass


def resolve_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = REPOSITORY_ROOT / path
    return path.resolve()


@dataclass(frozen=True)
class CliRequest:
    source: Source
    config_path: Path
    work_dir: Path
    output_dir: Path

    @classmethod
    def create(cls, input_path, url, config, work_dir, output_dir):
        if bool(input_path) == bool(url):
            raise RequestValidationError("Exactly one of --input or --url is required")

        if input_path:
            local_path = resolve_path(input_path)
            if not local_path.is_file():
                raise RequestValidationError(f"Input file not found: {local_path}")
            source = Source(SourceType.LOCAL, str(local_path))
        else:
            normalized_url = (url or "").strip()
            parsed = urlparse(normalized_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise RequestValidationError("--url must be an absolute HTTP(S) URL")
            source = Source(SourceType.URL, normalized_url)

        config_path = resolve_path(config)
        if not config_path.is_file():
            raise RequestValidationError(f"Configuration file not found: {config_path}")
        resolved_work_dir = resolve_path(work_dir)
        resolved_output_dir = resolve_path(output_dir)
        for label, path in (("Work directory", resolved_work_dir), ("Output directory", resolved_output_dir)):
            if path.exists() and not path.is_dir():
                raise RequestValidationError(f"{label} is not a directory: {path}")
        return cls(source, config_path, resolved_work_dir, resolved_output_dir)
