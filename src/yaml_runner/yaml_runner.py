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

import argparse
import io
import os
from typing import TextIO

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

from . import command_builder, command_runner
from .config_readers import HierarchicalConfigReader, SimpleConfigReader
from .exceptions import ConfigLoadError, InvalidCommandError
from .parser import ParserBuilder
from .models import CommandNode, CompletedCommand, ParsedCommand

class YamlRunner():
    """YamlRunner class for executing commands from a YAML configuration file.

    This class provides a framework for running commands defined within a YAML
    configuration file. It processes a YAML configuration and sets up argument
    parsers, allowing the commands from the yaml to be executed..
    """

    def __init__(self,
                 config:dict|io.IOBase|str,
                 program:str='',
                 hierarchical: bool=False,
                 fail_fast=True,
                 parser_class:type[argparse.ArgumentParser]=argparse.ArgumentParser,
                 timeout: float | None = None,
                 hang_after: float | None = None):
        """Initiate a YamlRunner object

        Args:
            config (dict | io.IOBase | str): Yaml configuration of commands that can be run.
            program (str, Optional): Program name. Defaults to an empty string.
            hierarchical (bool, Optional): Process the yaml hierarchically. Defaults to False.
            fail_fast (bool, Optional): Prevent command list from continuing after a command has failed.
                                        Defaults to True.
            parser_class (type, Optional): ArgumentParser class used to build the parser.
            timeout (float, Optional): Default timeout in seconds for each command, used
                when a command doesn't set its own. Defaults to None (no timeout).
            hang_after (float, Optional): Default hang check in seconds: stop a command
                that writes no output for this long. Defaults to None (no check).
        """
        if hierarchical:
            self._config_reader_class = HierarchicalConfigReader
        else:
            self._config_reader_class = SimpleConfigReader

        self._program = program
        self._fail_fast = fail_fast
        self._timeout = timeout
        self._hang_after = hang_after
        self._parser_builder = ParserBuilder(parser_class, program)
        self.config = config

    @property
    def config(self) -> dict:
        """A copy of the config currently in use by the YamlRunner"""
        return self._config_reader.config

    @config.setter
    def config(self, config: dict|io.IOBase|str):
        config_dict = self._config_to_dict(config)

        reader = self._config_reader_class(config_dict)
        commands = reader.get_commands()
        parser = self._parser_builder.build(commands)

        self._config_reader = reader
        self._commands = commands
        self._parser = parser

    @property
    def commands(self) -> dict[str, CommandNode]:
        """The command tree read from the config: top-level names to CommandNodes.

        Each CommandNode carries its description, command, arguments,
        subcommands and ``metadata`` (every extra key from the config).
        """
        return self._commands

    def get_command(self, path: str | list[str]) -> CommandNode:
        """Return the CommandNode for a command or group.

        Args:
            path: The command's names from the top of the config, either as a
                list (``["run", "build"]``) or a dotted string (``"run.build"``).
                A full argument list may be given: names are followed as far as
                they match subcommands, and anything after them (positional
                arguments, options, passthrough) is ignored.

        Returns:
            CommandNode: The deepest node the names lead to. Read extra keys
                from its ``metadata``.

        Raises:
            InvalidCommandError: When the first name isn't a known command.
        """
        names = path.split(".") if isinstance(path, str) else list(path)
        if not names or names[0] not in self._commands:
            raise InvalidCommandError(f"Unknown command: '{'.'.join(names)}'")
        node = self._commands[names[0]]
        for name in names[1:]:
            if name not in node.subcommands:
                break
            node = node.subcommands[name]
        return node

    def _load_yaml(self, stream: TextIO):
        try:
            return yaml.load(stream, SafeLoader)
        except yaml.YAMLError as e:
            raise ConfigLoadError(f"Failed to parse YAML config: {e}") from e

    def _load_yaml_file(self, file_path: str):
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return self._load_yaml(f)
        except FileNotFoundError as e:
            raise ConfigLoadError(f"Failed to find config file {file_path}") from e

    def _config_to_dict(self, config: dict|io.IOBase|str) -> dict:
        """Processes the incoming config and returns the dictionary

        Args:
            config (dict | io.IOBase | str): A config to be process, either already parsed
                as a dictionary, as an open file or as a string path to the file.

        Raises:
            ConfigLoadError: When config is not a valid type.

        Returns:
            dict: Config in dictionary form.
        """
        if isinstance(config, str):
            return self._load_yaml_file(config)
        elif isinstance(config, io.IOBase):
            config.seek(0)
            return self._load_yaml(config)
        elif isinstance(config, dict):
            return config
        else:
            raise ConfigLoadError(
                f'Config argument must of type IO, str or dict. Got type: [{type(config)}]')

    def execute(
            self,
            args: list[str],
            config: dict|io.IOBase|str = None,
            *,
            timeout: float | None = None,
            hang_after: float | None = None) -> list[CompletedCommand]:
        """
        This function runs a script with specified configuration and arguments,
        processing command line arguments and executing commands.

        Args:
            args (list): The arguments passed to the script.
            config (dict|io.IOBase|str): Yaml configuration of commands that can be run.
                Defaults to None. If None, config comes from class self attributes.
            timeout (float, Optional): Timeout in seconds for each command. Overrides
                the command's ``timeout`` key and the YamlRunner default.
            hang_after (float, Optional): Hang check in seconds. Overrides the
                command's ``hang_after`` key and the YamlRunner default.

        Returns:
            list[CompletedCommand]: Returns a list of information about each command
                completed by yaml_runner.
        """
        if config is not None:
            self.config = config

        if completion_env := os.getenv('_YAML_RUNNER_COMPLETE'):
            completion = self._parser.get_completion(completion_env)
            print('\n'.join(completion))
            return [CompletedCommand(0, '', '')]
        else:
            parsed_command, built_commands = self._prepare(args)
            node = parsed_command.node
            return command_runner.run_commands(
                built_commands,
                self._fail_fast,
                timeout=_first_set(timeout, node and node.timeout, self._timeout),
                hang_after=_first_set(hang_after, node and node.hang_after, self._hang_after))

    def plan(self, args: list[str], config: dict|io.IOBase|str = None) -> list[str]:
        """Return the shell commands that :meth:`execute` would run, without running them.

        The arguments are parsed and the commands built exactly as
        :meth:`execute` does, so the result can be shown for a dry run.

        Args:
            args (list): The arguments, as they would be passed to execute().
            config (dict|io.IOBase|str): Optional config to use instead of the
                current one, as for execute().

        Returns:
            list[str]: The final shell strings, in the order they would run.

        Raises:
            InvalidCommandError: When the arguments don't name a valid command.
        """
        if config is not None:
            self.config = config
        return self._prepare(args)[1]

    def _prepare(self, args: list[str]) -> tuple[ParsedCommand, list[str]]:
        """Parse the arguments and build the commands to run."""
        parsed_command = self._parser.parse(args)
        return parsed_command, command_builder.build_commands(parsed_command)

    def run(
        self,
        args: list[str],
        config: dict|io.IOBase|str = None
    ) -> tuple[list[str], list[str], list[int]]:
        """Run commands and return results using the legacy return format.

        This method is retained for backwards compatibility. New code should
        prefer :meth:`execute`.

        Returns:
            A tuple containing stdout, stderr, and exit code lists, respectively.
        """
        results = self.execute(args, config)

        return (
            [r.stdout for r in results],
            [r.stderr for r in results],
            [r.exit_code for r in results]
        )

    def get_completion(self, completion_shell: str):
        return self._parser.get_completion(completion_shell)


def _first_set(*values):
    """Return the first value that isn't None (or None)."""
    for value in values:
        if value is not None:
            return value
    return None
