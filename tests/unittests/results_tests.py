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

"""Tests for the richer CompletedCommand results (yaml_runner #25)."""
import unittest
from datetime import datetime, timezone

from yaml_runner import command_runner
from yaml_runner.models import CompletedCommand
from yaml_runner.yaml_runner import YamlRunner


class CompletedCommandTests(unittest.TestCase):
    def test_positional_construction_still_works(self):
        result = CompletedCommand(3, "out", "err")

        self.assertEqual(result.exit_code, 3)
        self.assertEqual(result.stdout, "out")
        self.assertEqual(result.stderr, "err")
        self.assertEqual(result.command, "")
        self.assertIsNone(result.started_at)
        self.assertEqual(result.duration_s, 0.0)
        self.assertFalse(result.timed_out)

    def test_ordering_is_by_exit_code_and_ignores_new_fields(self):
        low = CompletedCommand(0, "", "", command="z", duration_s=99.0)
        high = CompletedCommand(2, "", "", command="a", duration_s=0.1)

        self.assertEqual(max([low, high]), high)
        self.assertEqual(CompletedCommand(0, "", "", command="a"),
                         CompletedCommand(0, "", "", command="b"))

    def test_to_dict_is_json_ready(self):
        started = datetime(2026, 12, 11, 9, 30, tzinfo=timezone.utc)
        result = CompletedCommand(1, "o", "e", command="false",
                                  started_at=started, duration_s=0.5)

        self.assertEqual(result.to_dict(), {
            "exit_code": 1,
            "stdout": "o",
            "stderr": "e",
            "command": "false",
            "started_at": "2026-12-11T09:30:00+00:00",
            "duration_s": 0.5,
            "timed_out": False,
            "timeout_reason": None,
            "step": None,
            "description": None,
        })


class RunCommandsResultTests(unittest.TestCase):
    def test_result_carries_command_start_and_duration(self):
        before = datetime.now(timezone.utc)
        [result] = command_runner.run_commands(["sleep 0.2; echo done"], True)

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "done\n")
        self.assertEqual(result.command, "sleep 0.2; echo done")
        self.assertIsNotNone(result.started_at)
        self.assertGreaterEqual(result.started_at, before)
        self.assertGreaterEqual(result.duration_s, 0.2)
        self.assertFalse(result.timed_out)

    def test_execute_results_carry_new_fields(self):
        runner = YamlRunner({
            "list": {"command": ["echo one", "exit 3", "echo never"]},
        })

        results = runner.execute(["list"])

        self.assertEqual([r.command for r in results], ["echo one", "exit 3"])
        self.assertEqual([r.exit_code for r in results], [0, 3])
        self.assertTrue(all(r.started_at is not None for r in results))

    def test_legacy_run_tuple_is_unchanged(self):
        runner = YamlRunner({"hello": {"command": "echo hello"}})

        stdout, stderr, exit_codes = runner.run(["hello"])

        self.assertEqual((stdout, stderr, exit_codes), (["hello\n"], [""], [0]))


if __name__ == "__main__":
    unittest.main()
