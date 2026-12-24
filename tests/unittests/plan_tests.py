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

"""Tests for YamlRunner.plan() (yaml_runner #25)."""
import unittest
from unittest.mock import patch

from yaml_runner.exceptions import InvalidCommandError
from yaml_runner.yaml_runner import YamlRunner

CONFIG = {
    "single": {"command": "echo single"},
    "listed": {"command": ["echo one", "echo two", "echo three"]},
    "through": {"command": ["echo start", "echo $@"],
                "params": {"passthrough": True}},
    "choose": {"command": "echo {{colour}}",
               "args": {"colour": {"choices": ["red", "blue"]}}},
}


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.runner = YamlRunner(CONFIG)

    def _executed(self, args):
        """Return the commands execute() hands to the command runner."""
        with patch("yaml_runner.yaml_runner.command_runner.run_commands") as run:
            run.return_value = []
            self.runner.execute(args)
        # A list runs one command per call, so the env is rebuilt between them.
        return [command for call in run.call_args_list for command in call.args[0]]

    def test_plan_matches_execute_for_single_list_and_passthrough(self):
        cases = [
            ["single"],
            ["listed"],
            ["through", "a", "-b", "--c"],
            ["choose", "blue"],
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.runner.plan(args), self._executed(args))

    def test_plan_values(self):
        self.assertEqual(self.runner.plan(["single"]), ["echo single"])
        self.assertEqual(self.runner.plan(["listed"]),
                         ["echo one", "echo two", "echo three"])
        self.assertEqual(self.runner.plan(["through", "x", "y"]),
                         ["set -- x y\necho start", "set -- x y\necho $@"])

    def test_plan_runs_nothing(self):
        with patch("yaml_runner.command_runner.subprocess.Popen") as popen, \
             patch("yaml_runner.yaml_runner.command_runner.run_commands") as run:
            self.runner.plan(["listed"])
        popen.assert_not_called()
        run.assert_not_called()

    def test_plan_rejects_unknown_command(self):
        with self.assertRaises(InvalidCommandError):
            self.runner.plan(["single", "unexpected"])

    def test_plan_with_hierarchical_config(self):
        runner = YamlRunner({"group": {"inner": {"command": "echo inner"}}},
                            hierarchical=True)
        self.assertEqual(runner.plan(["group", "inner"]), ["echo inner"])


if __name__ == "__main__":
    unittest.main()
