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
"""Commands on Windows: which bash reads them, and stopping what they started."""
import os
import shlex
import sys
import time

import pytest

from yaml_runner import windows
from yaml_runner.command_runner import run_commands

ON_WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="runs a command on Windows")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A computer with no bash; call it to put a program somewhere in it."""
    for name in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(windows.shutil, "which", lambda name: None)

    def put(*parts):
        program = tmp_path.joinpath(*parts)
        program.parent.mkdir(parents=True, exist_ok=True)
        program.touch(mode=0o755)
        return str(program)
    put.root = tmp_path
    return put


def test_the_bash_of_git_for_windows_is_used_where_git_is_installed(machine, monkeypatch):
    bash = machine("Programs", "Git", "bin", "bash.exe")
    monkeypatch.setenv("ProgramFiles", str(machine.root / "Programs"))
    assert windows.find_bash() == bash


def test_a_git_installed_elsewhere_is_found_through_git_itself(machine, monkeypatch):
    bash = machine("tools", "Git", "bin", "bash.exe")
    git = machine("tools", "Git", "cmd", "git.exe")
    monkeypatch.setattr(windows.shutil, "which", lambda name: git)
    assert windows.find_bash() == bash


def test_the_bash_that_starts_wsl_is_passed_over(machine, monkeypatch):
    wsl = machine("Windows", "System32", "bash.exe")
    monkeypatch.setenv("PATH", os.path.dirname(wsl))
    assert windows.find_bash() is None
    other = machine("msys", "bash.exe")
    monkeypatch.setenv("PATH", os.pathsep.join(map(os.path.dirname, (wsl, other))))
    assert windows.find_bash() == other


def test_no_bash_stops_with_what_to_install(machine):
    with pytest.raises(windows.NoBashError, match="Git for Windows"):
        windows.shell("echo hi", None)


def test_the_commands_own_environment_is_kept_and_not_changed(monkeypatch):
    monkeypatch.setattr(windows, "find_bash", lambda: "bash.exe")
    mine = {"A": "b"}
    args, env = windows.shell("echo hi", mine)
    assert args[:2] == ["bash.exe", "-c"] and "echo hi" not in args[2]
    assert env["A"] == "b" and "echo hi" in env.values()
    assert mine == {"A": "b"}


@ON_WINDOWS
@pytest.mark.parametrize("words", [["one two", "*", "it's"], ['say "hi"', "a\\b", "$HOME"], ["é", ""], ["\\\\", "'\\\\'"]])
def test_words_reach_a_command_as_they_were_given(words):
    done, = run_commands([f"set -- {shlex.join(words)}\nprintf '<%s>' \"$@\""], True)
    assert done.stdout == "".join(f"<{word}>" for word in words)


@ON_WINDOWS
def test_a_long_script_reaches_bash_whole():
    script = "\n".join(["n=0"] + ["n=$((n + 1))"] * 2000 + ["echo $n"])
    assert len(script) > 24000
    done, = run_commands([script], True)
    assert done.stdout == "2000\n"


@ON_WINDOWS
def test_a_command_does_not_see_how_it_was_handed_over():
    done, = run_commands(["env | grep -c YAML_RUNNER_COMMAND"], True)
    assert done.stdout == "0\n"


@ON_WINDOWS
def test_a_pipe_a_variable_and_an_exit_code_work():
    done, = run_commands(["A=b; echo a$A | tr b c; exit 3"], True)
    assert (done.stdout, done.exit_code) == ("ac\n", 3)


@ON_WINDOWS
def test_an_export_reaches_the_next_command():
    assert run_commands(["echo XTS-EXPORT K=v", 'echo "[$K]"'], True)[1].stdout == "[v]\n"


@ON_WINDOWS
def test_a_timeout_stops_what_the_command_started(tmp_path):
    ticks = tmp_path / "ticks"
    loop = f"while :; do echo x >> '{ticks.as_posix()}'; sleep 0.2; done"
    done, = run_commands([f"({loop}) & {loop}"], True, timeout=3)
    assert (done.exit_code, done.timed_out) == (124, True)
    time.sleep(1)
    size = ticks.stat().st_size
    time.sleep(1.5)
    assert size > 0 and ticks.stat().st_size == size
