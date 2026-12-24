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
"""Tests for command metadata on command nodes (yaml_runner #25)."""
import os
import unittest

import yaml

from yaml_runner.config_readers import HierarchicalConfigReader, SimpleConfigReader
from yaml_runner.exceptions import InvalidCommandError
from yaml_runner.yaml_runner import YamlRunner

EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "..", "examples")

HIERARCHICAL = {
    "tests": {
        "description": "Test suites",
        "owner": "team-a",
        "core": {
            "command": "echo core",
            "description": "Run the core suite",
            "timeout": 600,
            "safety": "read-only",
            "level": 2,
            "covers": ["hal.audio", "hal.video"],
            "inputs": {"board": {"description": "Board name", "required": True}},
            "smoke": {"command": "echo smoke", "safety": "destructive"},
        },
    },
}


class MetadataTests(unittest.TestCase):
    def test_hierarchical_extra_keys_are_kept(self):
        core = HierarchicalConfigReader(HIERARCHICAL).get_commands()["tests"].subcommands["core"]

        self.assertEqual(core.metadata, {
            "description": "Run the core suite",
            "timeout": 600,
            "safety": "read-only",
            "level": 2,
            "covers": ["hal.audio", "hal.video"],
            "inputs": {"board": {"description": "Board name", "required": True}},
        })
        self.assertEqual(core.subcommands["smoke"].metadata, {"safety": "destructive"})

    def test_group_metadata(self):
        group = HierarchicalConfigReader(HIERARCHICAL).get_commands()["tests"]

        self.assertEqual(group.metadata, {"description": "Test suites", "owner": "team-a"})
        self.assertEqual(set(group.subcommands), {"core"})

    def test_simple_extra_keys_are_kept(self):
        commands = SimpleConfigReader({
            "group": {"hello": {"command": "echo hi", "safety": "safe",
                                "params": {"passthrough": True},
                                "inputs": {"name": {"type": "str"}}}},
        }).get_commands()

        self.assertEqual(commands["hello"].metadata,
                         {"safety": "safe", "inputs": {"name": {"type": "str"}}})

    def test_metadata_is_a_copy_of_the_config(self):
        config = {"hello": {"command": "echo hi", "covers": ["x"]}}
        runner = YamlRunner(config)
        config["hello"]["covers"].append("y")

        self.assertEqual(runner.get_command("hello").metadata["covers"], ["x"])

    def test_get_command_by_path_dotted_and_full_args(self):
        runner = YamlRunner(HIERARCHICAL, hierarchical=True)

        by_list = runner.get_command(["tests", "core"])
        by_dots = runner.get_command("tests.core")
        by_args = runner.get_command(["tests", "core", "--verbose", "extra"])

        self.assertIs(by_list, by_dots)
        self.assertIs(by_list, by_args)
        self.assertEqual(by_list.metadata["safety"], "read-only")
        self.assertEqual(runner.get_command("tests.core.smoke").metadata["safety"],
                         "destructive")
        self.assertEqual(runner.get_command(["tests"]).metadata["owner"], "team-a")

    def test_get_command_unknown_raises(self):
        runner = YamlRunner(HIERARCHICAL, hierarchical=True)

        with self.assertRaises(InvalidCommandError):
            runner.get_command("nope")
        with self.assertRaises(InvalidCommandError):
            runner.get_command([])

    def test_commands_tree_is_exposed(self):
        runner = YamlRunner(HIERARCHICAL, hierarchical=True)

        self.assertEqual(list(runner.commands), ["tests"])
        self.assertEqual(runner.commands["tests"].subcommands["core"].metadata["level"], 2)

    def test_extra_keys_dont_change_what_runs(self):
        runner = YamlRunner(HIERARCHICAL, hierarchical=True)

        self.assertEqual(runner.plan(["tests", "core"]), ["echo core"])
        self.assertEqual(runner.plan(["tests", "core", "smoke"]), ["echo smoke"])


class LegacyConfigTests(unittest.TestCase):
    """The example configs from earlier releases still load and run unchanged."""

    def _load(self, name):
        with open(os.path.join(EXAMPLES, name), encoding="utf-8") as f:
            config = yaml.safe_load(f)
        settings = config.pop("yaml_runner", {})
        return YamlRunner(config, hierarchical=settings.get("hierarchical", False),
                          fail_fast=settings.get("fail_fast", True))

    def test_simple_example(self):
        runner = self._load("simple_config.yml")
        [result] = runner.execute(["hello_world"])

        self.assertEqual((result.exit_code, result.stdout), (0, "hello world\n"))
        self.assertEqual(runner.plan(["echo_passthrough", "a", "b"]),
                         ["set -- a b\necho $@"])

    def test_hierarchical_example(self):
        runner = self._load("hierarchical_config.yml")

        self.assertEqual(runner.plan(["run", "example", "nested"]),
                         ['echo "This is the nested command"'])
        results = runner.execute(["run", "example", "list", "x"])
        self.assertEqual([r.stdout for r in results],
                         ["These\n", "are\n", "separate\n", "echoes\n", "x\n"])

    def test_fail_fast_example(self):
        runner = self._load("fail_fast_config.yml")
        stdout, _, exit_codes = runner.run(["list_failure"])

        self.assertEqual(stdout[0], "echo 1\n")
        self.assertEqual(stdout[2:], ["echo 3\n", "echo 4\n"])
        self.assertEqual(exit_codes[1], 127)

if __name__ == "__main__":
    unittest.main()
