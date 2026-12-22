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
"""Tests for the top-level functions section: reusable command snippets
referenced from commands as {{name}}."""
import unittest

from yaml_runner import YamlRunner
from yaml_runner.config_readers import HierarchicalConfigReader, SimpleConfigReader
from yaml_runner.exceptions import ConfigValidationError

READERS = (SimpleConfigReader, HierarchicalConfigReader)

FUNCTIONS = {
    "greet": {"description": "Say hello", "command": "echo hello"},
    "script": {"command": "python3 -c \"\nprint('one')\nprint('two')\n\"\n"},
}


class FunctionsReaderTests(unittest.TestCase):
    def test_function_is_substituted_in_command(self):
        for reader in READERS:
            with self.subTest(reader=reader.__name__):
                config = {"functions": FUNCTIONS,
                          "run": {"command": "{{greet}} && echo done"}}
                commands = reader(config).get_commands()
                self.assertEqual(commands["run"].command, ["echo hello && echo done"])

    def test_block_function_loses_surrounding_whitespace(self):
        config = {"functions": FUNCTIONS, "run": {"command": "{{script}} | cat"}}
        commands = SimpleConfigReader(config).get_commands()
        self.assertEqual(commands["run"].command,
                         ["python3 -c \"\nprint('one')\nprint('two')\n\" | cat"])

    def test_function_is_substituted_in_each_command_of_a_list(self):
        config = {"functions": FUNCTIONS,
                  "run": {"command": ["{{greet}}", "echo middle", "{{greet}} again"]}}
        commands = SimpleConfigReader(config).get_commands()
        self.assertEqual(commands["run"].command,
                         ["echo hello", "echo middle", "echo hello again"])

    def test_function_is_substituted_in_nested_command(self):
        config = {"functions": FUNCTIONS,
                  "group": {"child": {"command": "{{greet}} from child"}}}
        commands = HierarchicalConfigReader(config).get_commands()
        self.assertEqual(commands["group"].subcommands["child"].command,
                         ["echo hello from child"])

    def test_functions_are_not_commands(self):
        for reader in READERS:
            with self.subTest(reader=reader.__name__):
                config = {"functions": FUNCTIONS, "run": {"command": "{{greet}}"}}
                self.assertEqual(list(reader(config).get_commands()), ["run"])

    def test_nested_section_named_functions_is_still_a_group(self):
        config = {"group": {"functions": {"list": {"command": "echo list"}}}}
        commands = HierarchicalConfigReader(config).get_commands()
        self.assertEqual(commands["group"].subcommands["functions"].subcommands["list"].command,
                         ["echo list"])

    def test_config_without_functions_is_unchanged(self):
        for reader in READERS:
            with self.subTest(reader=reader.__name__):
                config = {"run": {"command": "echo {{name}}",
                                  "args": {"name": {}}}}
                self.assertEqual(reader(config).get_commands()["run"].command,
                                 ["echo {{name}}"])

    def test_arguments_still_render_beside_functions(self):
        config = {"functions": FUNCTIONS,
                  "run": {"command": "{{greet}} {{name}}", "args": {"name": {}}}}
        commands = SimpleConfigReader(config).get_commands()
        self.assertEqual(commands["run"].command, ["echo hello {{name}}"])

    def test_function_may_use_the_commands_arguments(self):
        config = {"functions": {"say": {"command": "echo {{name}}"}},
                  "run": {"command": "{{say}}", "args": {"name": {}}}}
        commands = SimpleConfigReader(config).get_commands()
        self.assertEqual(commands["run"].command, ["echo {{name}}"])

    def test_unknown_reference_is_rejected(self):
        for reader in READERS:
            with self.subTest(reader=reader.__name__):
                config = {"functions": FUNCTIONS, "run": {"command": "{{gret}}"}}
                with self.assertRaisesRegex(ConfigValidationError, "gret.*greet, script"):
                    reader(config).get_commands()

    def test_unknown_reference_inside_a_function_is_rejected(self):
        config = {"functions": {"say": {"command": "echo {{name}}"}},
                  "run": {"command": "{{say}}"}}
        with self.assertRaisesRegex(ConfigValidationError, "name"):
            SimpleConfigReader(config).get_commands()

    def test_function_using_another_function_is_rejected(self):
        config = {"functions": {"inner": {"command": "echo in"},
                                "outer": {"command": "{{inner}} out"}},
                  "run": {"command": "{{outer}}"}}
        with self.assertRaisesRegex(ConfigValidationError, "outer.*inner"):
            SimpleConfigReader(config).get_commands()

    def test_name_used_by_function_and_argument_is_rejected(self):
        config = {"functions": FUNCTIONS,
                  "run": {"command": "echo {{greet}}", "args": {"greet": {}}}}
        with self.assertRaisesRegex(ConfigValidationError, "greet"):
            SimpleConfigReader(config).get_commands()

    def test_invalid_functions_sections_are_rejected(self):
        invalid = (
            ["echo hello"],
            {"greet": "echo hello"},
            {"greet": {"description": "no command"}},
            {"greet": {"command": "   "}},
            {"greet": {"command": ["echo", "list"]}},
            {"bad-name": {"command": "echo hello"}},
        )
        for functions in invalid:
            for reader in READERS:
                with self.subTest(functions=functions, reader=reader.__name__):
                    config = {"functions": functions, "run": {"command": "echo"}}
                    with self.assertRaises(ConfigValidationError):
                        reader(config).get_commands()

    def test_commands_that_are_not_text_are_rejected_not_expanded(self):
        for command in (42, [42], {"echo unexpected": "value"}, ["{{greet}}", 7]):
            for reader in READERS:
                with self.subTest(command=command, reader=reader.__name__):
                    config = {"functions": FUNCTIONS, "run": {"command": command}}
                    with self.assertRaises(ConfigValidationError):
                        reader(config).get_commands()

    def test_error_names_the_command_path(self):
        config = {"functions": FUNCTIONS,
                  "group": {"child": {"command": "{{missing}}"}}}
        with self.assertRaisesRegex(ConfigValidationError, "group.child"):
            HierarchicalConfigReader(config).get_commands()


