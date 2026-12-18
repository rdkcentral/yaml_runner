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
"""Tests for steps: parent commands that run named commands (yaml_runner #25)."""
import unittest
from unittest.mock import patch

from yaml_runner.exceptions import ConfigValidationError, InvalidCommandError
from yaml_runner.yaml_runner import YamlRunner

CONFIG = {
    "build": {"command": "echo building", "description": "Build it"},
    "flash": {"command": ["echo flashing", "exit 3"]},
    "test": {
        "core": {"command": "echo testing {{suite}}",
                 "args": {"suite": {"choices": ["l1", "l2"]}}},
    },
    "release": {
        "description": "Build, flash and test",
        "steps": [
            {"run": "build"},
            {"run": "flash", "description": "Flash the image"},
            {"run": "test.core", "args": ["l1"], "safety": "read-only"},
        ],
    },
    "release_lenient": {
        "steps": [
            "build",
            {"run": "flash", "continue_on_error": True},
            {"run": "test.core", "args": "l2", "name": "smoke"},
        ],
    },
}


class StepsTests(unittest.TestCase):
    def setUp(self):
        self.runner = YamlRunner(CONFIG, hierarchical=True)

    def test_three_steps_where_the_second_fails(self):
        results = self.runner.execute(["release"])

        self.assertEqual([r.step for r in results], ["build", "flash", "flash"])
        self.assertEqual([r.command for r in results],
                         ["echo building", "echo flashing", "exit 3"])
        self.assertEqual([r.exit_code for r in results], [0, 0, 3])
        self.assertEqual(results[0].description, "Build it")
        self.assertEqual(results[1].description, "Flash the image")
        self.assertTrue(all(r.duration_s >= 0 and r.started_at for r in results))
        self.assertEqual(max(results).exit_code, 3)

    def test_continue_on_error_runs_the_next_step(self):
        results = self.runner.execute(["release_lenient"])

        self.assertEqual([r.step for r in results], ["build", "flash", "flash", "smoke"])
        self.assertEqual(results[-1].stdout, "testing l2\n")
        self.assertEqual(max(results).exit_code, 3)

    def test_resume_from_a_step(self):
        results = self.runner.execute(["release", "--from-step", "test.core"])

        self.assertEqual([(r.step, r.stdout) for r in results],
                         [("test.core", "testing l1\n")])

    def test_only_one_step(self):
        results = self.runner.execute(["release", "--only-step", "build"])

        self.assertEqual([r.step for r in results], ["build"])

    def test_unknown_step_name_is_rejected(self):
        with self.assertRaises((InvalidCommandError, SystemExit)):
            self.runner.execute(["release", "--from-step", "nope"])

    def test_plan_lists_every_step_command(self):
        self.assertEqual(self.runner.plan(["release"]),
                         ["echo building", "echo flashing", "exit 3", "echo testing l1"])
        self.assertEqual(self.runner.plan(["release", "--from-step", "flash"]),
                         ["echo flashing", "exit 3", "echo testing l1"])

    def test_step_metadata_and_node(self):
        steps = self.runner.get_command("release").steps

        self.assertEqual([s.label for s in steps], ["build", "flash", "test.core"])
        self.assertEqual(steps[2].metadata["safety"], "read-only")
        self.assertNotIn("steps", self.runner.get_command("release").metadata)

    def test_plain_commands_have_no_step(self):
        [result] = self.runner.execute(["build"])

        self.assertIsNone(result.step)

    def test_step_timeout_marks_the_step(self):
        runner = YamlRunner({
            "slow": {"command": "sleep 5"},
            "parent": {"steps": [{"run": "slow", "hang_after": 0.3}]},
        })
        [result] = runner.execute(["parent"])

        self.assertEqual((result.step, result.timed_out, result.timeout_reason),
                         ("slow", True, "hang"))

    def test_nested_parents_and_sibling_lookup(self):
        runner = YamlRunner({
            "ci": {
                "lint": {"command": "echo lint"},
                "unit": {"command": "echo unit"},
                "checks": {"steps": ["lint", "unit"]},
                "all": {"steps": ["checks", {"run": "deploy"}]},
            },
            "deploy": {"command": "echo deploy"},
        }, hierarchical=True)

        results = runner.execute(["ci", "all"])

        self.assertEqual([r.step for r in results],
                         ["checks/lint", "checks/unit", "deploy"])

    def test_step_running_a_parent_passes_its_limits_down(self):
        runner = YamlRunner({
            "slow": {"command": "sleep 5"},
            "checks": {"steps": ["slow"]},
            "parent": {"steps": [{"run": "checks", "hang_after": 0.3}]},
        })
        [result] = runner.execute(["parent"])

        self.assertEqual((result.step, result.timed_out, result.timeout_reason),
                         ("checks/slow", True, "hang"))

    def test_limits_nearest_step_then_commands_then_default(self):
        runner = YamlRunner({
            "lint": {"command": "true", "timeout": 600},
            "unit": {"command": "true"},
            "after": {"command": "true"},
            "checks": {"steps": ["lint", {"run": "unit", "timeout": 7}], "hang_after": 30},
            "all": {"steps": [{"run": "checks", "timeout": 5}, "after"]},
        }, timeout=99, hang_after=88)

        def limits(**kwargs):
            with patch("yaml_runner.yaml_runner.command_runner.run_commands") as run:
                run.return_value = []
                runner.execute(["all"], **kwargs)
            return [(call.kwargs["timeout"], call.kwargs["hang_after"])
                    for call in run.call_args_list]

        # lint: the enclosing step's 5 beats lint's own 600; checks' own
        # hang_after reaches both its steps; after is outside that branch.
        self.assertEqual(limits(), [(5, 30), (7, 30), (99, 88)])
        self.assertEqual(limits(timeout=2, hang_after=1), [(2, 1)] * 3)

    def test_string_args_follow_shell_quoting(self):
        runner = YamlRunner({
            "say": {"command": "echo '[{{word}}]'", "args": {"word": {}}},
            "parent": {"steps": [{"run": "say", "args": '"hello world"'}]},
        })

        self.assertEqual(runner.plan(["parent"]), ["echo '[hello world]'"])

    def test_string_args_with_unbalanced_quotes_are_rejected(self):
        with self.assertRaisesRegex(ConfigValidationError, "can't be split"):
            YamlRunner({
                "say": {"command": "echo {{word}}", "args": {"word": {}}},
                "parent": {"steps": [{"run": "say", "args": '"hello'}]},
            })


