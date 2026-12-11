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

from abc import ABC,abstractmethod
import argparse
import re

FUNCTION_TEMPLATE = re.compile(r'\{\{(\w+)\}\}')

class BaseYamlRunnerEngine(ABC):

    def __init__(self, config,
                 parser_class:type[argparse.ArgumentParser]=argparse.ArgumentParser,
                 program: str=''):
        self._config = {}
        self._functions = None
        if config:
            self.config = config
        self._arg_parser = parser_class(prog=program)

    @property
    def config(self):
        """The config currently in use by the YamlRunner"""
        return self._config.copy()

    @config.setter
    def config(self,config: dict):
        if isinstance(config,dict):
            functions = config.get('functions')
            if functions is not None and not isinstance(functions, dict):
                raise TypeError("Expected the 'functions' section as type: dict")
            self._config = config
            # None means the config has no functions section, so {{word}}
            # text is left as written, as it was before functions existed.
            self._functions = functions
        else:
            raise TypeError('Expected config as type: dict')

    @abstractmethod
    def get_commands(self, args: list[str]) -> list[str]:
        """
        This method takes in the cli args as a list of strings.
        Setup the parsers. Parses the arguments to work out the commands to be run.
        Returns the commands to be run as a list of strings.

        Returns:
            list[str]: List of strings, commands to be run.
        """
        pass

    @abstractmethod
    def _setup_parsers(self):
        """
        Sets up the argument parser/s for each command section
        found in the config.
        """
        pass

    def _process_arguments(self,args: list[str]) -> dict:
        """Runs the argument parsers and ensures passthrough
            params are processed properly.

        Args:
            args (list[str]): Commands line arguments to process.

        Returns:
            dict: Dictionary of arguments and their values.
        """
        self._setup_parsers()
        parsed_args, remaining = self._arg_parser.parse_known_args(args)
        parsed_args_dict = vars(parsed_args)
        if 'passthrough' in parsed_args_dict.keys():
            parsed_args_dict['passthrough'] = remaining + parsed_args_dict.get('passthrough',[])
        elif remaining:
            self._arg_parser.error(f'unrecognized arguments: {" ".join(remaining)}')
        return parsed_args_dict

    def _get_command_sections(self, parsed_config: dict, nested: bool=False) -> list[str]:
        """
        Recursive function to extract the command sections from a dictionary.
        The top level 'functions' section is skipped, so functions are never
        exposed as commands.
        
        Args:
        parsed_config (dict): Dictionary containing command configuration data.
        nested (bool): True if the function is being called in a recursive loop.
        
        Returns:
        A list of dictionaries containing command sections from the parsed configuration. Each
        dictionary includes the 'name' key with the corresponding key from the parsed configuration.
        """
        command_dicts = []
        for key, value in parsed_config.items():
            if key == 'functions' and not nested:
                continue
            if isinstance(value,dict):
                if value.get('command',None):
                    value.update({'name':key})
                    command_dicts.append(value)
                else:
                    command_dicts += self._get_command_sections(value, nested=True)
        return command_dicts

    def _add_params_parser(self,parser: argparse.ArgumentParser, params:dict):
        """Add command parameters to the commands parser.
        Takes in the commands "params" section from the config and the commands subparser.

        Args:
            parser (argparse.ArgumentParser): Commands subparser.
            params (dict): Params section from yaml config.
        """
        if params.get('passthrough'):
            parser.add_argument('passthrough',
                                action='store',
                                help='Extra arguments for the command.',
                                nargs=argparse.REMAINDER,
                                metavar='ARGUMENTS')

    def _expand_functions(self, command: str) -> str:
        """Replace each {{name}} in the command with the command of the
        function of that name from the config's functions section.

        Args:
            command (str): Command string from the config section.

        Raises:
            ValueError: When a referenced function is not defined, is not a
                        mapping, or has no non-empty string command.

        Returns:
            str: Command with every function reference replaced.
        """
        if self._functions is None:
            return command

        def substitute(match: re.Match) -> str:
            name = match.group(1)
            if name not in self._functions:
                defined = ', '.join(sorted(self._functions)) or 'none'
                raise ValueError(f"Unknown function '{{{{{name}}}}}' in command "
                                 f"'{command}'. Defined functions: {defined}")
            function = self._functions[name]
            body = function.get('command') if isinstance(function, dict) else None
            if not isinstance(body, str) or not body.strip():
                raise ValueError(f"Function '{name}' must be a mapping with a "
                                 "non-empty string 'command'")
            # Strip the surrounding whitespace a YAML block scalar adds
            return body.strip()

        return FUNCTION_TEMPLATE.sub(substitute, command)

    def _build_commands(self, commands:list[str], cli_args: dict) -> list[str]:
        """Build the commands from the command string listed, substituting in
        the command line arguments where required.

        Args:
            commands (list[str]): Command string from the config section.
            cli_args (dict): Command line args.

        Returns:
            list[str]: List of command to be run with command line arguments substituted in.
        """
        commands = [self._expand_functions(command) for command in commands]
        # Substitute passthrough arguments for $@
        if 'passthrough' in cli_args.keys():
            for index,command in enumerate(commands):
                cli_arg_string = ' '.join(cli_args.get('passthrough',[]))
                commands[index] = command.replace('$@',cli_arg_string)
        return commands

    def get_commands(self, cli_args: list[str]) -> list[str]:
        parsed_args =  self._process_arguments(cli_args)
        if parsed_args.get('command_name'):
            command_dict = list(filter(lambda x: x.get('name') == parsed_args.get('command_name'),
                                       self._get_command_sections(self._config)))[0]
            command_strings = command_dict.get('command')
            if isinstance(command_strings,str):
                command_strings = [command_strings]
            return self._build_commands(command_strings,parsed_args)
        else:
            raise RuntimeError('No command was given, although it was required')

