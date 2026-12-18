# YamlRunner Module Reference

This is the public interface of yaml_runner, frozen at 2.4.0. Within major version 2, changes only add: new optional arguments, new keyword fields with defaults, new config keys. Renaming, removing or changing the meaning of anything listed here needs a new major version. Anything not listed here (modules starting with `_`, `ParsedCommand`, the parser and config readers) is internal.

Import the public names from the package:

```python
from yaml_runner import (YamlRunner, CompletedCommand, CommandNode, StepNode, EnvLayer,
                         ArgumentNode,
                         TIMEOUT_EXIT_CODE, YamlRunnerError, ConfigError, ConfigLoadError,
                         ConfigValidationError, InvalidCommandError)
```

## Running a command

```mermaid
sequenceDiagram
    participant Caller
    participant YamlRunner
    participant Shell
    Caller->>YamlRunner: YamlRunner(config, hierarchical=True)
    Note over YamlRunner: reads the config, checks steps for unknown commands and loops
    Caller->>YamlRunner: plan(args)
    YamlRunner-->>Caller: list[str] (nothing runs)
    Caller->>YamlRunner: execute(args, timeout=, hang_after=, secrets=)
    loop each step, each shell line
        YamlRunner->>Shell: run with resolved env, stdin passed through
        Shell-->>YamlRunner: stdout, stderr, XTS-EXPORT lines
    end
    YamlRunner-->>Caller: list[CompletedCommand]
```

## YamlRunner

`YamlRunner(config, program='', hierarchical=False, fail_fast=True, parser_class=argparse.ArgumentParser, timeout=None, hang_after=None, env_dir=None)`

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `config` | `dict`, open file or `str` path | required | The YAML config. |
| `program` | `str` | `''` | Program name shown in help. |
| `hierarchical` | `bool` | `False` | Nested keys are subcommands. |
| `fail_fast` | `bool` | `True` | Stop a command list at the first line that exits above 0. |
| `parser_class` | `type[argparse.ArgumentParser]` | `ArgumentParser` | Parser class to build with. |
| `timeout` | `float` seconds or `None` | `None` | Timeout for each shell line when the command doesn't set one. |
| `hang_after` | `float` seconds or `None` | `None` | Hang check for each shell line when the command doesn't set one. |
| `env_dir` | `str` or `None` | `None` | Directory relative `env_file` paths are read from. `None` means the config file's directory when `config` is a path or an open file, otherwise the current directory. |

Raises `ConfigLoadError` when the config can't be read and `ConfigValidationError` when it is invalid, including a step naming an unknown command and steps that loop.

| Member | Returns | Meaning |
|---|---|---|
| `config` (property, settable) | `dict` | A copy of the config in use. Setting it reloads the commands. |
| `commands` (property) | `dict[str, CommandNode]` | The command tree, top-level name to node. |
| `get_command(path)` | `CommandNode` | The node at `path`: a list of names, a dotted string (`"run.build"`) or a full argument list (names are followed as far as they match; the rest is ignored). Raises `InvalidCommandError` if the first name is unknown. |
| `plan(args, config=None)` | `list[str]` | The shell lines `execute(args)` would run, in order, without running anything. For a parent command, every step's lines as if no step fails. Raises `InvalidCommandError` for invalid arguments. |
| `execute(args, config=None, *, timeout=None, hang_after=None, secrets=None)` | `list[CompletedCommand]` | Runs the command. One result per shell line that ran. |
| `resolve_env(args)` | `dict[str, str \| None]` | The variables the config sets for the command (file, groups, command), applied over the current environment, without running it. `None` marks a variable the config unsets. Secrets and run-time exports are not included. |
| `env_exports(args)` | `str` | `resolve_env(args)` as shell lines for `eval "$(...)"`: `export KEY='value'` or `unset KEY`. |
| `run(args, config=None)` | `tuple[list[str], list[str], list[int]]` | Legacy form of `execute()`: stdout, stderr and exit code lists. |
| `get_completion(shell)` | `list[str]` | Shell completion candidates. |

`execute()` arguments `timeout` and `hang_after` override every other setting. The order for each shell line is: `execute()` argument, then the step's key, then the command's key, then the `YamlRunner` default.

