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
"""Tests for per-command timeouts and the hang check (yaml_runner #25)."""
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from yaml_runner import command_runner
from yaml_runner.cli import _get_yr_settings
from yaml_runner.config_readers import HierarchicalConfigReader
from yaml_runner.yaml_runner import YamlRunner


def _gone(pid: int, wait_s: float = 3.0) -> bool:
    """True once no process with this pid exists (or it's a zombie)."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as stat:
                if stat.read().split(")")[-1].split()[0] == "Z":
                    return True
        except FileNotFoundError:
            return True
        time.sleep(0.05)
    return False


class TimeoutTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "written for Unix; windows_tests.py has its own")
    def test_command_past_timeout_is_killed_with_its_children(self):
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = os.path.join(tmp, "child.pid")
            [result] = command_runner.run_commands(
                [f"sleep 30 & echo $! > {pidfile}; wait"], True, timeout=0.5)
            with open(pidfile, encoding="utf-8") as f:
                child = int(f.read())

        self.assertTrue(result.timed_out)
        self.assertEqual(result.timeout_reason, "timeout")
        self.assertEqual(result.exit_code, 124)
        self.assertLess(result.duration_s, 5)
        self.assertTrue(_gone(child), "the child process should have been killed")

    @patch("yaml_runner.command_runner.KILL_GRACE_S", 0.3)
    def test_command_ignoring_sigterm_is_killed(self):
        start = time.monotonic()
        [result] = command_runner.run_commands(
            ["trap '' TERM; sleep 30 & wait; sleep 30"], True, timeout=0.3)

        self.assertTrue(result.timed_out)
        self.assertEqual(result.exit_code, 124)
        self.assertLess(time.monotonic() - start, 5)

    def test_fast_command_is_not_affected(self):
        [result] = command_runner.run_commands(["echo quick"], True, timeout=10)

        self.assertFalse(result.timed_out)
        self.assertIsNone(result.timeout_reason)
        self.assertEqual((result.exit_code, result.stdout), (0, "quick\n"))

    def test_fail_fast_stops_after_a_timeout(self):
        results = command_runner.run_commands(["sleep 5", "echo after"], True, timeout=0.3)

        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].timed_out)

    @unittest.skipIf(sys.platform == "win32", "written for Unix; windows_tests.py has its own")
    def test_without_timeout_commands_share_our_session(self):
        [plain] = command_runner.run_commands(["ps -o sid= -p $$"], True)
        [timed] = command_runner.run_commands(["ps -o sid= -p $$"], True, timeout=10)

        self.assertEqual(int(plain.stdout), os.getsid(0))
        self.assertNotEqual(int(timed.stdout), os.getsid(0))


class HangCheckTests(unittest.TestCase):
    def test_silent_command_is_stopped_as_hung(self):
        [result] = command_runner.run_commands(["echo start; sleep 30"], True, hang_after=0.5)

        self.assertTrue(result.timed_out)
        self.assertEqual(result.timeout_reason, "hang")
        self.assertEqual(result.exit_code, 124)
        self.assertEqual(result.stdout, "start\n")
        self.assertLess(result.duration_s, 5)

    def test_heartbeat_lines_keep_a_command_alive(self):
        script = "for i in 1 2 3 4 5 6 7 8 9 10 11 12; do echo XTS-HEARTBEAT; sleep 0.2; done; echo done"
        [result] = command_runner.run_commands([script], True, hang_after=2)

        self.assertFalse(result.timed_out)
        self.assertEqual(result.exit_code, 0)
        self.assertGreater(result.duration_s, 2)

    def test_output_without_newline_counts_as_activity(self):
        script = "for i in 1 2 3 4 5 6 7 8 9 10 11 12; do printf .; sleep 0.2; done"
        [result] = command_runner.run_commands([script], True, hang_after=2)

        self.assertFalse(result.timed_out)
        self.assertEqual(result.stdout, "." * 12)
        self.assertGreater(result.duration_s, 2)

    def test_timeout_still_applies_to_a_chatty_command(self):
        script = "while true; do echo XTS-PROGRESS tick; sleep 0.1; done"
        [result] = command_runner.run_commands([script], True, timeout=0.5, hang_after=5)

        self.assertEqual(result.timeout_reason, "timeout")


class TimeoutConfigTests(unittest.TestCase):
    CONFIG = {
        "slow": {"command": "sleep 5", "timeout": 0.3},
        "silent": {"command": "sleep 5", "hang_after": 0.3},
        "plain": {"command": "sleep 0.1"},
    }

    def _call(self, runner, args, **kwargs):
        with patch("yaml_runner.yaml_runner.command_runner.run_commands") as run:
            run.return_value = []
            runner.execute(args, **kwargs)
        return {key: run.call_args.kwargs[key] for key in ("timeout", "hang_after")}

    def test_command_keys_are_used(self):
        runner = YamlRunner(self.CONFIG)

        self.assertEqual(self._call(runner, ["slow"]), {"timeout": 0.3, "hang_after": None})
        self.assertEqual(self._call(runner, ["silent"]), {"timeout": None, "hang_after": 0.3})
        self.assertEqual(self._call(runner, ["plain"]), {"timeout": None, "hang_after": None})

    def test_precedence_call_then_command_then_default(self):
        runner = YamlRunner(self.CONFIG, timeout=60, hang_after=30)

        self.assertEqual(self._call(runner, ["plain"]), {"timeout": 60, "hang_after": 30})
        self.assertEqual(self._call(runner, ["slow"]), {"timeout": 0.3, "hang_after": 30})
        self.assertEqual(self._call(runner, ["slow"], timeout=9, hang_after=8),
                         {"timeout": 9, "hang_after": 8})

    def test_config_timeout_stops_the_command(self):
        [result] = YamlRunner(self.CONFIG).execute(["slow"])

        self.assertTrue(result.timed_out)
        self.assertEqual(result.exit_code, 124)

    def test_hierarchical_timeout_key_and_subcommand_named_timeout(self):
        commands = HierarchicalConfigReader({
            "group": {
                "build": {"command": "make", "timeout": 120, "hang_after": 30},
                "timeout": {"command": "echo I am a subcommand"},
            }
        }).get_commands()

        build = commands["group"].subcommands["build"]
        self.assertEqual((build.timeout, build.hang_after), (120, 30))
        self.assertEqual(commands["group"].subcommands["timeout"].command,
                         ["echo I am a subcommand"])

    def test_cli_global_settings(self):
        self.assertEqual(_get_yr_settings({"timeout": 10, "hang_after": "5"}),
                         {"timeout": 10.0, "hang_after": 5.0})
        self.assertEqual(_get_yr_settings({}), {})


if __name__ == "__main__":
    unittest.main()
