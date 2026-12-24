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
import os

from argparse_completion import argparse_completion

from .models import ArgumentNode, CommandNode, ParsedCommand
from .exceptions import InvalidCommandError

class Parser:
    """Parses command-line arguments using a parser built by ParserBuilder.

    ParserBuilder adds metadata to each command parser that identifies the command
    to run and whether extra arguments can be passed through. Parser uses this
    metadata when turning the provided arguments into a ParsedCommand.
    """
    def __init__(self, parser: argparse.ArgumentParser):
        self._parser = parser

    def parse(self, args: list[str]) -> ParsedCommand:
        """Parse the provided arguments and return the command to run.

        Uses metadata added by ParserBuilder to determine the command and whether
        any extra arguments are allowed.

        Raises InvalidCommandError if no command is found or unexpected extra
        arguments are provided.
        """
        try:
            namespace, passthrough = self._parser.parse_known_args(args)
            moved = self._options_after_arguments(args, namespace)
            if moved is not None:
                namespace, passthrough = self._parser.parse_known_args(moved)
        except argparse.ArgumentError as e:
            raise InvalidCommandError(f"{e}") from e

        data = vars(namespace).copy()
        data.pop("_yr_parser", None)
        try:
            commands = data.pop("command")
        except KeyError:
            raise InvalidCommandError(
                "Provided args don't correspond to any known command.")
        passthrough_allowed = data.pop("passthrough_allowed")
        # Unknown options before the arguments come first, then the rest of the line.
        passthrough = passthrough + data.pop(_REMAINDER, [])
        node = data.pop("_yr_node", None)
        path = data.pop("_yr_path", [])
        from_step = data.pop("_yr_from_step", None)
        only_step = data.pop("_yr_only_step", None)

        if passthrough and not passthrough_allowed:
            raise InvalidCommandError(
                f"Unknown arguments passed in '{passthrough}'.")

        return ParsedCommand(
            commands=commands,
            params=data,
            passthrough=passthrough,
            node=node,
            path=list(path),
            from_step=from_step,
            only_step=only_step
        )

    @staticmethod
    def _options_after_arguments(
            args: list[str],
            namespace: argparse.Namespace
    ) -> list[str] | None:
        """Return ``args`` with the command's own options moved, or None.

        The passthrough remainder starts straight after the command's last
        argument, so it also takes options the command declares, such as
        ``build --name x`` or ``build --help``. Those are read by the command
        until the first extra argument; from there the rest of the line passes
        through. The declared options are moved in front of the last
        argument, where argparse reads them, and the line is parsed again.
        """
        rest = getattr(namespace, _REMAINDER, None) or []
        leaf = getattr(namespace, "_yr_parser", None)
        if not rest or leaf is None or args[len(args) - len(rest):] != rest:
            return None
        options = leaf._option_string_actions
        count = 0
        while count < len(rest):
            word = rest[count]
            action = options.get(word)
            if action is None and word.startswith("--") and "=" in word:
                if word.split("=", 1)[0] in options:
                    count += 1
                    continue
            if action is None:
                break
            count += 1 if action.nargs == 0 else 2
        if not count:
            return None
        head = args[:len(args) - len(rest)]
        if "--" in head:
            return None  # after "--" every word is an argument, as given
        return head[:-1] + rest[:count] + head[-1:] + rest[count:]

    def get_completion(self, completion_shell: str):
        os.environ['_ARGPARSE_COMPLETE'] = completion_shell
        return argparse_completion.get_completion(self._parser)

#: Destination of a passthrough command's remaining arguments.
_REMAINDER = "_yr_passthrough"


class ParserBuilder:
    """Constructs an argparse-based parser from a command tree."""
    def __init__(
        self,
        parser_cls: type[argparse.ArgumentParser],
        program: str,
    ):
        self.parser_cls = parser_cls
        self.program = program

    def build(
        self,
        command_nodes: dict[str, CommandNode]
    ) -> Parser:
        """Build and return a parser configured from command definitions."""
        parser = self.parser_cls(prog=self.program, exit_on_error=False)
        subparser = parser.add_subparsers(required=True)
        self._build_recursive(command_nodes=command_nodes, subparser=subparser)
        return Parser(parser)

    def _build_recursive(
        self,
        subparser: argparse._SubParsersAction,
        command_nodes: dict[str, CommandNode],
        path: tuple[str, ...] = (),
    ):
        """Recursively build parser for commands and nested subcommands."""
        for name, command_node in command_nodes.items():
            cmd_parser = subparser.add_parser(
                name,
                help=command_node.description,
                description=command_node.description,
                exit_on_error=False
            )

            if command_node.command or command_node.steps:
                self._add_command(cmd_parser, command_node)
                cmd_parser.set_defaults(_yr_node=command_node, _yr_path=path + (name,))
                if command_node.steps:
                    self._add_step_options(cmd_parser, command_node)
                self._add_arguments(cmd_parser, command_node.arguments)
                self._setup_passthrough(cmd_parser, command_node.passthrough,
                                        remainder=not command_node.subcommands)

            if command_node.subcommands:
                cmd_subparser = cmd_parser.add_subparsers()
                self._build_recursive(
                    cmd_subparser,
                    command_node.subcommands,
                    path + (name,),
                )

    def _add_command(
        self,
        cmd_parser: argparse.ArgumentParser,
        command_node: CommandNode
    ):
        """Attach command behavior to a parser."""
        cmd_parser.set_defaults(command=command_node.command or [])

    def _add_step_options(
        self,
        cmd_parser: argparse.ArgumentParser,
        command_node: CommandNode
    ):
        """Add --from-step and --only-step to a parent command."""
        labels = [step.label for step in command_node.steps]
        group = cmd_parser.add_mutually_exclusive_group()
        group.add_argument("--from-step", dest="_yr_from_step", choices=labels,
                           metavar="STEP",
                           help="Resume: run from this step onwards. "
                                f"Steps: {', '.join(labels)}")
        group.add_argument("--only-step", dest="_yr_only_step", choices=labels,
                           metavar="STEP", help="Run only this step.")

    def _add_arguments(
        self,
        cmd_parser: argparse.ArgumentParser,
        arguments: dict[str, ArgumentNode],
    ):
        for name, argument in arguments.items():
            cmd_parser.add_argument(
                name,
                choices=argument.choices,
                help=argument.description
            )

    def _setup_passthrough(
            self,
            cmd_parser: argparse.ArgumentParser,
            passthrough: bool,
            remainder: bool = True
    ):
        """Setup passthrough behaviour for a parser.

        Adds metadata to tell Parser() whether extra arguments are allowed.
        Once the passthrough arguments start, the rest of the line belongs to
        the command, options such as ``--help`` included, so they're taken by
        an ``argparse.REMAINDER`` positional (as in 2.2). A command with
        subcommands doesn't get one, as it would take the subcommand's name.
        Adds a note to the end of the help message to tell the user passthrough is enabled.
        """
        cmd_parser.set_defaults(passthrough_allowed=passthrough)
        if passthrough and remainder:
            cmd_parser.add_argument(_REMAINDER, nargs=argparse.REMAINDER,
                                    help=argparse.SUPPRESS)
            cmd_parser.set_defaults(_yr_parser=cmd_parser)
        if passthrough:
            cmd_parser.epilog = (
               "PASSTHROUGH ENABLED: Any additional arguments are passed through to the "
               "underlying command."
            )
