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

import shlex
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

# Fields a command can contain.
COMMAND_SECTIONS = frozenset(
    {"description", "command", "args", "params"})

# Fields a command can contain whose value is never a mapping. A key with one
# of these names whose value is a mapping is still read as a subcommand, so
# existing hierarchical configs with a subcommand of that name keep working.
SCALAR_SECTIONS = frozenset({"timeout", "hang_after", "steps", "env_file"})

# Fields that define what a command runs. Every other key of a command
# (description, timeout, inputs, safety, level and so on) is kept in
# CommandNode.metadata.
STRUCTURAL_SECTIONS = frozenset({"command", "args", "params", "steps"})

# Keys of a step that yaml_runner reads. Other keys are kept in its metadata.
STEP_SECTIONS = frozenset(
    {"run", "name", "description", "timeout", "hang_after", "continue_on_error", "args",
     "env", "env_file"})

class ArgumentNode(BaseModel):
    """Represents arguments for a command."""
    choices: list[str] | None = None
    description: str | None = None

class EnvLayer(BaseModel):
    """Environment set at one level: the config file, a group, a command or a step.

    ``env_file`` entries are loaded first, then ``env`` is applied in order.
    A value of None unsets the variable. ``${VAR}`` and ``${VAR:-default}``
    expand against the variables set so far.
    """
    env: dict[str, str | None] = Field(default_factory=dict)
    env_file: list[str] = Field(default_factory=list)

    def is_empty(self) -> bool:
        """True if this layer sets nothing."""
        return not self.env and not self.env_file


class StepNode(BaseModel):
    """One step of a parent command: it runs another command by name.

    Attributes:
        run: The command to run, as a dotted path (``build`` or ``test.core``).
            It's looked up beside the parent command first, then from the top
            of the config.
        name: The step's name, used in results and by ``--from-step`` and
            ``--only-step``. Defaults to ``run``.
        description: Shown for the step in results. Defaults to the
            command's description.
        timeout: Timeout in seconds for each of the step's shell commands.
        hang_after: Hang check in seconds for the step's shell commands.
        continue_on_error: Carry on with the next step if this one fails.
        args: Arguments for the command, as if given on the command line. A
            string is split with shell quoting rules (``shlex.split``).
        env_layer: The step's own ``env`` and ``env_file``.
        metadata: Any other keys of the step, as written.
    """
    run: str
    name: str | None = None
    description: str | None = None
    timeout: float | None = Field(default=None, gt=0)
    hang_after: float | None = Field(default=None, gt=0)
    continue_on_error: bool = False
    args: list[str] = Field(default_factory=list)
    env_layer: EnvLayer = Field(default_factory=EnvLayer)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def label(self) -> str:
        """The step's name: ``name`` if set, otherwise ``run``."""
        return self.name or self.run

    @field_validator("args", mode="before")
    @classmethod
    def _args_as_strings(cls, value):
        if isinstance(value, str):
            try:
                return shlex.split(value)
            except ValueError as e:
                raise ValueError(f"Step args {value!r} can't be split: {e}") from e
        return [str(item) for item in value] if isinstance(value, list) else value


