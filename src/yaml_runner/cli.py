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
import os
import pathlib
import sys

import importlib_resources
import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

from . import windows
from .exceptions import ConfigLoadError, YamlRunnerError
import yaml_runner
from yaml_runner.yaml_runner import YamlRunner
from yaml_runner.yaml_runner_completion import get_completion

def cli():
    parser = argparse.ArgumentParser('yaml_runner', add_help=False, exit_on_error=False)
    parser.add_argument('--config', '-c',
                                help='Yaml config to read from.',
                                dest='config',
                                action='store',
                                required=True,
                                nargs=1)

    if completion_env := os.getenv('_YAML_RUNNER_COMPLETE'):
        cwords = os.getenv('COMP_WORDS','').replace('yaml_runner', '', 1)
        if len(cwords.split()) == 1:
            print('\n'.join(get_completion(parser, completion_env)))
            raise SystemExit(0)
        else:
            if ('-c' not in cwords) and ('--config' not in cwords):
                raise SystemExit(0)
            else:
                cwords = cwords.replace('--config', '', 1)
                cwords = cwords.replace('-c', '', 1)

    try:
        cli_args, yaml_args = parser.parse_known_args()
    except argparse.ArgumentError as e:
        if completion_env:
            raise SystemExit(0)
        else:
            print(e, file=sys.stderr)
            parser.print_help(sys.stderr)
            raise SystemExit(2)

    if pathlib.Path(cli_args.config[0]).exists():
        with open(cli_args.config[0], 'r', encoding='utf-8') as cfg_file:
            try:
                cfg = yaml.load(cfg_file, SafeLoader)
            except yaml.YAMLError as e:
                raise ConfigLoadError(f"Failed to parse YAML config: {e}") from e
        if cfg is None:
            raise ConfigLoadError(f'File {cli_args.config[0]} is empty.')
        yr_config = cfg.pop('yaml_runner', {})
        yr_settings = _get_yr_settings(yr_config)
        if completion_env:
            os.environ['COMP_WORDS'] = cwords.replace(cli_args.config[0], '')
        yr = YamlRunner(cfg,
                        program='yaml_runner',
                        env_dir=os.path.dirname(os.path.abspath(cli_args.config[0])),
                        **yr_settings)
        completed_commands = yr.execute(yaml_args)
        raise SystemExit(max(completed_commands).exit_code)
    else:
        raise ConfigLoadError(f"File not found: {cli_args.config[0]}")

def _get_yr_settings(global_cfg:dict) -> dict:
    """
    Parses the yaml_runner section of the config to setup
    a kwarg dict with the relevant options.

    Args:
        global_cfg (dict): yaml_runner section from yaml config.

    Returns:
        dict: kwarg dict to use with yaml_runner initialisation.
    """
    settings = {}
    if global_cfg.get('hierarchical',False) is True:
        settings.update({'hierarchical' : True})
    if global_cfg.get('fail_fast',True) is False:
        settings.update({'fail_fast':False})
    for key in ('timeout', 'hang_after'):
        if global_cfg.get(key) is not None:
            settings.update({key: float(global_cfg[key])})
    return settings

def main():
    windows.use_utf8_output()
    try:
        cli()
    except YamlRunnerError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(1)

def install():
    if os.getenv('SHELL') == '/bin/bash':
        user_home = pathlib.Path().home()
        os.makedirs(user_home.joinpath('.bash_completion.d'), exist_ok=True)
        with importlib_resources.open_text(yaml_runner,'data/yaml_runner_bash_completion.sh', encoding='utf-8') as in_file, \
             open(user_home.joinpath('.bash_completion.d/yaml_runner_bash_completion'),'w') as out_file:
            out_file.write(in_file.read())
        if (bashrc:=pathlib.Path.home().joinpath(pathlib.Path('.bashrc'))).exists():
            _append_to_rcfile(bashrc)
        elif (bash_profile:=pathlib.Path.home().joinpath(pathlib.Path('.bash_profile'))).exists():
            _append_to_rcfile(bash_profile)
        else:
            raise FileNotFoundError('No bash rc file found to append completion source line to.')

def _append_to_rcfile(rcfile:pathlib.Path):
    source_line = '# YAML_RUNNER COMPLETION\nsource "$HOME/.bash_completion.d/yaml_runner_bash_completion"\n'
    if rcfile.exists():
        with open(rcfile, 'r', encoding='utf-8') as rcfile_read:
            if source_line not in rcfile_read.read():
                with open(rcfile, 'a', encoding='utf-8') as rcfile_append:
                    rcfile_append.write('\n' + source_line)

if __name__ == '__main__':
    main()