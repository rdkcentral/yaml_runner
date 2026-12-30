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
"""Running a command on Windows: the bash that reads it, and stopping it.

Nothing here is used on Linux and macOS.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .exceptions import YamlRunnerError

_COMMAND = "YAML_RUNNER_COMMAND"
_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMIT_INFORMATION = 9
#: Popen's creationflags for a process that a Job is to hold.
CREATE_SUSPENDED = 0x4

IS_WINDOWS = sys.platform == "win32"


class NoBashError(YamlRunnerError):
    """Raised on Windows when there is no bash to run a command with."""

    def __init__(self):
        super().__init__("Commands need the bash of Git for Windows. Install it with "
                         "'winget install Git.Git', then open a new terminal.")


def use_utf8_output():
    """Write UTF-8, as bash does.

    Output that goes to a pipe or a file would otherwise use the old Windows
    character set, and stop with an error at a character it does not have.
    """
    if IS_WINDOWS:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")


def find_bash() -> str | None:
    """The bash that commands run in: Git for Windows' own, else one on PATH.

    The bash.exe in System32 is passed over: it starts WSL, which has other
    files and other programs.
    """
    roots = [os.path.join(os.environ[name], "Git") for name in ("ProgramFiles", "ProgramW6432")
             if os.environ.get(name)]
    if os.environ.get("LOCALAPPDATA"):
        roots.append(os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Git"))
    git = shutil.which("git")
    if git:
        # git.exe is in Git\\cmd, Git\\bin or Git\\mingw64\\bin.
        roots += [str(parent) for parent in list(Path(git).resolve().parents)[1:3]]
    for root in roots:
        bash = os.path.join(root, "bin", "bash.exe")
        if os.path.isfile(bash):
            return bash
    system = os.path.normcase(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), ""))
    apps = os.path.normcase(os.path.join("Microsoft", "WindowsApps"))
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        bash = os.path.join(folder, "bash.exe")
        where = os.path.normcase(os.path.abspath(bash))
        if folder and os.path.isfile(bash) and not where.startswith(system) and apps not in where:
            return bash
    return None


def shell(command: str, env: dict[str, str] | None) -> tuple[list[str], dict[str, str]]:
    """The arguments and environment that make bash run one command unchanged.

    The command goes in the environment. As an argument, Git for Windows'
    bash.exe cuts it off after about 8,000 characters and changes some of its
    backslashes. The command does not see the variable it came in.
    """
    bash = find_bash()
    if bash is None:
        raise NoBashError()
    return ([bash, "-c", f'eval "unset {_COMMAND}; ${_COMMAND}"'],
            {**(os.environ if env is None else env), _COMMAND: command})


class Job:
    """Holds a command and everything it starts, so all of it can be stopped.

    Windows has no process groups. A job object keeps a child even after its
    parent has gone, and closing it stops what is left. Start the process with
    ``CREATE_SUSPENDED``: the job lets it run once it is held, so nothing it
    starts can be missed.
    """

    def __init__(self, proc: subprocess.Popen):
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic),
                        ("IoCounters", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        self._kernel = kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                   ctypes.c_void_p, wintypes.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        limits = Extended()
        limits.Basic.LimitFlags = _KILL_ON_JOB_CLOSE
        self._handle = kernel.CreateJobObjectW(None, None)
        if not (self._handle
                and kernel.SetInformationJobObject(self._handle, _EXTENDED_LIMIT_INFORMATION,
                                                   ctypes.byref(limits), ctypes.sizeof(limits))
                and kernel.AssignProcessToJobObject(self._handle, int(proc._handle))):
            error = ctypes.WinError(ctypes.get_last_error())
            proc.kill()
            self.close()
            raise error
        ctypes.WinDLL("ntdll").NtResumeProcess(wintypes.HANDLE(int(proc._handle)))

    def stop(self):
        """Stop everything in the job."""
        if self._handle:
            self._kernel.TerminateJobObject(self._handle, 1)

    def close(self):
        """Let the job go, which stops anything still in it."""
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None
