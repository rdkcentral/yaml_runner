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
import sys
from dataclasses import dataclass, field
from typing import TextIO

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

from . import command_builder, command_runner, env as env_resolver
from .config_readers.base_config_reader import env_layer
from .config_readers import HierarchicalConfigReader, SimpleConfigReader
from .exceptions import ConfigLoadError, ConfigValidationError, InvalidCommandError
from .parser import ParserBuilder
from .models import CommandNode, CompletedCommand, ParsedCommand, StepNode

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
                 hang_after: float | None = None,
                 env_dir: str | None = None):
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
            env_dir (str, Optional): Directory that relative ``env_file`` paths are
                read from. Defaults to the config file's directory when the config
                is given as a path or an open file, otherwise the current directory.
        """
        if hierarchical:
            self._config_reader_class = HierarchicalConfigReader
        else:
            self._config_reader_class = SimpleConfigReader

        self._program = program
        self._fail_fast = fail_fast
        self._timeout = timeout
        self._hang_after = hang_after
        self._env_dir = env_dir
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
        _validate_steps(commands)

        self._config_reader = reader
        self._commands = commands
        self._parser = parser
        self._file_env = env_layer(config_dict)
        self._base_dir = self._env_dir or _base_dir(config)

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
            hang_after: float | None = None,
            secrets: dict[str, str | None] | None = None) -> list[CompletedCommand]:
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
            secrets (dict, Optional): Variables put in every command's environment
                last, over everything else. They're never returned by
                resolve_env() and a command can't replace them with XTS-EXPORT.
                A value of None unsets the variable, whatever env or env_file
                set: for a secret the caller declares but has no value for.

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
            planned = self._plan(args)
            state = _RunState(overrides=(timeout, hang_after), secrets=dict(secrets or {}))
            results: list[CompletedCommand] = []
            self._run_planned(planned, state, results)
            return results

    def resolve_env(self, args: list[str]) -> dict[str, str | None]:
        """Return the variables the config sets for a command, without running it.

        The ``env`` and ``env_file`` of the config file, the command's groups
        and the command itself are applied over the current environment, as
        execute() would. Only the variables the config sets are returned
        (None for one it unsets). Secrets and variables a step would export
        at run time aren't included.

        Args:
            args (list): The arguments, as they would be passed to execute().

        Returns:
            dict: Variable names to their final values, in the order set.
        """
        planned = self._plan(args)
        return env_resolver.apply_layers([layer for _, layer in planned.layers],
                                         dict(os.environ), self._base_dir)

    def env_exports(self, args: list[str]) -> str:
        """Return resolve_env(args) as shell lines for ``eval "$(...)"``.

        Each variable is an ``export KEY='value'`` line (``unset KEY`` for a
        variable the config unsets).
        """
        return env_resolver.format_exports(self.resolve_env(args))

    def plan(self, args: list[str], config: dict|io.IOBase|str = None) -> list[str]:
        """Return the shell commands that :meth:`execute` would run, without running them.

        The arguments are parsed and the commands built exactly as
        :meth:`execute` does, so the result can be shown for a dry run. For a
        parent command, the commands of every step that would run are listed
        in order (as if no step fails).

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
        return self._plan(args).all_commands()

    def _plan(self, args: list[str]) -> "_Planned":
        """Parse the arguments and work out everything that would run."""
        parsed_command = self._parser.parse(args)
        return self._plan_parsed(parsed_command, label=None, step=None, stack=(),
                                 outer_layers=[("file", self._file_env)])

    def _env_chain(self, path: tuple) -> list[tuple]:
        """The env layers of a command and the sections around it, outermost first."""
        layers = []
        for depth in range(1, len(path) + 1):
            node = _lookup(self._commands, list(path[:depth]))
            if node is None:
                continue
            for index, layer in enumerate(node.outer_env):
                layers.append(((path[:depth], "outer", index), layer))
            layers.append(((path[:depth], "own"), node.env_layer))
        return layers

    def _plan_parsed(self,
                     parsed: ParsedCommand,
                     label: str | None,
                     step: StepNode | None,
                     stack: tuple,
                     outer_layers: list[tuple],
                     enclosing: tuple = ()) -> "_Planned":
        node = parsed.node
        path = tuple(parsed.path)
        applied = {key for key, _ in outer_layers}
        layers = list(outer_layers) + [
            (key, layer) for key, layer in self._env_chain(path) if key not in applied]
        if step is not None:
            layers.append(((path, "step", label), step.env_layer))
        layers = [(key, layer) for key, layer in layers if not layer.is_empty()]
        planned = _Planned(label=label, step=step, node=node, parsed=parsed,
                           commands=command_builder.build_commands(parsed),
                           layers=layers, enclosing=enclosing)
        if node is None or not node.steps:
            return planned

        if path in stack:
            raise InvalidCommandError(
                f"Step loop: {' -> '.join('.'.join(p) for p in stack + (path,))}")
        steps = node.steps
        labels = [s.label for s in steps]
        if parsed.only_step:
            steps = [steps[labels.index(parsed.only_step)]]
        elif parsed.from_step:
            steps = steps[labels.index(parsed.from_step):]

        for child_step in steps:
            child_path = _resolve_step(self._commands, path, child_step)
            if child_path is None:
                raise InvalidCommandError(
                    f"Step '{child_step.label}' of '{'.'.join(path)}' runs unknown command "
                    f"'{child_step.run}'")
            try:
                child_parsed = self._parser.parse(list(child_path) + child_step.args)
            except SystemExit as e:
                raise InvalidCommandError(
                    f"Step '{child_step.label}' has invalid arguments: {child_step.args}") from e
            child_label = child_step.label if label is None else f"{label}/{child_step.label}"
            planned.children.append(
                self._plan_parsed(child_parsed, child_label, child_step, stack + (path,),
                                  outer_layers=layers,
                                  enclosing=enclosing + ((step, node),)))
        return planned

    def _run_planned(self,
                     planned: "_Planned",
                     state: "_RunState",
                     results: list[CompletedCommand]) -> bool:
        """Run a planned command or parent command. Returns True if it succeeded."""
        node, step = planned.node, planned.step
        if planned.label is not None:
            description = (step.description if step and step.description
                           else node.description if node else None)
            sys.stderr.write(f"==> step {planned.label}"
                             + (f": {description}" if description else "") + "\n")
            sys.stderr.flush()

        if planned.children:
            ok = True
            for child in planned.children:
                if not self._run_planned(child, state, results):
                    ok = False
                    if not child.step.continue_on_error:
                        return False
            return ok

        timeout, hang_after = state.overrides
        completed = []
        # One command at a time, so the env layers expand again against what
        # each command exported for the ones after it.
        for command in planned.commands:
            ran = command_runner.run_commands(
                [command],
                self._fail_fast,
                timeout=_first_set(timeout, *planned.limits("timeout"), self._timeout),
                hang_after=_first_set(hang_after, *planned.limits("hang_after"),
                                      self._hang_after),
                env=self._environment(planned, state),
                protected=frozenset(state.secrets))
            for result in ran:
                state.exports.update(result.exports)
            completed.extend(ran)
            if self._fail_fast and any(result.exit_code > 0 for result in ran):
                break
        if planned.label is not None:
            for result in completed:
                result.step = planned.label
                result.description = (step.description if step.description
                                      else node.description)
        results.extend(completed)
        return all(result.exit_code == 0 for result in completed)

    def _environment(self, planned: "_Planned", state: "_RunState") -> dict[str, str] | None:
        """The full environment for a planned command, or None to inherit ours.

        Exported variables override the config's env for the commands after
        the one that exported them; secrets go on last.
        """
        if not planned.layers and not state.exports and not state.secrets:
            return None
        variables = dict(os.environ)
        variables.update(state.exports)
        # Exported values stay fixed while the layers apply, so values that
        # refer to them expand against the exported value.
        env_resolver.apply_layers([layer for _, layer in planned.layers],
                                  variables, self._base_dir,
                                  pinned=frozenset(state.exports))
        for name, value in state.secrets.items():
            if value is None:
                variables.pop(name, None)
            else:
                variables[name] = value
        return variables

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


