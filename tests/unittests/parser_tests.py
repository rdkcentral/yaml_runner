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
"""Test both Parser and ParserBuilder together."""
import argparse
from contextlib import redirect_stdout
import io
import unittest

from yaml_runner.exceptions import InvalidCommandError
from yaml_runner.models import ArgumentNode, CommandNode
from yaml_runner.parser import ParserBuilder

class ParserTests(unittest.TestCase):
    """Tests Parser and ParserBuilder together due to their linked nature."""
    def setUp(self):
        self.builder = ParserBuilder(argparse.ArgumentParser, "program")

    def test_command_sets_command(self):
        commands = {
            "run": CommandNode(command=["echo"])
        }

        parser = self.builder.build(commands)
        result = parser.parse(["run"])

        self.assertEqual(result.commands, ["echo"])

    def test_command_help_message(self):
        commands = {
            "run": CommandNode(command=["echo"], description="Help message")
        }
        output = io.StringIO()

        parser = self.builder.build(commands)
        with redirect_stdout(output):
            with self.assertRaises(SystemExit) as context:
                parser.parse(["run", "--help"])

        self.assertEqual(context.exception.code, 0)
        self.assertIn("Help message", output.getvalue())

    def test_unknown_command_errors(self):
        commands = {
            "run": CommandNode(command=["echo"])
        }

        parser = self.builder.build(commands)

        with self.assertRaises(InvalidCommandError) as context:
            parser.parse(["nope"])

        self.assertIn("invalid choice: 'nope' (choose from run)", str(context.exception))

    def test_positional_arguments(self):
        commands = {
            "run": CommandNode(
                command = ["echo"],
                arguments = {
                    "mode": ArgumentNode()
                }
            )
        }

        parser = self.builder.build(commands)
        result = parser.parse(["run", "a"])

        self.assertEqual(result.params["mode"], "a")

    def test_missing_positional_argument_errors(self):
        commands = {
            "run": CommandNode(
                command = ["echo"],
                arguments = {
                    "mode": ArgumentNode()
                }
            )
        }

        parser = self.builder.build(commands)

        with self.assertRaises(InvalidCommandError):
            parser.parse(["run"])

    def test_positional_arguments_errors_on_invalid_choice(self):
        commands = {
            "run": CommandNode(
                command = ["echo"],
                arguments = {
                    "mode": ArgumentNode(choices=["a", "b"])
                }
            )
        }

        parser = self.builder.build(commands)
        with self.assertRaises(InvalidCommandError) as context:
            parser.parse(["run", "c"])

        self.assertIn("argument mode: invalid choice: 'c'", str(context.exception))

    def test_positional_arguments_help_message(self):
        commands = {
            "run": CommandNode(
                command = ["echo"],
                arguments = {
                    "mode": ArgumentNode(choices=["a", "b"], description="Arg help")
                }
            )
        }
        output = io.StringIO()

        parser = self.builder.build(commands)
        with redirect_stdout(output):
            with self.assertRaises(SystemExit) as context:
                parser.parse(["run", "--help"])

        self.assertEqual(context.exception.code, 0)
        self.assertIn("Arg help", output.getvalue())

    def test_passthrough_on_allowed_commands(self):
        commands = {
            "run": CommandNode(
                command = ["echo"],
                passthrough = True
            )
        }

        parser = self.builder.build(commands)
        result = parser.parse(["run", "pass", "through"])

        self.assertEqual(result.passthrough, ["pass", "through"])

    def test_options_after_passthrough_arguments_are_passed_through(self):
        commands = {"run": CommandNode(command=["echo"], passthrough=True)}
        parser = self.builder.build(commands)

        result = parser.parse(["run", "hi", "--help", "-x"])

        self.assertEqual(result.passthrough, ["hi", "--help", "-x"])

    def test_an_unknown_option_before_the_arguments_keeps_its_place(self):
        commands = {"run": CommandNode(command=["echo"], passthrough=True)}
        parser = self.builder.build(commands)

        result = parser.parse(["run", "-x", "hi", "--help"])

        self.assertEqual(result.passthrough, ["-x", "hi", "--help"])

    def test_help_straight_after_a_passthrough_command_shows_help(self):
        commands = {"run": CommandNode(command=["echo"], passthrough=True)}
        parser = self.builder.build(commands)

        with redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit):
            parser.parse(["run", "--help"])
        self.assertIn("PASSTHROUGH ENABLED", output.getvalue())

    def test_declared_options_are_read_before_the_passthrough_arguments(self):
        commands = {"run": CommandNode(
            command=["echo"], passthrough=True,
            arguments={"--name": ArgumentNode(description="A name")})}
        parser = self.builder.build(commands)

        result = parser.parse(["run", "--name", "x", "hi", "--name", "y"])

        self.assertEqual(result.params["name"], "x")
        self.assertEqual(result.passthrough, ["hi", "--name", "y"])

    def _mode_and_name(self):
        return self.builder.build({"run": CommandNode(
            command=["echo"], passthrough=True,
            arguments={"mode": ArgumentNode(),
                       "--name": ArgumentNode(description="A name")})})

    def test_declared_options_after_the_arguments_are_still_read(self):
        result = self._mode_and_name().parse(["run", "build", "--name", "Alice"])

        self.assertEqual(result.params["mode"], "build")
        self.assertEqual(result.params["name"], "Alice")
        self.assertEqual(result.passthrough, [])

    def test_a_declared_option_written_with_equals_is_read(self):
        result = self._mode_and_name().parse(["run", "build", "--name=Alice"])

        self.assertEqual(result.params["name"], "Alice")
        self.assertEqual(result.passthrough, [])

    def test_passthrough_starts_at_the_first_extra_argument(self):
        result = self._mode_and_name().parse(
            ["run", "build", "--name", "Alice", "extra", "--name", "Bob", "--help"])

        self.assertEqual(result.params["name"], "Alice")
        self.assertEqual(result.passthrough, ["extra", "--name", "Bob", "--help"])

    def test_options_after_a_double_dash_are_passed_through(self):
        result = self._mode_and_name().parse(["run", "--", "build", "--name", "Alice"])

        self.assertEqual(result.params["mode"], "build")
        self.assertIsNone(result.params["name"])
        self.assertEqual(result.passthrough, ["--name", "Alice"])

    def test_help_straight_after_the_arguments_shows_help(self):
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit):
            self._mode_and_name().parse(["run", "build", "--help"])
        self.assertIn("PASSTHROUGH ENABLED", output.getvalue())

    def test_no_passthrough_arguments_gives_an_empty_list(self):
        commands = {"run": CommandNode(command=["echo"], passthrough=True)}
        parser = self.builder.build(commands)

        self.assertEqual(parser.parse(["run"]).passthrough, [])

    def test_error_on_passthrough_when_not_enabled(self):
        commands = {
            "run": CommandNode(
                command = ["echo"]
            )
        }

        parser = self.builder.build(commands)

        with self.assertRaises(InvalidCommandError):
            parser.parse(["run", "pass", "through"])

    def test_nested_command_doesnt_take_parents_command(self):
        commands = {
            "group": CommandNode(
                command=["parent"],
                subcommands={
                    "child": CommandNode(command=["child"])
                }
            )
        }

        parser = self.builder.build(commands)
        result = parser.parse(["group", "child"])

        self.assertEqual(result.commands, ["child"])

if __name__ == "__main__":
    unittest.main()
