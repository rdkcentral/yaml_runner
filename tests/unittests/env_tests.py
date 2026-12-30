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
"""Tests for env, env_file, exported variables and secrets (yaml_runner #25)."""
import io
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from yaml_runner import command_runner
from yaml_runner.env import expand, format_exports, load_env_file
from yaml_runner.exceptions import ConfigLoadError, ConfigValidationError
from yaml_runner.yaml_runner import YamlRunner


class ExpandTests(unittest.TestCase):
    def test_forms(self):
        variables = {"A": "1", "EMPTY": ""}

        self.assertEqual(expand("${A}-${B}", variables), "1-")
        self.assertEqual(expand("${B:-two}", variables), "two")
        self.assertEqual(expand("${EMPTY:-x}", variables), "x")
        self.assertEqual(expand("${A:-x}", variables), "1")
        self.assertEqual(expand("${B:-${A}}", variables), "1")
        self.assertEqual(expand("$A stays", variables), "$A stays")


class EnvFileTests(unittest.TestCase):
    def test_load(self):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write("# comment\n\nexport A=1\nB = 'two words'\nC=\"x=y\"\n")
        try:
            self.assertEqual(load_env_file(f.name),
                             [("A", "1"), ("B", "two words"), ("C", "x=y")])
        finally:
            os.unlink(f.name)

    def test_bad_line_and_missing_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write("not a pair\n")
        try:
            with self.assertRaisesRegex(ConfigLoadError, ":1:"):
                load_env_file(f.name)
        finally:
            os.unlink(f.name)
        with self.assertRaises(ConfigLoadError):
            load_env_file("/does/not/exist.env")


class EnvLayerTests(unittest.TestCase):
    HIERARCHICAL = {
        "env": {"LEVEL": "file", "FILE_ONLY": "f", "GREETING": "hi"},
        "group": {
            "env": {"LEVEL": "group", "GROUP_ONLY": "g"},
            "show": {
                "command": "echo $LEVEL $FILE_ONLY $GROUP_ONLY $CMD_ONLY",
                "env": {"LEVEL": "command", "CMD_ONLY": "${GREETING:-x}-${LEVEL}"},
            },
            "plain": {"command": "echo $LEVEL"},
        },
        "parent": {
            "steps": [{"run": "group.show", "env": {"LEVEL": "step"}}],
        },
    }

    def test_inner_levels_override_outer(self):
        runner = YamlRunner(self.HIERARCHICAL, hierarchical=True)

        [show] = runner.execute(["group", "show"])
        [plain] = runner.execute(["group", "plain"])
        [step] = runner.execute(["parent"])

        self.assertEqual(show.stdout, "command f g hi-command\n")
        self.assertEqual(plain.stdout, "group\n")
        self.assertEqual(step.stdout, "step f g hi-command\n")

    def test_simple_mode_group_env(self):
        runner = YamlRunner({
            "env": {"A": "file"},
            "tools": {"env": {"B": "group"},
                      "show": {"command": "echo $A $B $C", "env": {"C": 3}}},
        })

        [result] = runner.execute(["show"])

        self.assertEqual(result.stdout, "file group 3\n")

    def test_null_unsets_and_values_become_strings(self):
        with patch.dict(os.environ, {"DROP_ME": "x"}):
            runner = YamlRunner({"show": {
                "command": "echo [${DROP_ME}] $FLAG $N",
                "env": {"DROP_ME": None, "FLAG": True, "N": 1.5}}})
            [result] = runner.execute(["show"])

        self.assertEqual(result.stdout, "[] true 1.5\n")

    def test_env_file_relative_to_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "build.env"), "w", encoding="utf-8") as f:
                f.write("OUT=${HOME_DIR:-/out}/bin\nNAME=file\n")
            config_path = os.path.join(tmp, "config.yml")
            with open(config_path, "w", encoding="utf-8") as f:
                f.write("show:\n  command: echo $OUT $NAME\n"
                        "  env_file: build.env\n  env:\n    NAME: env\n")
            cwd = os.getcwd()
            os.chdir("/")
            try:
                [result] = YamlRunner(config_path).execute(["show"])
            finally:
                os.chdir(cwd)

        self.assertEqual(result.stdout, "/out/bin env\n")

    def test_no_env_config_inherits_as_before(self):
        runner = YamlRunner({"plain": {"command": "true"}})
        with patch("yaml_runner.yaml_runner.command_runner.run_commands") as run:
            run.return_value = []
            runner.execute(["plain"])

        self.assertIsNone(run.call_args.kwargs["env"])

    def test_group_named_env_is_still_a_group(self):
        runner = YamlRunner({"env": {"show": {"command": "echo grouped"}}}, hierarchical=True)

        self.assertEqual(runner.plan(["env", "show"]), ["echo grouped"])
        self.assertEqual(runner.resolve_env(["env", "show"]), {})