class FunctionsRunTests(unittest.TestCase):
    def test_option_arguments_are_referred_to_by_their_name(self):
        """args: {'--name': {}} supplies {{name}}, with functions too (#34)."""
        config = {"functions": {"hello": {"command": "echo hello {{name}}"}},
                  "run": {"command": "{{hello}}; echo {{name}} {{dry_run}}",
                          "args": {"--name": {}, "--dry-run": {}}}}
        [result] = YamlRunner(config).execute(["run", "--name", "B", "--dry-run", "y"])
        self.assertEqual(result.stdout, "hello B\nB y\n")

    def test_a_hyphenated_positional_keeps_its_name(self):
        """argparse keeps a positional's hyphens: 'dry-run' doesn't clash with dry_run."""
        config = {"functions": {"dry_run": {"command": "echo dry"}},
                  "run": {"command": "{{dry_run}}", "args": {"dry-run": {}}}}
        [result] = YamlRunner(config).execute(["run", "x"])
        self.assertEqual(result.stdout, "dry\n")

    def test_an_option_and_a_function_with_one_name_are_rejected(self):
        config = {"functions": {"name": {"command": "echo f"}},
                  "run": {"command": "{{name}}", "args": {"--name": {}}}}
        with self.assertRaises(ConfigValidationError):
            YamlRunner(config)

    def test_function_runs_with_arguments_and_passthrough(self):
        config = {"functions": {"say": {"command": "echo {{name}}"}},
                  "run": {"command": "{{say}} $@", "args": {"name": {}},
                          "params": {"passthrough": True}}}
        for hierarchical in (False, True):
            with self.subTest(hierarchical=hierarchical):
                results = YamlRunner(config, hierarchical=hierarchical).execute(
                    ["run", "Benji", "!"])
                self.assertEqual([(r.exit_code, r.stdout.strip()) for r in results],
                                 [(0, "Benji !")])

    def test_function_is_not_a_cli_command(self):
        config = {"functions": FUNCTIONS, "run": {"command": "{{greet}}"}}
        for hierarchical in (False, True):
            with self.subTest(hierarchical=hierarchical):
                with self.assertRaises(Exception):
                    YamlRunner(config, hierarchical=hierarchical).execute(["greet"])


if __name__ == '__main__':
    unittest.main()
