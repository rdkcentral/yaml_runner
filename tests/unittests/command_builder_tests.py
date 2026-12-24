#!/usr/bin/env python3
#** *****************************************************************************
# *
# * If not stated otherwise in this file or this component's LICENSE file the
# * following copyright and licenses apply:
# *
# * Copyright 2024 RDK Management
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
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from yaml_runner import command_builder
from yaml_runner.models import ParsedCommand
from yaml_runner.yaml_runner import YamlRunner

class TestCommandBuilder(unittest.TestCase):
    """Test rendering ParsedCommands into concrete commands to be ran."""
    def test_basic_replacement(self):
        parsed = ParsedCommand(
            commands=["echo {{name}}"],
            params={"name": "Alice"}
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["echo Alice"])

    def test_multiple_placeholders(self):
        parsed = ParsedCommand(
            commands=["{{greet}} {{name}}"],
            params={"greet": "Hello", "name": "Bob"}
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["Hello Bob"])

    def test_missing_key_replaced_with_empty(self):
        parsed = ParsedCommand(
            commands=["echo {{name}} {{missing}}"],
            params={"name": "Alice"}
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["echo Alice "])

    def test_repeated_placeholders(self):
        parsed = ParsedCommand(
            commands=["{{word}} {{word}}"],
            params={"word": "hi"}
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["hi hi"])

    def test_no_placeholders(self):
        parsed = ParsedCommand(
            commands=["ls -la"],
            params={"irrelevant": "value"}
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["ls -la"])

    def test_multiple_commands(self):
        parsed = ParsedCommand(
            commands = ["echo {{name}}", "cd {{dir}}"],
            params={"name": "Alice", "dir": "/tmp"}
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["echo Alice", "cd /tmp"])

    def test_passthrough(self):
        parsed = ParsedCommand(
            commands = ["echo $@"],
            passthrough = ["pass", "through"]
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["set -- pass through\necho $@"])

    def test_arguments_are_quoted_for_the_shell(self):
        parsed = ParsedCommand(commands=["echo $@"], passthrough=["b c", "it's", "$(x)"])

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["set -- 'b c' 'it'\"'\"'s' '$(x)'\necho $@"])

    def test_repeated_passthrough_replacements(self):
        parsed = ParsedCommand(
            commands = ["echo $@ $@", "echo again $@"],
            passthrough = ["pass", "through"]
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["set -- pass through\necho $@ $@",
                                  "set -- pass through\necho again $@"])

    def test_no_passthrough_leaves_the_command_alone(self):
        parsed = ParsedCommand(
            commands = ["echo $@"]
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["echo $@"])  # the shell gives $@ nothing

    def test_params_and_passthrough_together(self):
        parsed = ParsedCommand(
            commands=["echo {{name}} $@"],
            params={"name": "Alice"},
            passthrough=["one", "two"],
        )

        result = command_builder.build_commands(parsed)

        self.assertEqual(result, ["set -- one two\necho Alice $@"])


class PassthroughShellTests(unittest.TestCase):
    """Passthrough arguments reach the shell as positional parameters (#31)."""
    CONFIG = {"run": {"command": 'echo "at=[$@] star=[$*] n=$# one=[$1]"',
                      "params": {"passthrough": True}}}

    def run_with(self, config, *args):
        out = io.StringIO()
        with patch("sys.stdout", out):
            [result] = YamlRunner(config).execute(["run", *args])
        return result.stdout

    def test_every_positional_form_sees_the_arguments(self):
        self.assertEqual(self.run_with(self.CONFIG, "a", "b c"),
                         "at=[a b c] star=[a b c] n=2 one=[a]\n")

    def test_an_argument_with_a_space_stays_one_argument(self):
        config = {"run": {"command": 'printf "<%s>" "$@"', "params": {"passthrough": True}}}
        self.assertEqual(self.run_with(config, "a", "b c"), "<a><b c>")

    def test_no_arguments_gives_no_empty_argument(self):
        config = {"run": {"command": 'count() { echo n=$#; }; count "$@"',
                          "params": {"passthrough": True}}}
        self.assertEqual(self.run_with(config), "n=0\n")

    def test_shell_text_in_an_argument_is_not_run(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = os.path.join(folder, "ran")
            self.run_with(self.CONFIG, f";touch {marker}", f"$(touch {marker})")
            self.assertFalse(os.path.exists(marker))

    def test_a_shell_function_keeps_its_own_arguments(self):
        config = {"run": {"command": 'g() { echo "g:$@"; }; g x; echo "cmd:$@"',
                          "params": {"passthrough": True}}}
        self.assertEqual(self.run_with(config, "demo"), "g:x\ncmd:demo\n")

    def test_braces_in_an_argument_are_not_rendered(self):
        config = {"run": {"command": "echo {{name}} $@", "args": {"name": {}},
                          "params": {"passthrough": True}}}
        self.assertEqual(self.run_with(config, "Al", "{{name}}"), "Al {{name}}\n")

if __name__ == "__main__":
    unittest.main()
