import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


RUNNER = Path(__file__).resolve().parents[1] / "skills/repo-diagrams/scripts/run-python.sh"


class RunnerTest(unittest.TestCase):
    def test_runtime_priority_and_abort(self):
        with tempfile.TemporaryDirectory() as directory:
            def run():
                return subprocess.run(
                    ["/bin/sh", RUNNER, "-c", "print('fallback')"],
                    env=dict(os.environ, PATH=directory), capture_output=True, text=True,
                )

            self.assertNotEqual(run().returncode, 0)
            python = Path(directory) / "python3"
            python.write_text("#!/bin/sh\nexit 1\n")
            python.chmod(0o755)
            self.assertIn("3.10", run().stderr)
            python.unlink()
            python.symlink_to(sys.executable)
            self.assertEqual(run().stdout.strip(), "fallback")
            uv = Path(directory) / "uv"
            uv.write_text("#!/bin/sh\nexit 17\n")
            uv.chmod(0o755)
            self.assertEqual(run().returncode, 17)