class ExportTests(unittest.TestCase):
    CONFIG = {
        "build": {"command": "echo building; echo XTS-EXPORT BUILD_DIR=/tmp/out 1"},
        "use": {"command": "echo using $BUILD_DIR", "env": {"BUILD_DIR": "/default"}},
        "release": {"steps": ["build", "use"]},
        "listed": {"command": ["echo XTS-EXPORT STAGE=two", "echo stage $STAGE"]},
    }

    def test_variable_exported_by_one_step_is_read_by_the_next(self):
        build, use = YamlRunner(self.CONFIG).execute(["release"])

        self.assertEqual(build.stdout, "building\n")
        self.assertEqual(build.exports, {"BUILD_DIR": "/tmp/out 1"})
        self.assertEqual(use.stdout, "using /tmp/out 1\n")

    def test_exported_value_is_used_when_later_env_expands(self):
        runner = YamlRunner({
            "build": {"command": "echo XTS-EXPORT BUILD_DIR=/tmp/new"},
            "use": {"command": "echo $BUILD_DIR $IMAGE",
                    "env": {"BUILD_DIR": "/default", "IMAGE": "${BUILD_DIR}/image.bin"}},
            "release": {"steps": ["build", "use"]},
        })
        _, use = runner.execute(["release"])

        self.assertEqual(use.stdout, "/tmp/new /tmp/new/image.bin\n")

    def test_export_reaches_the_next_command_in_a_list(self):
        first, second = YamlRunner(self.CONFIG).execute(["listed"])

        self.assertEqual(first.stdout, "")
        self.assertEqual(second.stdout, "stage two\n")

    def test_export_lines_are_never_echoed(self):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdout", out), patch("sys.stderr", err):
            YamlRunner(self.CONFIG).execute(["release"])

        self.assertNotIn("XTS-EXPORT", out.getvalue() + err.getvalue())
        self.assertNotIn("/tmp/out", err.getvalue())
        self.assertEqual(out.getvalue(), "building\nusing /tmp/out 1\n")

    def test_exports_are_not_serialised(self):
        [result] = command_runner.run_commands(["echo XTS-EXPORT KEY=secret"], True)

        self.assertEqual(result.exports, {"KEY": "secret"})
        self.assertNotIn("exports", result.to_dict())
        self.assertNotIn("exports", repr(result))


class SecretTests(unittest.TestCase):
    CONFIG = {
        "show": {"command": "echo token=$TOKEN; echo XTS-EXPORT TOKEN=replaced",
                 "env": {"TOKEN": "from-config", "OTHER": "o"}},
        "after": {"command": "echo after=$TOKEN"},
        "both": {"steps": ["show", "after"]},
    }

    def test_secrets_are_injected_last_and_cannot_be_exported(self):
        show, after = YamlRunner(self.CONFIG).execute(["both"], secrets={"TOKEN": "s3cret"})

        self.assertEqual(show.stdout, "token=s3cret\n")
        self.assertEqual(show.exports, {})
        self.assertEqual(after.stdout, "after=s3cret\n")

    def test_a_secret_of_none_is_unset_whatever_env_sets(self):
        show, after = YamlRunner(self.CONFIG).execute(["both"], secrets={"TOKEN": None})

        self.assertEqual(show.stdout, "token=\n")
        self.assertEqual(show.exports, {})
        self.assertEqual(after.stdout, "after=\n")

    def test_secrets_are_not_in_resolved_env(self):
        runner = YamlRunner(self.CONFIG)

        self.assertEqual(runner.resolve_env(["show"]), {"TOKEN": "from-config", "OTHER": "o"})