class StepsValidationTests(unittest.TestCase):
    def test_loop_is_detected(self):
        with self.assertRaisesRegex(ConfigValidationError, "loop"):
            YamlRunner({
                "a": {"steps": ["b"]},
                "b": {"steps": ["c"]},
                "c": {"steps": ["a"]},
            })

    def test_self_loop_is_detected(self):
        with self.assertRaisesRegex(ConfigValidationError, "loop"):
            YamlRunner({"a": {"steps": ["a"]}})

    def test_unknown_command_is_rejected(self):
        with self.assertRaisesRegex(ConfigValidationError, "unknown"):
            YamlRunner({"a": {"steps": ["missing"]}})

    def test_command_and_steps_together_are_rejected(self):
        with self.assertRaises(ConfigValidationError):
            YamlRunner({"b": {"command": "true"},
                        "a": {"command": "echo", "steps": ["b"]}})

    def test_duplicate_step_names_are_rejected(self):
        with self.assertRaisesRegex(ConfigValidationError, "unique"):
            YamlRunner({"b": {"command": "true"}, "a": {"steps": ["b", "b"]}})

    def test_step_without_run_is_rejected(self):
        with self.assertRaises(ConfigValidationError):
            YamlRunner({"a": {"steps": [{"name": "x"}]}})

    def test_subcommand_named_steps_still_works(self):
        runner = YamlRunner({"group": {"steps": {"command": "echo sub"}}},
                            hierarchical=True)

        self.assertEqual(runner.plan(["group", "steps"]), ["echo sub"])


if __name__ == "__main__":
    unittest.main()
