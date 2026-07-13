import runpy
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    def test_setup_discovers_cli_and_core_packages(self):
        with patch("setuptools.setup") as setup:
            runpy.run_path(str(ROOT / "setup.py"), run_name="__setup_test__")

        options = setup.call_args.kwargs
        self.assertIn("videolingo_cli", options["packages"])
        self.assertIn("core", options["packages"])
        self.assertNotIn("tests", options["packages"])
        self.assertIn("videolingo=videolingo_cli.cli:main", options["entry_points"]["console_scripts"])


if __name__ == "__main__":
    unittest.main()
