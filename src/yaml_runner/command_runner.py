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
"""Takes a list of commands and runs them.

Each command runs through the shell. Its stdout and stderr are echoed as
they arrive and captured for the result.

When a timeout or a hang check applies, the command runs in its own
session (its own process group), so that on expiry the whole group,
including any child processes, can be stopped: SIGTERM first, then
SIGKILL after a short grace period. The result is then marked
``timed_out`` with exit code 124, the same as GNU ``timeout``. Without a
timeout or hang check, commands run exactly as in earlier releases, in
yaml_runner's own process group, so terminal prompts and Ctrl-C behave as
before.

On Windows the shell is the bash of Git for Windows, and a job object
takes the place of the process group (see ``windows``).

Clean pipes: stdin is passed through to the command, and stdout carries
only the command's own output. ``XTS-PROGRESS`` and ``XTS-HEARTBEAT`` lines
a command writes to stdout are moved to stderr. ``XTS-EXPORT KEY=VALUE``
lines (on either stream) are captured into the result's ``exports`` and
never echoed; later commands in the same list see the variable.
"""
import codecs
import io
import itertools
import locale
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

from . import windows
from .models import CompletedCommand

#: Exit code given to a command stopped by a timeout or hang check.
TIMEOUT_EXIT_CODE = 124
#: Seconds between SIGTERM and SIGKILL when stopping a command.
KILL_GRACE_S = 2.0
#: How often a supervised command is checked, in seconds.
_POLL_S = 0.05
#: Seconds to wait for output readers once a command has been stopped.
_READER_JOIN_S = 1.0

TIMEOUT_REASON = "timeout"
HANG_REASON = "hang"

#: Lines starting with these words, written to stdout, are moved to stderr.
DIVERTED_MARKERS = ("XTS-PROGRESS", "XTS-HEARTBEAT")
#: A line ``XTS-EXPORT KEY=VALUE`` exports KEY to the commands after it.
EXPORT_MARKER = "XTS-EXPORT"
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def run_commands(commands: list[str],
                 fail_fast: bool,
                 timeout: float | None = None,
                 hang_after: float | None = None,
                 env: dict[str, str] | None = None,
                 protected: frozenset[str] | set[str] = frozenset()) -> list[CompletedCommand]:
    """Run a list of shell commands in order and return their results.

    Args:
        commands: The shell strings to run.
        fail_fast: Stop after the first command that exits non-zero.
        timeout: Optional limit, in seconds, for each command. A command
            still running when it expires is stopped and marked timed out.
        hang_after: Optional hang check, in seconds. A command that writes
            no output for this long is stopped and marked timed out with
            the reason ``hang``.
        env: The complete environment for the commands. None means inherit
            yaml_runner's own environment, as before.
        protected: Variable names a command may not export (secrets).

    Returns:
        A list of CompletedCommands, one for each command that ran.
    """
    completed_commands = []

    for command in commands:
        completed_command = _run_command(command, timeout=timeout, hang_after=hang_after,
                                         env=env)
        for key in protected:
            completed_command.exports.pop(key, None)
        if completed_command.exports:
            env = dict(os.environ if env is None else env)
            env.update(completed_command.exports)
        completed_commands.append(completed_command)
        if fail_fast and completed_command.exit_code > 0:
            break
    return completed_commands


def _run_command(command: str,
                 timeout: float | None = None,
                 hang_after: float | None = None,
                 env: dict[str, str] | None = None) -> CompletedCommand:
    """Runs a command in the shell, captures both stdout and stderr,
    prints them in real-time, and returns them.

    Args:
        command: The shell string to run.
        timeout: Optional limit in seconds for the command.
        hang_after: Optional limit in seconds without any output.
        env: Optional complete environment for the command.

    Returns:
        A CompletedCommand holding the exit code, the captured output, the
        command string, when it started and how long it took.
    """
    supervised = timeout is not None or hang_after is not None
    started_at = datetime.now(timezone.utc)
    start = time.monotonic()
    activity = _Activity(start)
    reason = None

    args = command
    in_job = supervised and windows.IS_WINDOWS
    if windows.IS_WINDOWS:
        args, env = windows.shell(command, env)
    with subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=not windows.IS_WINDOWS,
        env=env,
        start_new_session=supervised,
        creationflags=windows.CREATE_SUSPENDED if in_job else 0
    ) as proc:
        job = windows.Job(proc) if in_job else None
        # One counter for both streams, so the export read last wins.
        order = itertools.count()
        stdout_reader = _StreamReader(proc.stdout, sys.stdout, activity, order,
                                      divert=sys.stderr)
        stderr_reader = _StreamReader(proc.stderr, sys.stderr, activity, order)
        readers = (stdout_reader, stderr_reader)
        for reader in readers:
            reader.start()

        if supervised:
            try:
                reason = _supervise(proc, readers, start, timeout, hang_after, activity, job)
            except KeyboardInterrupt:
                _stop_group(proc, job)
                raise
            finally:
                if job:
                    job.close()
        return_code = proc.wait()
        for reader in readers:
            reader.join(_READER_JOIN_S if reason else None)

    if reason:
        limit = timeout if reason == TIMEOUT_REASON else hang_after
        what = "timed out" if reason == TIMEOUT_REASON else "produced no output"
        sys.stderr.write(f"yaml_runner: command {what} after {limit:g}s and was stopped: "
                         f"{command}\n")
        sys.stderr.flush()
        return_code = TIMEOUT_EXIT_CODE

    return CompletedCommand(return_code, stdout_reader.text(), stderr_reader.text(),
                            command=command,
                            started_at=started_at,
                            duration_s=time.monotonic() - start,
                            timed_out=reason is not None,
                            timeout_reason=reason,
                            exports=_merge_exports(stdout_reader, stderr_reader))


