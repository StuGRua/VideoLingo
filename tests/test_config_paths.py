import importlib.util
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_config_utils():
    spec = importlib.util.spec_from_file_location("config_utils_under_test", ROOT / "core/utils/config_utils.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ConfigPathTests(unittest.TestCase):
    def test_default_and_relative_paths_are_repository_anchored(self):
        module = load_config_utils()
        self.assertEqual(ROOT / "config.yaml", module.get_config_path())
        self.assertEqual((ROOT / "fixtures/config.yaml").resolve(), module.resolve_config_path("fixtures/config.yaml"))

    def test_context_restores_previous_path(self):
        module = load_config_utils()
        original = module.get_config_path()
        with tempfile.TemporaryDirectory() as temporary_directory:
            config = Path(temporary_directory) / "config.yaml"
            config.write_text("value: 1\n", encoding="utf-8")
            with module.use_config_path(config):
                self.assertEqual(config.resolve(), module.get_config_path())
        self.assertEqual(original, module.get_config_path())

    def test_context_restores_after_exception(self):
        module = load_config_utils()
        original = module.get_config_path()
        with tempfile.TemporaryDirectory() as temporary_directory:
            config = Path(temporary_directory) / "config.yaml"
            config.write_text("value: 1\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "boom"):
                with module.use_config_path(config):
                    raise RuntimeError("boom")
        self.assertEqual(original, module.get_config_path())

    def test_parallel_contexts_do_not_observe_each_other(self):
        module = load_config_utils()
        observed = []
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            configs = []
            for value in ("first", "second"):
                config = root / f"{value}.yaml"
                config.write_text(f"value: {value}\n", encoding="utf-8")
                configs.append(config)

            def read_in_context(config):
                with module.use_config_path(config):
                    observed.extend(module.get_config_path().stem for _ in range(20))

            threads = [threading.Thread(target=read_in_context, args=(config,)) for config in configs]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertEqual(20, observed.count("first"))
        self.assertEqual(20, observed.count("second"))

if __name__ == "__main__":
    unittest.main()
