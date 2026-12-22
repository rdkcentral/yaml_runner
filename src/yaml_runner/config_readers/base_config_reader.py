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

import copy
from abc import ABC, abstractmethod
import re

from pydantic import ValidationError

from ..env import ENV_NAME
from ..exceptions import ConfigValidationError
from ..models import CommandNode, EnvLayer, StepNode, STEP_SECTIONS, STRUCTURAL_SECTIONS

#: Matches a {{name}} reference: a function or one of the command's arguments.
REFERENCE = re.compile(r"\{\{(\w+)\}\}")
#: Top-level section holding reusable command snippets, never commands.
FUNCTIONS_SECTION = "functions"

def _reference_name(argument: str) -> str:
    """The {{name}} an argument fills in: argparse's name for it.

    An option's dashes become underscores (--dry-run is dry_run); a
    positional keeps its name as written.
    """
    if not argument.startswith("-"):
        return argument
    return argument.lstrip("-").replace("-", "_")


class BaseConfigReader(ABC):
    """Takes a config in dictionary form and extracts into concrete models."""
    def __init__(self, config: dict):
        self.config = config

    @property
    def config(self):
        """The config currently in use by the YamlRunner"""
        return self._config.copy()

    @config.setter
    def config(self, config: dict):
        if isinstance(config, dict):
            self._functions = self._read_functions(config.get(FUNCTIONS_SECTION))
            self._config = config
        else:
            raise ConfigValidationError(f'Expected config as type dict. Got type {type(config)}')

    def _command_sections(self) -> dict:
        """The config without its top-level functions section, which holds
        snippets for commands to use and is never a command itself."""
        return {key: value for key, value in self._config.items()
                if key != FUNCTIONS_SECTION}

    @staticmethod
    def _read_functions(functions) -> dict[str, str] | None:
        """Check the functions section and return {name: command}.

        Returns None when the config has no functions section, so {{name}}
        references are left for the command's arguments, as before.

        Raises ConfigValidationError if the section is not a mapping of
        names to mappings with a non-empty string command.
        """
        if functions is None:
            return None
        if not isinstance(functions, dict):
            raise ConfigValidationError(
                f"The '{FUNCTIONS_SECTION}' section must be a mapping of "
                f"name: {{command: ...}}. Got type {type(functions).__name__}")
        result = {}
        for name, function in functions.items():
            if not isinstance(name, str) or not re.fullmatch(r"\w+", name):
                raise ConfigValidationError(
                    f"Function name {name!r} must use only letters, digits and _")
            body = function.get("command") if isinstance(function, dict) else None
            if not isinstance(body, str) or not body.strip():
                raise ConfigValidationError(
                    f"Function '{name}' must be a mapping with a non-empty "
                    "string 'command'")
            # A YAML block scalar adds a trailing newline; drop it so the
            # function can sit inside a longer command.
            result[name] = body.strip()
        return result

    def _expand_functions(self, commands: list[str] | None,
                          arguments: dict) -> list[str] | None:
        """Replace each {{name}} naming a function with that function's command.

        Every other {{name}} must name one of the command's arguments, which
        are filled in when the command runs. A function's command may use the
        command's arguments but not other functions.

        Raises ConfigValidationError for an unknown name, a name that is both
        a function and an argument, or a function that uses another function.
        """
        if self._functions is None or commands is None:
            return commands
        # An option is filled in under its argparse name: --dry-run gives {{dry_run}}.
        arguments = {_reference_name(name) for name in arguments}
        clash = sorted(arguments & set(self._functions))
        if clash:
            raise ConfigValidationError(
                f"{', '.join(clash)} is both a function and an argument of this "
                "command; rename one of them")
        defined = ', '.join(sorted(self._functions)) or 'none'

        def check_argument(name: str, where: str):
            if name not in arguments:
                raise ConfigValidationError(
                    f"Unknown reference '{{{{{name}}}}}' in {where}: it is "
                    f"neither a function ({defined}) nor an argument of the command")

        def substitute(match: re.Match) -> str:
            name = match.group(1)
            if name not in self._functions:
                check_argument(name, f"command {match.string!r}")
                return match.group(0)
            body = self._functions[name]
            for inner in REFERENCE.findall(body):
                if inner in self._functions:
                    raise ConfigValidationError(
                        f"Function '{name}' uses function '{inner}': functions "
                        "cannot use other functions")
                check_argument(inner, f"function '{name}'")
            return body

        return [REFERENCE.sub(substitute, command) for command in commands]

    @abstractmethod
    def get_commands(self) -> dict[str, CommandNode]:
        """
        This method takes in the cli args as a list of strings.
        Returns the commands to be run as a list of strings.

        Returns:
            dict[str, CommandNode]: A dictionary with keys as command names and
                their attritbutes as CommandNodes.
        """
        pass

    def _create_command_node(self,
                             data: dict,
                             subcommands: dict[str, CommandNode] = None,
                             outer_env: list[EnvLayer] = None):
        def _normalize_command(command: str | list[str] | None) -> list[str] | None:
            if command is None:
                return None
            return [command] if isinstance(command, str) else command

        params = data.get("params", {})
        subcommands = subcommands or {}
        metadata = {
            key: copy.deepcopy(value)
            for key, value in data.items()
            if key not in STRUCTURAL_SECTIONS and key not in subcommands
        }

        try:
            node = CommandNode(
                description = data.get("description"),
                command = _normalize_command(data.get("command")),
                arguments = data.get("args") or {},
                passthrough = params.get("passthrough", False),
                subcommands = subcommands,
                timeout = _scalar(data, "timeout"),
                hang_after = _scalar(data, "hang_after"),
                metadata = metadata,
                steps = _steps(data.get("steps")),
                env_layer = env_layer(data),
                outer_env = outer_env or []
            )
        except (ValidationError, ValueError) as e:
            raise ConfigValidationError(f"{str(e)}") from e
        # Expand functions only in commands the model has checked are text.
        return node.model_copy(update={
            "command": self._expand_functions(node.command, node.arguments)})


