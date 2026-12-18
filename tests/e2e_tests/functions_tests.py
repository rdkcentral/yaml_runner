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
"""CLI tests for the functions section, using fixtures/functions_config.yml."""

from os import path
import subprocess
import unittest

from cli_test_base import CLITest

MY_DIR = path.dirname(path.abspath(__file__))


class FunctionsCLITest(CLITest):
    """Functions run inside commands and are never offered as commands."""
    test_config_path = path.join(MY_DIR, 'fixtures/functions_config.yml')

    def _run(self, *args):
        return subprocess.run(['yaml_runner', '-c', self.test_config_path, *args],
                              text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, check=False)

    def test_functions_are_not_listed_as_commands(self):
        positionals = self._help_to_dict(self._run('--help').stdout).get('positionals', {})
        self.assertIn('run', positionals)
        self.assertNotIn('functions', positionals)
        self.assertNotIn('greet', positionals)

    def test_inline_function(self):
        result = self._run('run', 'inline')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.split(),
                         ['before', 'hello', 'from', 'a', 'function', 'after'])

    def test_function_in_pipeline(self):
        result = self._run('run', 'pipeline')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.strip(), '{\n  "status": "ok"\n}')

    def test_function_uses_command_argument(self):
        result = self._run('run', 'shout', 'hello')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.strip(), 'hello!')


if __name__ == '__main__':
    unittest.main()
