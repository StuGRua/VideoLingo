# use try-except to avoid error when installing
try:
    from .ask_gpt import ask_gpt
    from .decorator import except_handler, check_file_exists
    from .config_utils import (
        get_config_path,
        get_joiner,
        load_key,
        set_config_path,
        update_key,
        use_config_path,
    )
    from rich import print as rprint
except ImportError:
    pass


def check_cancel():
    """Cooperative cancellation hook for long-running core loops.

    Imports lazily to avoid coupling core scripts to the Streamlit-side
    TaskRunner. Becomes a no-op when no runner is active (CLI usage).
    """
    try:
        from core.st_utils.task_runner import TaskRunner
    except Exception:
        return
    TaskRunner.check_cancel()


__all__ = [
    "ask_gpt",
    "except_handler",
    "check_file_exists",
    "load_key",
    "update_key",
    "rprint",
    "get_joiner",
    "get_config_path",
    "set_config_path",
    "use_config_path",
    "check_cancel",
]