@dataclass
class _Planned:
    """A command, or a step of a parent command, ready to run."""
    label: str | None
    step: StepNode | None
    node: CommandNode | None
    parsed: ParsedCommand
    commands: list[str]
    layers: list[tuple] = field(default_factory=list)
    children: list["_Planned"] = field(default_factory=list)
    #: (step, node) of each parent command around this one, outermost first.
    enclosing: tuple = ()

    def limits(self, name: str) -> list:
        """A limit (``timeout`` or ``hang_after``) from every level, nearest first.

        Steps come first, this one then those around it, because a step's
        limits cover everything it runs; then this command's own value and
        those of the parent commands around it.
        """
        steps = [self.step] + [step for step, _ in reversed(self.enclosing)]
        nodes = [self.node] + [node for _, node in reversed(self.enclosing)]
        return [getattr(item, name) for item in steps + nodes if item is not None]

    def all_commands(self) -> list[str]:
        """Every shell command, in the order it would run."""
        if not self.children:
            return list(self.commands)
        return [command for child in self.children for command in child.all_commands()]


@dataclass
class _RunState:
    """What carries from one command to the next during execute()."""
    overrides: tuple
    secrets: dict[str, str | None]
    exports: dict[str, str] = field(default_factory=dict)


def _base_dir(config) -> str | None:
    """Directory env_file paths are relative to: the config file's, if known."""
    name = config if isinstance(config, str) else getattr(config, "name", None)
    if isinstance(name, str) and os.path.exists(name):
        return os.path.dirname(os.path.abspath(name))
    return None


