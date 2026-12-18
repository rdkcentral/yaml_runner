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

from .base_config_reader import BaseConfigReader
from ..exceptions import ConfigValidationError
from ..models import CommandNode, COMMAND_SECTIONS, SCALAR_SECTIONS

class HierarchicalConfigReader(BaseConfigReader):
    """Takes a hierarchical config in dictionary form and extracts into concrete models.

    Any mapping that is a command, or contains one at any depth, is a node.
    A node's other keys are kept as its metadata.
    """
    def get_commands(self) -> dict[str, CommandNode]:
        commands: dict[str, CommandNode] = {}
        for key, value in self._command_sections().items():
            if self._is_node(value):
                commands[key] = self._build_command_node(value, key)
        return commands

    @classmethod
    def _is_node(cls, value) -> bool:
        """True if value is a command, or a group containing a command."""
        if not isinstance(value, dict):
            return False
        if "command" in value or isinstance(value.get("steps"), list):
            return True
        return any(cls._is_node(child)
                   for key, child in value.items()
                   if not _is_section(key, child))

    def _build_command_node(self, data: dict, path: str) -> CommandNode:
        """Build a command node and recursively build all subcommands.

        Raises ConfigValidationError if the command node or any subcommands are
        invalid.
        """
        subcommands = self._extract_subcommands(data, path)

        try:
            return self._create_command_node(data, subcommands)
        except ConfigValidationError as e:
            raise ConfigValidationError(f"Error at path '{path}': {e}") from e

    def _extract_subcommands(self, data: dict, path: str) -> dict[str, CommandNode]:
        """Build every key that is a command, or contains one, as a subcommand.

        Returns a dictionary of subcommands and their CommandNode.

        Raises ConfigValidationError if any subcommand is invalid.
        """
        subcommands = {}
        for key, value in data.items():
            if _is_section(key, value) or not self._is_node(value):
                continue

            subcommands[key] = self._build_command_node(value, path + "." + key)
        return subcommands


def _is_section(key: str, value) -> bool:
    """True if key is one of a command's own fields rather than a subcommand."""
    return key in COMMAND_SECTIONS or (
        key in SCALAR_SECTIONS and not isinstance(value, dict))