`secrets` is a `dict[str, str]` put into every command's environment last. A command can't replace a secret with `XTS-EXPORT`.

## CompletedCommand

A dataclass. The first three fields are positional; the rest are keyword fields with defaults. Results sort by `exit_code`, `stdout`, `stderr` only, so `max(results)` is the worst exit code.

| Field | Type | Meaning |
|---|---|---|
| `exit_code` | `int` | The exit code; `124` (`TIMEOUT_EXIT_CODE`) when stopped by a timeout or hang check; negative when killed by another signal. |
| `stdout` | `str` | The command's stdout, without `XTS-` marker lines. |
| `stderr` | `str` | The command's stderr, without `XTS-EXPORT` lines. |
| `command` | `str` | The final shell line that ran. |
| `started_at` | `datetime` (UTC) or `None` | When it started. |
| `duration_s` | `float` | How long it ran, in seconds. |
| `timed_out` | `bool` | `True` if yaml_runner stopped it. |
| `timeout_reason` | `str` or `None` | `"timeout"`, `"hang"` or `None`. |
| `step` | `str` or `None` | The step name for a command run as a step; nested steps are joined with `/`. |
| `description` | `str` or `None` | The step's description, or its command's. `None` outside steps. |
| `exports` | `dict[str, str]` | Variables the command exported with `XTS-EXPORT`. Left out of `to_dict()` and `repr()`. |

`to_dict()` returns every field except `exports` as JSON-ready values, with `started_at` as an ISO-8601 string.

## CommandNode, StepNode and EnvLayer

Pydantic models, read-only for callers.

| `CommandNode` field | Type | Meaning |
|---|---|---|
| `description` | `str \| None` | Help text. |
| `command` | `list[str] \| None` | Shell lines; `None` for a group or a parent command. |
| `steps` | `list[StepNode] \| None` | Steps of a parent command. |
| `arguments` | `dict[str, ArgumentNode]` | Positional arguments. |
| `passthrough` | `bool` | Extra arguments replace `$@`. |
| `subcommands` | `dict[str, CommandNode]` | Child commands (hierarchical mode). |
| `timeout`, `hang_after` | `float \| None` | The command's limits, in seconds. |
| `env_layer` | `EnvLayer` | The command's own `env` and `env_file`. |
| `outer_env` | `list[EnvLayer]` | Simple mode: `env` of the sections around the command, outermost first. |
| `metadata` | `dict[str, Any]` | Every key of the command other than `command`, `args`, `params`, `steps` and subcommands, as written (for example `description`, `timeout`, `inputs`, `safety`, `level`, `covers`). |

| `StepNode` field | Type | Meaning |
|---|---|---|
| `run` | `str` | The command to run, as a dotted path. |
| `name` | `str \| None` | The step's name; `label` gives `name` or `run`. |
| `description` | `str \| None` | Shown in results. |
| `timeout`, `hang_after` | `float \| None` | Limits for the step's shell lines. |
| `continue_on_error` | `bool` | Run the next step even if this one fails. |
| `args` | `list[str]` | Arguments for the command. |
| `env_layer` | `EnvLayer` | The step's `env` and `env_file`. |
| `metadata` | `dict[str, Any]` | Every key of the step except `run`. |

| `EnvLayer` field | Type | Meaning |
|---|---|---|
| `env` | `dict[str, str \| None]` | Variables, applied in order; `None` unsets. |
| `env_file` | `list[str]` | Files of `KEY=VALUE` lines, loaded before `env`. |

## Output contract

| Stream | Carries |
|---|---|
| stdin | Passed through to the command. |
| stdout | Only the command's own output. |
| stderr | The command's stderr, `XTS-PROGRESS` and `XTS-HEARTBEAT` lines the command wrote to stdout, step banners (`==> step <name>: <description>`), timeout notices and yaml_runner's errors. |

`XTS-EXPORT KEY=VALUE` lines, on either stream, are never echoed.

## Exceptions

| Exception | Raised when |
|---|---|
| `YamlRunnerError` | Base class of the others. |
| `ConfigError` | Base class of config errors. |
| `ConfigLoadError` | The config or an `env_file` can't be read or parsed. |
| `ConfigValidationError` | The config is invalid. |
| `InvalidCommandError` | The arguments don't name a valid command, or a step's `args` are invalid. |
