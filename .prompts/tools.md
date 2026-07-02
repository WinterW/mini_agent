# Tools

A tool is a Python function decorated with `@tool`. The decorator inspects the signature, generates a JSON Schema, and adds it to the global `REGISTRY`. The Agent ships these to the LLM as OpenAI-format function tools.

## Type → JSON Schema mapping

| Python type            | JSON Schema     |
|------------------------|-----------------|
| `str`                  | `string`        |
| `int`                  | `integer`       |
| `float`                | `number`        |
| `bool`                 | `boolean`       |
| `list[T]`              | `array` of `T`  |
| `dict`                 | `object`        |
| `T \| None`            | `T`             |
| anything else          | `string`        |

Default values mark a parameter optional; arguments without defaults go into `required`.

## Conventions

- The first line of the docstring becomes the tool's `description`. Keep it ≤ 200 chars.
- Use only JSON-serializable parameter and return types.
- Bound output sizes (max 64–256 KiB) — large tool results blow up the model's context.
- Raise `ToolError("...")` for recoverable failures; the message is sent to the model so it can self-correct.
- Async or sync are both fine; the registry handles both via `asyncio.to_thread`.
- Built-in fs/edit/search tools must use the shared path policy in `mini_agent/tools/policy.py`; never resolve user paths directly.

## Adding a new tool (3 steps)

1. Create `mini_agent/tools/my_tool.py`:

```python
from .registry import tool, ToolError

@tool
def my_tool(target: str, count: int = 1) -> str:
    """Do something with TARGET, COUNT times."""
    if count < 0:
        raise ToolError("count must be non-negative")
    return f"did {count}x: {target}"
```

2. Import it once in [mini_agent/tools/__init__.py](../mini_agent/tools/__init__.py):

```python
from . import fs, http_fetch, my_tool, shell  # noqa: F401
```

3. Restart the server. The tool now appears in `/api/tools` and is offered to the LLM on the next chat call.

## Built-in tools

### Filesystem

All filesystem, edit, and search tools are constrained to `TOOL_WORKSPACE_ROOTS` (default `.`). Symlinks and absolute paths are resolved before access, so escaping an allowed root is rejected.

| Name              | Purpose                                                      |
|-------------------|--------------------------------------------------------------|
| `fs_read`         | Read a file with line numbers (`LINE|content`). Supports `start_line`/`end_line` range. |
| `fs_write`        | Write/append text to a file (creates parents).               |
| `fs_list`         | List directory entries.                                      |

### Editing (with auto-verification)

| Name              | Purpose                                                      |
|-------------------|--------------------------------------------------------------|
| `str_replace`     | Replace one exact `old_str` with `new_str`. Returns diff + lint result for code files. |
| `insert_lines`    | Insert content after a given line number.                    |
| `create_file`     | Create a new file (refuses to overwrite existing).           |

Edit tools automatically run a fast syntax lint (`ruff check --select E9,F63,F7,F82`) on code files (`.py`, `.js`, `.ts`, etc.) after each modification. The lint result is embedded in the tool's return value — the model cannot ignore errors.

### Search

| Name              | Purpose                                                      |
|-------------------|--------------------------------------------------------------|
| `grep`            | Regex search in files (via `rg`). Structured results: file, line, text. |
| `find_files`      | Glob-based recursive file discovery. Excludes `.git`, `node_modules`, `__pycache__`. |

### System

| Name              | Purpose                                                      |
|-------------------|--------------------------------------------------------------|
| `shell`           | Run a shell command, return stdout/stderr (capped 64KiB).    |
| `http_fetch`      | HTTP GET a URL (capped 256KiB).                              |

Tool exposure is controlled globally with `TOOL_MODE=all|none|allowlist`, `TOOL_ALLOWLIST`, and `TOOL_DENYLIST`. `shell` always runs from `SHELL_WORKING_DIR` when exposed. `http_fetch` rejects private/local resolved IPs unless `HTTP_FETCH_ALLOW_PRIVATE_IPS=true`, and can be restricted with `HTTP_FETCH_ALLOWED_HOSTS`.

### Skills

| Name              | Purpose                                                      |
|-------------------|--------------------------------------------------------------|
| `list_skills`     | Search skills by name/description.                           |
| `load_skill`      | Load a skill's full body and metadata.                       |
| `run_skill_script`| Run a script bundled in a trusted skill's directory.         |

See [skills.md](skills.md) for skill-related tools.