def _scalar(data: dict, key: str):
    """Return data[key] unless it's a mapping (then it names a subcommand)."""
    value = data.get(key)
    return None if isinstance(value, dict) else value


def _steps(steps) -> list[StepNode] | None:
    """Read a command's steps list. A step may be a name or a mapping."""
    if steps is None or isinstance(steps, dict):
        return None
    if not isinstance(steps, list):
        raise ValueError("steps must be a list")
    result = []
    for step in steps:
        if isinstance(step, str):
            step = {"run": step}
        if not isinstance(step, dict) or "run" not in step:
            raise ValueError(f"Each step needs a 'run' key naming a command: {step!r}")
        known = {key: value for key, value in step.items()
                 if key in STEP_SECTIONS and key not in ("env", "env_file")}
        known["run"] = str(known["run"])
        known["env_layer"] = env_layer(step)
        result.append(StepNode(
            **known,
            metadata={key: copy.deepcopy(value) for key, value in step.items()
                      if key != "run"}))
    return result


def is_env_map(value) -> bool:
    """True if value is an ``env:`` mapping: names to plain values.

    A mapping holding a command, or any nested mapping or list, isn't one, so
    an existing group or subcommand named ``env`` keeps working.
    """
    return (isinstance(value, dict)
            and "command" not in value and "steps" not in value
            and all(value_ is None or isinstance(value_, (str, int, float, bool))
                    for value_ in value.values()))


def env_layer(data: dict) -> EnvLayer:
    """Read the ``env`` and ``env_file`` keys of a config section."""
    env = data.get("env")
    env_file = data.get("env_file")
    if isinstance(env_file, str):
        env_file = [env_file]
    if not (isinstance(env_file, list) and all(isinstance(f, str) for f in env_file)):
        env_file = []
    if not is_env_map(env):
        env = {}
    bad = [str(key) for key in env if not ENV_NAME.match(str(key))]
    if bad:
        # The keys end up in shell lines (env_exports), so anything but a
        # plain variable name could run commands when they're evaluated.
        raise ConfigValidationError(
            f"env keys must be shell variable names: {', '.join(map(repr, bad))}")
    return EnvLayer(
        env={str(key): _env_value(value) for key, value in env.items()},
        env_file=env_file)


def _env_value(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
