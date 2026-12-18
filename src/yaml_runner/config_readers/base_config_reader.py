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

from pydantic import ValidationError

from ..env import ENV_NAME
from ..exceptions import ConfigValidationError
from ..models import CommandNode, EnvLayer, StepNode, STEP_SECTIONS, STRUCTURAL_SECTIONS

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
            self._config = config
        else:
            raise ConfigValidationError(f'Expected config as type dict. Got type {type(config)}')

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
            return CommandNode(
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
