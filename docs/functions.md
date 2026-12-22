# Functions
A config can hold reusable command snippets in a top-level `functions` section.
A command uses one by writing `{{name}}`; yaml_runner replaces it with the function's command when the config is loaded.
Functions are never commands themselves, so they are not shown in `--help` and cannot be run directly.
The section is optional: a config without it behaves as before.

```yaml
functions:
  pretty_json:
    description: Indent the JSON read from stdin.
    command: python3 -c "import sys, json; print(json.dumps(json.load(sys.stdin), indent=2))"

status:
  description: Show the status as indented JSON.
  command: curl -s http://localhost:8080/status | {{pretty_json}}
```

## Rules
- Each function is a mapping with a non-empty string `command`; `description` is optional.
- Names use only letters, digits and `_`.
- Surrounding whitespace is removed from a function's command, so a `|` block scalar can sit inside a longer command.
- `{{name}}` also fills in a command's `args` when the command runs. A function's command may use the `args` of the command that uses it, but not other functions. An option is used by its argparse name: `--name` is `{{name}}`, `--dry-run` is `{{dry_run}}`.
- yaml_runner refuses to load the config, naming the command, when:
  - a `{{name}}` is neither a function nor one of the command's `args`;
  - a name is both a function and one of the command's `args`;
  - a function uses another function.

A runnable example is in [examples/functions_config.yml](../examples/functions_config.yml):
```
yaml_runner -c examples/functions_config.yml run pipeline
```
