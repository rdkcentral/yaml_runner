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
"""Guards the public interface frozen at 2.4.0 (yaml_runner #25).

A failure here means a change to the frozen interface, which needs a new
major version. Adding to the interface is fine: extend these lists.
"""
import dataclasses
import inspect
import unittest

import yaml_runner
from yaml_runner import CompletedCommand, YamlRunner


class FrozenInterfaceTests(unittest.TestCase):
    def test_public_names(self):
        for name in ["YamlRunner", "CompletedCommand", "CommandNode", "StepNode", "EnvLayer",
                     "ArgumentNode", "TIMEOUT_EXIT_CODE", "YamlRunnerError", "ConfigError",
                     "ConfigLoadError", "ConfigValidationError", "InvalidCommandError"]:
            with self.subTest(name=name):
                self.assertTrue(hasattr(yaml_runner, name))
        self.assertEqual(yaml_runner.TIMEOUT_EXIT_CODE, 124)

    def test_completed_command_field_order(self):
        self.assertEqual(
            [f.name for f in dataclasses.fields(CompletedCommand)][:11],
            ["exit_code", "stdout", "stderr", "command", "started_at", "duration_s",
             "timed_out", "timeout_reason", "step", "description", "exports"])

    def test_yaml_runner_signatures(self):
        def params(func):
            return list(inspect.signature(func).parameters)

        self.assertEqual(params(YamlRunner.__init__),
                         ["self", "config", "program", "hierarchical", "fail_fast",
                          "parser_class", "timeout", "hang_after", "env_dir"])
        self.assertEqual(params(YamlRunner.execute),
                         ["self", "args", "config", "timeout", "hang_after", "secrets"])
        self.assertEqual(params(YamlRunner.plan)[:3], ["self", "args", "config"])
        self.assertEqual(params(YamlRunner.run)[:3], ["self", "args", "config"])
        for name in ["resolve_env", "env_exports", "get_command", "get_completion"]:
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(YamlRunner, name)))
        self.assertIsInstance(YamlRunner.commands, property)
        self.assertIsInstance(YamlRunner.config, property)


if __name__ == "__main__":
    unittest.main()
