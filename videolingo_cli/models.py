from dataclasses import asdict, dataclass, field
from enum import Enum, IntEnum

SCHEMA_VERSION = 1


class ExitCode(IntEnum):
    SUCCESS = 0
    INVALID_ARGUMENT = 2
    CONFLICT = 3
    EXECUTION_FAILED = 4
    INTERRUPTED = 130


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class SourceType(str, Enum):
    LOCAL = "local"
    URL = "url"


@dataclass(frozen=True)
class Source:
    type: SourceType
    value: str


@dataclass(frozen=True)
class Artifact:
    role: str
    path: str
    size_bytes: int
    sha256: str

    @classmethod
    def from_dict(cls, value):
        return cls(**value)


@dataclass(frozen=True)
class StructuredError:
    code: str
    message: str
    details: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value):
        return cls(**value) if value else None


@dataclass
class JobManifest:
    job_id: str
    source: Source
    config_path: str
    work_dir: str
    output_dir: str
    input_fingerprint: str = ""
    config_fingerprint: str = ""
    request_fingerprint: str = ""
    status: JobStatus = JobStatus.PENDING
    artifacts: list = field(default_factory=list)
    error: StructuredError = None
    schema_version: int = SCHEMA_VERSION

    def to_dict(self):
        return _serialize(asdict(self))

    @classmethod
    def from_dict(cls, value):
        data = dict(value)
        data["source"] = Source(SourceType(data["source"]["type"]), data["source"]["value"])
        data["status"] = JobStatus(data["status"])
        data["artifacts"] = [Artifact.from_dict(item) for item in data.get("artifacts", [])]
        data["error"] = StructuredError.from_dict(data.get("error"))
        return cls(**data)


@dataclass(frozen=True)
class CliResult:
    status: JobStatus
    exit_code: int
    message: str
    job_id: str = None
    manifest: JobManifest = None
    error: StructuredError = None
    schema_version: int = SCHEMA_VERSION

    def to_dict(self):
        return _serialize(asdict(self))


def _serialize(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    return value
