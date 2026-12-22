# Command Definitions
All keys that have a command field directly under them will be treated as a command definition by yaml_runner.<br>
The value of the command key is expected to be a string or a list of commands to be run when the parent key is called through yaml_runner.
> *Some of the behaviors of the commands can be altered by settings in the [global configuration](./global_configuration.md).*

## Optional Keys
Optionally the below keys can be included to a command section:
- **description**: The value of this key will be shown as the help message for the command when `--help` is used with yaml runner.
- **params**: This section allows parameters to be defined for the command.
  - **passthrough**: If true, all arguments following the yaml_runner command are given to each shell command as its positional parameters, as a shell script receives them: use `"$@"` for all of them, `$1` for the first, `$#` for how many. Quoting is kept (`"b c"` stays one argument), and nothing in an argument is run as shell code. With no arguments, `"$@"` gives nothing at all. The command yaml_runner reports or plans starts with a `set -- <arguments>` line that does this.
    > *This is currently the only parameter supported. An example for it can be found [here](#command-with-passthrough-arguments).*

- **timeout**: Seconds each shell line may run. When it expires, the line's whole process group is sent SIGTERM, then SIGKILL 2 seconds later; the result is marked timed out with exit code 124. An example is [here](#command-with-a-timeout-and-hang-check).
- **hang_after**: Seconds a shell line may go without writing any output, on stdout or stderr. It's stopped the same way as for `timeout`, with the reason `hang`. Any output resets the check, including a partial line or an `XTS-HEARTBEAT` line.
- **env**: Variables for the command. See [environment](#environment).
- **env_file**: A file, or a list of files, of `KEY=VALUE` lines. See [environment](#environment).
- **steps**: Makes the command a parent that runs other commands by name, in place of `command`. See [steps](#steps).

Any other key (for example `inputs`, `safety`, `level` or `covers`) is kept, unchanged, in the command's `metadata`, where callers using yaml_runner as a library can read it. yaml_runner itself doesn't act on it.

A command with a `timeout` or `hang_after` runs in its own session. A command without one runs in yaml_runner's own session, so terminal prompts (for example `sudo`) and Ctrl-C reach it directly.

In hierarchical mode, a key named `timeout`, `hang_after`, `steps` or `env_file` whose value is a mapping is read as a subcommand, and an `env` mapping holding a command is read as a group.

## Steps
A parent command lists `steps`. Each step names another command and runs it; the steps run in order and stop at the first step that fails.

| Step key | Meaning |
|---|---|
| `run` | Required. The command to run, as a dotted path (`build`, `test.core`). It's looked up beside the parent first, then from the top of the config. A step can be written as just the name: `- build`. |
| `name` | The step's name in results and for `--from-step`/`--only-step`. Defaults to `run`. Names are unique within a parent. |
| `description` | Shown in the step banner and results. Defaults to the command's description. |
| `timeout`, `hang_after` | Limits for every shell line the step runs, including those under a parent command it names. They override the limits of the commands it runs; a nearer step's override an outer step's. A parent command's own `timeout` and `hang_after` apply to its steps' commands that set none. |
| `continue_on_error` | `true` to run the next step even if this one fails. |
| `args` | Arguments for the command, as a list or a string, as if typed after its name. A string is split by shell quoting rules, so `'"hello world"'` is one argument. |
| `env`, `env_file` | Variables for this step only. |

A step can name another parent command; nested step names are reported as `parent/child`. A step naming an unknown command, or steps that loop, are refused when the config loads.

Run a parent with `--from-step <name>` to resume from that step, or `--only-step <name>` to run that step alone. Before each step, `==> step <name>: <description>` is written to stderr.

## Environment
`env` and `env_file` can be set at four levels: the top of the config file, a group, a command and a step. Inner levels override outer ones. Within a level, `env_file` files are loaded first, then `env` is applied in the order written.

- `${VAR}` and `${VAR:-default}` expand against the variables set so far, starting from yaml_runner's own environment. An unset `${VAR}` expands to nothing.
- A value of `null` unsets the variable.
- `env_file` lines are `KEY=VALUE`; blank lines, `#` comments and a leading `export` are allowed, and one pair of quotes around the value is removed. Relative paths are read from the config file's directory.
- For a step, the parent's variables apply first, then the named command's groups and its own, then the step's.

A command passes a variable to the commands and steps after it by printing a line `XTS-EXPORT KEY=VALUE`, on stdout or stderr. The line is never echoed. An exported variable overrides the config's `env` for every command after it, including where another `env` value refers to it with `${KEY}`.

## Output and pipes
stdin is passed through to the command, and stdout carries only the command's own output, so one yaml_runner can be piped into another. Lines a command writes to stdout starting `XTS-PROGRESS` or `XTS-HEARTBEAT` are moved to stderr. Step banners, timeout notices and yaml_runner's errors also go to stderr.

## Ignored Sections
Sections in the config without a command key are ignored, except for the [Global configuration section](./global_configuration.md).
The top-level `functions` section is never treated as commands: it holds snippets that commands use as `{{name}}` (see [Functions](./functions.md)).

## Examples of Command Definitions
All of these examples can be tested by pasting the yaml snippet into a file called `example_config.yml` and then running the command shown.

* [Simple Command](#simple-command)
* [Command with Passthrough Arguments](#command-with-passthrough-arguments)
* [List Commands](#list-commands)
* [List Command with Passthrough Arguments](#list-command-with-passthrough-arguments)
* [Command with a Timeout and Hang Check](#command-with-a-timeout-and-hang-check)
* [Parent Command with Steps, Environment and Exports](#parent-command-with-steps-environment-and-exports)

### Simple Command
```yaml
hello_world:
  command: echo "hello world"
  description: Print hello world in stdout.
```
Example Usage:<br>
`yaml_runner -c example_config.yml run hello_world`

Expected Outcome:<br>
`hello world` is printed in the console.

### Command with Passthrough Arguments
```yaml
echo_passthrough:
  command: echo $@
  description: Print all arguments passed after echo_passthrough.
  params:
    passthrough: true
```
Example Usage:<br>
`yaml_runner -c example_config.yml echo_passthrough Hello Test User!`

Expected Outcome:<br>
`Hello Test User!` is printed in the console.

Each argument is a separate shell argument, so `"$@"` keeps quoting and `$#` counts them:
```yaml
count_args:
  command: printf '<%s>' "$@"; echo " ($# arguments)"
  params:
    passthrough: true
```
`yaml_runner -c example_config.yml count_args a "b c"` prints `<a><b c> (2 arguments)`.

### List Commands
```yaml
list:
  description: Run each command listed in the command.
  command:
    - echo "echo 1"
    - echo "echo 2"
    - echo "echo 3"
    - echo "echo 4"
```
> *If a command fails in a list command, yaml runner will exit with the highest non-zero exit code.*

Example Usage:<br>
`yaml_runner -c example_config.yml list`

Expected Outcome:<br>
The following should be printed in the console.
```
echo 1
echo 2
echo 3
echo 4
```

### List Command with Passthrough Arguments
```yaml
list_passthough:
  description: Run each command listed, substituting the extra args in.
  command:
    - echo "echo 1"
    - echo "$@"
    - echo "echo 2"
    - echo "$@"
  params:
    passthrough: true
```

Example Usage:<br>
`yaml_runner -c example_config.yml list_passthrough Hello Test User!`

Expected Outcome:<br>
The follow should be printed in the console.
```
echo 1
Hello Test User!
echo 2
Hello Test User
```

### Command with a Timeout and Hang Check
```yaml
flash:
  description: Flash the board.
  command: ./flash.sh
  timeout: 600
  hang_after: 60
```
Example Usage:<br>
`yaml_runner -c example_config.yml flash`

Expected Outcome:<br>
`flash.sh` is stopped, with exit code 124, if it runs for more than 600 seconds or writes nothing for 60 seconds.

### Parent Command with Steps, Environment and Exports
```yaml
env:
  OUT_DIR: ${OUT_DIR:-/tmp/out}

build:
  command:
    - echo "building into $OUT_DIR"
    - echo "XTS-EXPORT IMAGE=$OUT_DIR/image.bin"
flash:
  command: echo "flashing $IMAGE"
check:
  command: echo "checking $BOARD"

release:
  description: Build, flash and check.
  steps:
    - build
    - run: flash
      description: Flash the image
    - run: check
      env:
        BOARD: board-a
```
Example Usage:<br>
`yaml_runner -c example_config.yml release`<br>
`yaml_runner -c example_config.yml release --from-step check`

Expected Outcome:<br>
The following is printed on stdout, with a `==> step` line before each step on stderr. The second command resumes at `check` and prints only its line.
```
building into /tmp/out
flashing /tmp/out/image.bin
checking board-a
```
