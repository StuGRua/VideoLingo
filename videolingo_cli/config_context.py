import threading
from contextlib import contextmanager
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = REPOSITORY_ROOT / "config.yaml"

_config_path = DEFAULT_CONFIG_PATH
_path_lock = threading.RLock()
_context_lock = threading.RLock()


def resolve_config_path(path):
    """Resolve config paths independently of the process working directory."""
    resolved = Path(path).expanduser()
    if not resolved.is_absolute():
        resolved = REPOSITORY_ROOT / resolved
    return resolved.resolve()


def get_config_path():
    with _path_lock:
        return _config_path


def set_config_path(path):
    resolved = resolve_config_path(path)
    if not resolved.is_file():
        raise FileNotFoundError(f"Configuration file not found: {resolved}")
    global _config_path
    with _context_lock, _path_lock:
        _config_path = resolved
    return resolved


@contextmanager
def use_config_path(path):
    """Temporarily select a config while serializing process-wide contexts."""
    resolved = resolve_config_path(path)
    if not resolved.is_file():
        raise FileNotFoundError(f"Configuration file not found: {resolved}")

    global _config_path
    with _context_lock:
        with _path_lock:
            previous = _config_path
            _config_path = resolved
        try:
            yield resolved
        finally:
            with _path_lock:
                _config_path = previous
