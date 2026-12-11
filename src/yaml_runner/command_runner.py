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
"""
import codecs
import io
import locale
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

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


def run_commands(commands: list[str],
                 fail_fast: bool,
                 timeout: float | None = None,
                 hang_after: float | None = None) -> list[CompletedCommand]:
    """Run a list of shell commands in order and return their results.

    Args:
        commands: The shell strings to run.
        fail_fast: Stop after the first command that exits non-zero.
        timeout: Optional limit, in seconds, for each command. A command
            still running when it expires is stopped and marked timed out.
        hang_after: Optional hang check, in seconds. A command that writes
            no output for this long is stopped and marked timed out with
            the reason ``hang``.

    Returns:
        A list of CompletedCommands, one for each command that ran.
    """
    completed_commands = []

    for command in commands:
        completed_command = _run_command(command, timeout=timeout, hang_after=hang_after)
        completed_commands.append(completed_command)
        if fail_fast and completed_command.exit_code > 0:
            break
    return completed_commands


def _run_command(command: str,
                 timeout: float | None = None,
                 hang_after: float | None = None) -> CompletedCommand:
    """Runs a command in the shell, captures both stdout and stderr,
    prints them in real-time, and returns them.

    Args:
        command: The shell string to run.
        timeout: Optional limit in seconds for the command.
        hang_after: Optional limit in seconds without any output.

    Returns:
        A CompletedCommand holding the exit code, the captured output, the
        command string, when it started and how long it took.
    """
    supervised = timeout is not None or hang_after is not None
    started_at = datetime.now(timezone.utc)
    start = time.monotonic()
    activity = _Activity(start)
    reason = None

    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=True,
        start_new_session=supervised
    ) as proc:
        stdout_reader = _StreamReader(proc.stdout, sys.stdout, activity)
        stderr_reader = _StreamReader(proc.stderr, sys.stderr, activity)
        readers = (stdout_reader, stderr_reader)
        for reader in readers:
            reader.start()

        if supervised:
            try:
                reason = _supervise(proc, readers, start, timeout, hang_after, activity)
            except KeyboardInterrupt:
                _stop_group(proc)
                raise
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
                            timeout_reason=reason)


def _supervise(proc: subprocess.Popen,
               readers: tuple,
               start: float,
               timeout: float | None,
               hang_after: float | None,
               activity: "_Activity") -> str | None:
    """Watch a command until it and its output streams finish.

    Returns None if it finished, or the reason it was stopped.
    """
    while proc.poll() is None or any(reader.is_alive() for reader in readers):
        now = time.monotonic()
        if timeout is not None and now - start >= timeout:
            _stop_group(proc)
            return TIMEOUT_REASON
        if hang_after is not None and now - activity.last >= hang_after:
            _stop_group(proc)
            return HANG_REASON
        time.sleep(_POLL_S)
    return None


def _stop_group(proc: subprocess.Popen):
    """Stop a command's whole process group: SIGTERM, then SIGKILL."""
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
    activity for the hang check.
    """
    def __init__(self, stream: io.IOBase, output: io.TextIOBase, activity: _Activity):
        super().__init__(daemon=True)
        # Read from a duplicate, so the descriptor stays ours even if a
        # stopped command left a process holding the pipe open after
        # Popen has closed its own copy.
        self._fd = os.dup(stream.fileno())
        self._output = output
        self._activity = activity
        self._chunks: list[str] = []
        self._decoder = codecs.getincrementaldecoder(
            locale.getpreferredencoding(False))(errors="replace")

    def run(self):
        try:
            while True:
                try:
                    data = os.read(self._fd, 65536)
                except OSError:
                    data = b""
                final = data == b""
                text = self._decoder.decode(data, final=final)
                if text:
                    self._activity.touch()
                    self._chunks.append(text)
                    self._output.write(text)
                    self._output.flush()
                if final:
                    break
        finally:
            os.close(self._fd)

    def text(self) -> str:
        """Everything captured so far."""
        return "".join(self._chunks)