class ResolveEnvTests(unittest.TestCase):
    CONFIG = {
        "env": {"ROOT": "/r"},
        "build": {"command": "true",
                  "env": {"OUT": "${ROOT}/out dir", "QUOTE": "it's", "GONE": None}},
    }

    def test_resolve_env(self):
        self.assertEqual(YamlRunner(self.CONFIG).resolve_env(["build"]),
                         {"ROOT": "/r", "OUT": "/r/out dir", "QUOTE": "it's", "GONE": None})

    @unittest.skipIf(sys.platform == "win32", "evaluates the exports in sh")
    def test_env_exports_can_be_evaluated(self):
        exports = YamlRunner(self.CONFIG).env_exports(["build"])

        self.assertIn("export OUT='/r/out dir'\n", exports)
        self.assertIn("unset GONE\n", exports)
        shell = subprocess.run(["sh", "-c", 'GONE=1; eval "$1"; echo "$OUT|$QUOTE|${GONE-unset}"',
                                "sh", exports],
                               capture_output=True, text=True, check=True)
        self.assertEqual(shell.stdout, "/r/out dir|it's|unset\n")

    def test_format_exports_empty(self):
        self.assertEqual(format_exports({}), "")

    def test_env_key_that_is_not_a_name_is_rejected(self):
        bad = "SAFE; printf KEY_EXECUTED; #"
        for config in ({"run": {"command": "true", "env": {bad: "x"}}},
                       {"env": {bad: "x"}, "run": {"command": "true"}},
                       {"run": {"steps": [{"run": "leaf", "env": {bad: "x"}}]},
                        "leaf": {"command": "true"}}):
            with self.subTest(config=config):
                with self.assertRaisesRegex(ConfigValidationError, "shell variable names"):
                    YamlRunner(config)

    def test_format_exports_refuses_a_key_that_is_not_a_name(self):
        with self.assertRaisesRegex(ValueError, "Not a shell variable name"):
            format_exports({"SAFE; printf KEY_EXECUTED; #": "x"})


class CleanStdoutTests(unittest.TestCase):
    def test_progress_and_heartbeat_go_to_stderr(self):
        out, err = io.StringIO(), io.StringIO()
        script = "echo XTS-PROGRESS 50%; echo data; echo XTS-HEARTBEAT; printf 'XTS-'; echo NOT"
        with patch("sys.stdout", out), patch("sys.stderr", err):
            [result] = command_runner.run_commands([script], True)

        self.assertEqual(out.getvalue(), "data\nXTS-NOT\n")
        self.assertEqual(result.stdout, "data\nXTS-NOT\n")
        self.assertEqual(err.getvalue(), "XTS-PROGRESS 50%\nXTS-HEARTBEAT\n")

    def test_partial_line_is_shown_at_once(self):
        out = io.StringIO()
        with patch("sys.stdout", out):
            [result] = command_runner.run_commands(["printf 'Password: '"], True)

        self.assertEqual(result.stdout, "Password: ")

    def test_partial_line_that_is_not_a_marker_is_shown_at_once(self):
        # A prompt that starts like a marker but isn't one must show while
        # the command is still waiting; the start of a real marker is held.
        script = ("printf 'XTS-DEVICE password: '; sleep 1; printf '\\nXTS-PROGRESS'; "
                  "sleep 1; echo ' 10%'")
        out, err = io.StringIO(), io.StringIO()
        seen = []
        timers = [threading.Timer(delay, lambda: seen.append(out.getvalue()))
                  for delay in (0.5, 1.5)]
        with patch("sys.stdout", out), patch("sys.stderr", err):
            for timer in timers:
                timer.start()
            command_runner.run_commands([script], True)
            for timer in timers:
                timer.join()

        self.assertEqual(seen, ["XTS-DEVICE password: ", "XTS-DEVICE password: \n"])
        self.assertEqual(out.getvalue(), "XTS-DEVICE password: \n")
        self.assertEqual(err.getvalue(), "XTS-PROGRESS 10%\n")



class EdgeCaseTests(unittest.TestCase):
    """Edge cases found on #29 (#33)."""
    def test_the_export_written_last_wins_across_streams(self):
        script = "echo XTS-EXPORT STAGE=old >&2; sleep 0.2; echo XTS-EXPORT STAGE=new"
        [result] = command_runner.run_commands([script], True)
        self.assertEqual(result.exports, {"STAGE": "new"})

    def test_a_crlf_heartbeat_split_across_reads_goes_to_stderr(self):
        script = "printf 'XTS-HEARTBEAT\\r'; sleep 0.3; printf '\\ndata\\n'"
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdout", out), patch("sys.stderr", err):
            command_runner.run_commands([script], True)
        self.assertEqual(out.getvalue(), "data\n")
        self.assertEqual(err.getvalue(), "XTS-HEARTBEAT\r\n")

    def test_env_layers_expand_again_after_an_export_in_a_list(self):
        runner = YamlRunner({"build": {
            "command": ["echo XTS-EXPORT ROOT=/new", "echo $ROOT $IMAGE"],
            "env": {"ROOT": "/old", "IMAGE": "${ROOT}/image.bin"}}})
        _, second = runner.execute(["build"])
        self.assertEqual(second.stdout, "/new /new/image.bin\n")

if __name__ == "__main__":
    unittest.main()
