"""Core exports with lazy pipeline-module loading.

Legacy ``from core import *`` callers keep their existing behavior, while the
automation worker can import subtitle modules without initializing dubbing/TTS
modules that are outside its scope.
"""

from importlib import import_module

try:
    from .utils import *
except ImportError:
    # Keep package metadata importable before optional runtime dependencies are installed.
    pass


_PIPELINE_MODULES = {
    "_1_ytdlp",
    "_2_asr",
    "_3_1_split_nlp",
    "_3_2_split_meaning",
    "_4_1_summarize",
    "_4_2_translate",
    "_5_split_sub",
    "_6_gen_sub",
    "_7_sub_into_vid",
    "_8_1_audio_task",
    "_8_2_dub_chunks",
    "_9_refer_audio",
    "_10_gen_audio",
    "_11_merge_audio",
    "_12_dub_to_vid",
}


def __getattr__(name):
    if name in _PIPELINE_MODULES:
        module = import_module(f".{name}", __name__)
        globals()[name] = module
        return module
    if name == "cleanup":
        from .utils.onekeycleanup import cleanup

        return cleanup
    if name == "delete_dubbing_files":
        from .utils.delete_retry_dubbing import delete_dubbing_files

        return delete_dubbing_files
    raise AttributeError(name)


__all__ = [
    "ask_gpt",
    "load_key",
    "update_key",
    "get_config_path",
    "set_config_path",
    "use_config_path",
    "cleanup",
    "delete_dubbing_files",
    *_PIPELINE_MODULES,
]