def _merge_exports(*readers: "_StreamReader") -> dict[str, str]:
    """Every stream's exports; where two set one key, the one read last wins."""
    latest = {}
    for reader in readers:
        for key, (seq, value) in reader.ordered_exports.items():
            if key not in latest or seq > latest[key][0]:
                latest[key] = (seq, value)
    return {key: value for key, (_, value) in latest.items()}


def _supervise(proc: subprocess.Popen,
               readers: tuple,
               start: float,
               timeout: float | None,
               hang_after: float | None,
               activity: "_Activity",
               job: "windows.Job | None" = None) -> str | None:
    """Watch a command until it and its output streams finish.

    Returns None if it finished, or the reason it was stopped.
    """
    while proc.poll() is None or any(reader.is_alive() for reader in readers):
        now = time.monotonic()
        if timeout is not None and now - start >= timeout:
            _stop_group(proc, job)
            return TIMEOUT_REASON
        if hang_after is not None and now - activity.last >= hang_after:
            _stop_group(proc, job)
            return HANG_REASON
        time.sleep(_POLL_S)
    return None


def _stop_group(proc: subprocess.Popen, job: "windows.Job | None" = None):
    """Stop a command's whole process group: SIGTERM, then SIGKILL.

    On Windows everything in the command's job is stopped at once.
    """
    if job:
        job.stop()
        return
    pgid = proc.pid
    if not _signal_group(pgid, signal.SIGTERM):
        return
    deadline = time.monotonic() + KILL_GRACE_S
    while time.monotonic() < deadline:
        proc.poll()
        if not _signal_group(pgid, 0):
            return
        time.sleep(_POLL_S)
    _signal_group(pgid, signal.SIGKILL)


def _signal_group(pgid: int, sig: int) -> bool:
    """Send a signal to a process group. Returns False if the group is gone."""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False
    return True


class _Activity:
    """Records when a command last wrote output."""
    def __init__(self, now: float):
        self.last = now

    def touch(self):
        """Record output now."""
        self.last = time.monotonic()


class _StreamReader(threading.Thread):
    """Reads a command's output stream, echoes it and captures it.

    Output is read in chunks rather than lines, so output without a newline
    (a prompt, or a row of progress dots) is shown at once and counts as
    activity for the hang check. Only text that might still start a
    marker line this stream handles is held back until its line is
    complete.
    """
    def __init__(self,
                 stream: io.IOBase,
                 output: io.TextIOBase,
                 activity: _Activity,
                 order: "itertools.count",
                 divert: io.TextIOBase | None = None):
        super().__init__(daemon=True)
        # Read from a duplicate, so the descriptor stays ours even if a
        # stopped command left a process holding the pipe open after
        # Popen has closed its own copy.
        self._fd = os.dup(stream.fileno())
        self._output = output
        self._divert = divert
        self._activity = activity
        self._chunks: list[str] = []
        self._pending = ""
        self._mid_line = False
        self._order = order
        #: Each exported key with when it was read, counted across both streams.
        self.ordered_exports: dict[str, tuple[int, str]] = {}
        self._decoder = codecs.getincrementaldecoder(
            "utf-8" if windows.IS_WINDOWS else locale.getpreferredencoding(False)
        )(errors="replace")

    def run(self):
        try:
            while True:
                try:
                    data = os.read(self._fd, 65536)
                except OSError:
                    data = b""
                final = data == b""
                if data:
                    self._activity.touch()
                text = self._decoder.decode(data, final=final)
                if text:
                    self._feed(text)
                if final:
                    if self._pending:
                        self._line(self._pending)
                        self._pending = ""
                    break
        finally:
            os.close(self._fd)

    def _feed(self, text: str):
        """Route text: whole marker lines are handled, everything else is echoed."""
        while text:
            if self._mid_line:
                newline = text.find("\n")
                if newline < 0:
                    self._emit(text)
                    return
                self._emit(text[:newline + 1])
                text = text[newline + 1:]
                self._mid_line = False
                continue
            buffered = self._pending + text
            self._pending = ""
            newline = buffered.find("\n")
            if newline >= 0:
                self._line(buffered[:newline + 1])
                text = buffered[newline + 1:]
                continue
            if self._may_be_marker(buffered):
                self._pending = buffered
                return
            self._emit(buffered)
            self._mid_line = True
            return

    def _may_be_marker(self, text: str) -> bool:
        """True if text, the start of a line, could still become a marker line.

        Only the markers this stream handles count, and only while text is
        a prefix of one, or the marker followed by a space. Anything else
        (``XTS-DEVICE password: ``) is shown at once.
        """
        markers = (EXPORT_MARKER,) + (DIVERTED_MARKERS if self._divert is not None else ())
        for marker in markers:
            if marker.startswith(text):
                return True
            if text.startswith(marker) and text[len(marker)] == " ":
                return True
            if text == marker + "\r":  # a CRLF line whose \n is still to come
                return True
        return False

    def _line(self, line: str):
        """Handle one whole line."""
        content = line.rstrip("\r\n")
        word, _, rest = content.partition(" ")
        if word == EXPORT_MARKER:
            key, sep, value = rest.partition("=")
            if sep and _ENV_NAME.match(key):
                self.ordered_exports[key] = (next(self._order), value)
                return
        if self._divert is not None and word in DIVERTED_MARKERS:
            self._divert.write(line)
            self._divert.flush()
            return
        self._emit(line)

    def _emit(self, text: str):
        self._chunks.append(text)
        self._output.write(text)
        self._output.flush()

    def text(self) -> str:
        """Everything captured so far."""
        return "".join(self._chunks)
