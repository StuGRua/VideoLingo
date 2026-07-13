import hashlib
import re
from pathlib import Path


SRT_TIMESTAMP = re.compile(
    r"^\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}$"
)


class ArtifactValidationError(ValueError):
    pass


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_readable_file(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size <= 0:
        raise ArtifactValidationError(f"Missing or empty artifact: {path}")
    try:
        with path.open("rb") as file:
            file.read(1)
    except OSError as exc:
        raise ArtifactValidationError(f"Unreadable artifact: {path}") from exc
    return path


def validate_srt(path):
    path = validate_readable_file(path)
    try:
        content = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    except UnicodeError as exc:
        raise ArtifactValidationError(f"Subtitle is not UTF-8: {path}") from exc

    blocks = re.split(r"\n\s*\n", content)
    if not blocks:
        raise ArtifactValidationError(f"Subtitle has no entries: {path}")
    for block in blocks:
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdigit():
            raise ArtifactValidationError(f"Invalid SRT entry: {path}")
        if not SRT_TIMESTAMP.fullmatch(lines[1].strip()):
            raise ArtifactValidationError(f"Invalid SRT timestamp: {path}")
        if not any(line.strip() for line in lines[2:]):
            raise ArtifactValidationError(f"Empty SRT text: {path}")
    return path
