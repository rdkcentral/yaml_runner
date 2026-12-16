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
"""Resolve the environment a command runs with.

Layers are applied in order, outermost first: the config file, the groups
around the command, the command itself and, for a step, the step. Within a
layer, ``env_file`` entries are loaded first, then ``env`` is applied in the
order written. ``${VAR}`` and ``${VAR:-default}`` expand against everything
set so far, starting from the process environment. A value of None unsets
the variable.
"""
import os
import re
import shlex

from .exceptions import ConfigLoadError
from .models import EnvLayer

_REFERENCE = re.compile(
    r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-((?:[^{}]|\$\{[^{}]*\})*))?\}")
#: A shell variable name; env keys and env_file keys must match it.
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def expand(value: str, variables: dict[str, str]) -> str:
    """Expand ``${VAR}`` and ``${VAR:-default}`` in value.

    An unset ``${VAR}`` expands to an empty string; ``${VAR:-default}`` gives
    the default when VAR is unset or empty, as in the shell.
    """
    def replace(match: re.Match) -> str:
        name, default = match.group(1), match.group(2)
        current = variables.get(name, "")
        if default is not None and current == "":
            return expand(default, variables)
        return current
    return _REFERENCE.sub(replace, value)


def load_env_file(path: str) -> list[tuple[str, str]]:
    """Read KEY=VALUE lines from a file, in order.

    Blank lines and ``#`` comments are skipped, a leading ``export`` is
    allowed, and one pair of matching quotes around the value is removed.

    Raises:
        ConfigLoadError: When the file can't be read or a line isn't KEY=VALUE.
    """
    try:
        with open(path, encoding="utf-8") as env_file:
            lines = env_file.read().splitlines()
    except OSError as e:
        raise ConfigLoadError(f"Failed to read env_file {path}: {e}") from e

    pairs = []
    for number, line in enumerate(lines, start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not ENV_NAME.match(key):
            raise ConfigLoadError(f"{path}:{number}: expected KEY=VALUE, got {line!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        pairs.append((key, value))
    return pairs


def apply_layers(layers: list[EnvLayer],
                 variables: dict[str, str],
                 base_dir: str | None,
                 pinned: frozenset[str] | set[str] = frozenset()) -> dict[str, str | None]:
    """Apply layers to variables (changed in place).

    Args:
        layers: The layers, outermost first.
        variables: The variables to start from; updated as layers apply.
        base_dir: Directory relative env_file paths are read from. None
            means the current directory.
        pinned: Variables the layers may not set or unset (exported ones).
            Their current values are used when other values are expanded.

    Returns:
        The variables the layers set, with their final values (None for a
        variable they unset), in the order first set.
    """
    changed: dict[str, str | None] = {}
    for layer in layers:
        for env_file in layer.env_file:
            path = os.path.join(base_dir or os.getcwd(), os.path.expanduser(env_file))
            for key, value in load_env_file(path):
                if key not in pinned:
                    variables[key] = changed[key] = expand(value, variables)
        for key, value in layer.env.items():
            if key in pinned:
                continue
            if value is None:
                variables.pop(key, None)
                changed[key] = None
            else:
                variables[key] = changed[key] = expand(value, variables)
    return changed


def format_exports(variables: dict[str, str | None]) -> str:
    """Format variables as shell lines for ``eval "$(...)"``.

    Each variable becomes ``export KEY='value'``, or ``unset KEY`` for None.

    Raises:
        ValueError: When a key isn't a shell variable name, so it can't be
            written into a line without being able to run commands.
    """
    lines = []
    for key, value in variables.items():
        if not ENV_NAME.match(key):
            raise ValueError(f"Not a shell variable name: {key!r}")
        if value is None:
            lines.append(f"unset {key}")
        else:
            lines.append(f"export {key}={shlex.quote(value)}")
    return "\n".join(lines) + ("\n" if lines else "")
