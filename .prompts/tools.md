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

## Adding a new tool (3 steps)

1. Create `app/tools/my_tool.py`:

```python
from .registry import tool, ToolError

@tool
def my_tool(target: str, count: int = 1) -> str:
    """Do something with TARGET, COUNT times."""
    if count < 0:
        raise ToolError("count must be non-negative")
    return f"did {count}x: {target}"
```

2. Import it once in [app/tools/__init__.py](../app/tools/__init__.py):

```python
from . import fs, http_fetch, my_tool, shell  # noqa: F401
```

3. Restart the server. The tool now appears in `/api/tools` and is offered to the LLM on the next chat call.

## Built-in tools

| Name              | Purpose                                                      |
|-------------------|--------------------------------------------------------------|
| `shell`           | Run a shell command, return stdout/stderr (capped 64KiB).    |
| `fs_read`         | Read a UTF-8 file (capped 256KiB).                           |
| `fs_write`        | Write/append text to a file (creates parents).               |
| `fs_list`         | List directory entries.                                      |
| `http_fetch`      | HTTP GET a URL (capped 256KiB).                              |
| `list_skills`     | Search skills by name/description.                           |
| `load_skill`      | Load a skill's full body and metadata.                       |
| `run_skill_script`| Run a script bundled in a trusted skill's directory.         |

See [skills.md](skills.md) for skill-related tools.