class CommandNode(BaseModel):
    """Represents a node describing a command or a group.

    If a CommandNode.command == None it's describing a group (a container for subcommands).
    If CommandNode.command == list[str] it's describing a command, which can also contain
    subcommands.

    Groups can still contain options or flags which all subcommands can use but cannot
    contain positional arguments.

    ``metadata`` holds every key of the node's config other than ``command``,
    ``args``, ``params`` and its subcommands, exactly as written (for example
    ``description``, ``timeout``, ``inputs``, ``safety``), so callers can read
    keys yaml_runner itself doesn't use.

    ``steps`` makes the node a parent command: instead of a ``command`` it
    runs other commands, by name, in order.

    ``env_layer`` is the node's own ``env`` and ``env_file``. In simple mode,
    ``outer_env`` holds the layers of the sections around the command (in
    hierarchical mode those sections are nodes on the command's path).
    """
    description: str | None = None
    command: list[str] | None = None
    arguments: dict[str, ArgumentNode] = Field(default_factory=dict)
    passthrough: bool = False
    subcommands: dict[str, "CommandNode"] = Field(default_factory=dict)
    timeout: float | None = Field(default=None, gt=0)
    hang_after: float | None = Field(default=None, gt=0)
    metadata: dict[str, Any] = Field(default_factory=dict)
    steps: list[StepNode] | None = None
    env_layer: EnvLayer = Field(default_factory=EnvLayer)
    outer_env: list[EnvLayer] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_model(self) -> "CommandNode":
        if not self.command and not self.steps and not self.subcommands:
            raise ValueError("Must either define a command or contain a subcommand.")

        if self.command and self.steps:
            raise ValueError("A command can define either command or steps, not both.")

        if self.steps:
            labels = [step.label for step in self.steps]
            duplicates = sorted({label for label in labels if labels.count(label) > 1})
            if duplicates:
                raise ValueError(f"Step names must be unique: {', '.join(duplicates)}")

        if self.subcommands and self.arguments:
            raise ValueError(
                "Nodes with subcommands cannot define positional arguments.")
        return self

@dataclass
class ParsedCommand:
    """A list of commands and passed in parameters.

    ``node`` is the CommandNode the arguments resolved to, and ``path`` the
    names leading to it from the top of the config.
    """
    commands: list[str]
    params: dict[str, str] = field(default_factory=dict)
    passthrough: list[str] = field(default_factory=list)
    node: CommandNode | None = None
    path: list[str] = field(default_factory=list)
    from_step: str | None = None
    only_step: str | None = None

# order=True means we can sort CompletedCommands numerically by their exit_code.
# Fields added after stderr are excluded from comparison so the ordering is
# unchanged from earlier releases.
@dataclass(order=True)
class CompletedCommand:
    """Information about a completed command.

    The first three fields keep their position, so positional construction
    (``CompletedCommand(0, "out", "err")``) still works. Fields after them
    are keyword fields with defaults.

    Attributes:
        exit_code: The command's exit code.
        stdout: Everything the command wrote to stdout.
        stderr: Everything the command wrote to stderr.
        command: The final shell string that was run.
        started_at: When the command started (timezone-aware, UTC).
        duration_s: How long the command ran for, in seconds.
        timed_out: True if yaml_runner stopped the command because it ran
            too long.
        timeout_reason: Why it was stopped: ``"timeout"`` when it ran past
            its timeout, ``"hang"`` when it wrote no output for too long, or
            None when it wasn't stopped.
        step: For a command run as a step of a parent command, the step's
            name (nested steps are joined with ``/``). None otherwise.
        description: The step's description, or its command's.
        exports: Variables the command exported with ``XTS-EXPORT KEY=VALUE``
            lines. They may be sensitive, so they're left out of to_dict()
            and repr().
    """
    exit_code: int
    stdout: str
    stderr: str
    command: str = field(default="", compare=False)
    started_at: datetime | None = field(default=None, compare=False)
    duration_s: float = field(default=0.0, compare=False)
    timed_out: bool = field(default=False, compare=False)
    timeout_reason: str | None = field(default=None, compare=False)
    step: str | None = field(default=None, compare=False)
    description: str | None = field(default=None, compare=False)
    exports: dict[str, str] = field(default_factory=dict, compare=False, repr=False)

    def to_dict(self) -> dict:
        """Return the result as a JSON-serialisable dictionary.

        ``started_at`` is given as an ISO-8601 string, or None. ``exports``
        is left out, as it may hold sensitive values.
        """
        return {
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "command": self.command,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "duration_s": self.duration_s,
            "timed_out": self.timed_out,
            "timeout_reason": self.timeout_reason,
            "step": self.step,
            "description": self.description,
        }
