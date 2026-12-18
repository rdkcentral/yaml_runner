#!/usr/bin/env python3
#** *****************************************************************************
# *
# * If not stated otherwise in this file or this component's LICENSE file the
# * following copyright and licenses apply:
# *
# * Copyright 2026 RDK Management
# *
# * Licensed under the Apache License, Version 2.0 (the "License");
# * you may not use this file except in compliance with the License.
# * You may obtain a copy of the License at
# *
# *
# http://www.apache.org/licenses/LICENSE-2.0
# *
# * Unless required by applicable law or agreed to in writing, software
# * distributed under the License is distributed on an "AS IS" BASIS,
# * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# * See the License for the specific language governing permissions and
# * limitations under the License.
# *
#* ******************************************************************************
"""End-to-end tests for clean pipes, steps and env through the CLI (yaml_runner #25).

The xts side (``xts a x | xts b y``) is tested in xts_core; these check what
yaml_runner guarantees for it: stdout carries only the command's own output,
progress, heartbeat and yaml_runner's messages go to stderr, and stdin is
passed through.
"""
import subprocess
import unittest
from os import path

MY_DIR = path.dirname(path.abspath(__file__))
CONFIG = path.join(MY_DIR, "fixtures", "pipe_config.yml")


def _shell(script: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", script], input=stdin, text=True,
                          capture_output=True, check=False, timeout=60)


class PipeTests(unittest.TestCase):
    def test_one_yaml_runner_piped_into_another(self):
        result = _shell(f"yaml_runner -c {CONFIG} produce | yaml_runner -c {CONFIG} consume")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "HELLO-1\nHELLO-2\n")
        self.assertIn("XTS-PROGRESS 10%", result.stderr)
        self.assertIn("XTS-HEARTBEAT", result.stderr)
        self.assertNotIn("XTS-EXPORT", result.stdout + result.stderr)

    def test_parent_command_output_is_clean_when_piped(self):
        result = _shell(f"yaml_runner -c {CONFIG} pipeline | yaml_runner -c {CONFIG} consume")

        self.assertEqual(result.stdout, "HELLO-1\nHELLO-2\n")
        self.assertIn("==> step produce: Produce the data", result.stderr)

    def test_stdin_is_passed_through(self):
        result = _shell(f"yaml_runner -c {CONFIG} consume", stdin="piped in\n")

        self.assertEqual(result.stdout, "PIPED IN\n")

    def test_errors_go_to_stderr(self):
        result = _shell(f"yaml_runner -c {CONFIG} no_such_command")

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("ERROR", result.stderr)


class StepsCliTests(unittest.TestCase):
    def test_three_steps_where_the_second_fails(self):
        result = _shell(f"yaml_runner -c {CONFIG} release")

        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, "built\nflashing image.bin\n")
        self.assertNotIn("checked", result.stdout)
        self.assertIn("==> step flash: Flash the image", result.stderr)

    def test_resumed_run(self):
        result = _shell(f"yaml_runner -c {CONFIG} release --from-step check")

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "checked\n")

    def test_only_step(self):
        result = _shell(f"yaml_runner -c {CONFIG} release --only-step build")

        self.assertEqual(result.stdout, "built\n")


if __name__ == "__main__":
    unittest.main()
