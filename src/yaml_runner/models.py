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

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

# Fields a command can contain.
COMMAND_SECTIONS = frozenset(
    {"description", "command", "args", "params"})

# Fields a command can contain that hold a single value. A key with one of
# these names whose value is a mapping is still read as a subcommand, so
# existing hierarchical configs with a subcommand of that name keep working.
SCALAR_SECTIONS = frozenset({"timeout", "hang_after"})

# Fields that define what a command runs. Every other key of a command
# (description, timeout, inputs, safety, level and so on) is kept in
# CommandNode.metadata.
STRUCTURAL_SECTIONS = frozenset({"command", "args", "params"})

class ArgumentNode(BaseModel):
    """Represents arguments for a command."""
    choices: list[str] | None = None
    description: str | None = None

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
    """
    description: str | None = None
    command: list[str] | None = None
    arguments: dict[str, ArgumentNode] = Field(default_factory=dict)
    passthrough: bool = False
    subcommands: dict[str, "CommandNode"] = Field(default_factory=dict)
    timeout: float | None = Field(default=None, gt=0)
    hang_after: float | None = Field(default=None, gt=0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_model(self) -> "CommandNode":
        if not self.command and not self.subcommands:
            raise ValueError("Must either define a command or contain a subcommand.")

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
    """
    exit_code: int
    stdout: str
    stderr: str
    command: str = field(default="", compare=False)
    started_at: datetime | None = field(default=None, compare=False)
    duration_s: float = field(default=0.0, compare=False)
    timed_out: bool = field(default=False, compare=False)
    timeout_reason: str | None = field(default=None, compare=False)

    def to_dict(self) -> dict:
        """Return the result as a JSON-serialisable dictionary.

        ``started_at`` is given as an ISO-8601 string, or None.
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
        }