def _lookup(commands: dict[str, CommandNode], names: list[str]) -> CommandNode | None:
    """Return the node at exactly this path, or None."""
    nodes = commands
    node = None
    for name in names:
        if name not in nodes:
            return None
        node = nodes[name]
        nodes = node.subcommands
    return node


def _resolve_step(commands: dict[str, CommandNode],
                  parent_path: tuple,
                  step: StepNode) -> tuple | None:
    """Find the command a step runs: beside its parent first, then from the top."""
    names = tuple(step.run.split("."))
    for candidate in (parent_path[:-1] + names, names):
        node = _lookup(commands, list(candidate))
        if node is not None and (node.command or node.steps):
            return candidate
    return None


def _validate_steps(commands: dict[str, CommandNode]):
    """Check every step names a known command and that steps don't loop.

    Raises:
        ConfigValidationError: On an unknown step command or a loop.
    """
    edges: dict[tuple, list[tuple]] = {}

    def collect(nodes: dict[str, CommandNode], prefix: tuple):
        for name, node in nodes.items():
            path = prefix + (name,)
            if node.steps:
                targets = []
                for step in node.steps:
                    target = _resolve_step(commands, path, step)
                    if target is None:
                        raise ConfigValidationError(
                            f"Step '{step.label}' of '{'.'.join(path)}' runs unknown "
                            f"command '{step.run}'")
                    targets.append(target)
                edges[path] = targets
            collect(node.subcommands, path)

    collect(commands, ())

    done: set = set()

    def visit(path: tuple, stack: tuple):
        if path in stack:
            loop = stack[stack.index(path):] + (path,)
            raise ConfigValidationError(
                f"Steps loop: {' -> '.join('.'.join(p) for p in loop)}")
        if path in done:
            return
        for target in edges.get(path, []):
            visit(target, stack + (path,))
        done.add(path)

    for path in edges:
        visit(path, ())
