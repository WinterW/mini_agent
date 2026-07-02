# Skills

The skill subsystem consumes the de-facto SKILL.md format used by Claude Code, Cursor and Codex. We do not invent a new format — point us at any existing skills directory and it works.

## SKILL.md contract

```markdown
---
name: my-skill
description: One short paragraph the LLM uses to decide whether to load this skill.
allowed-tools: [fs_read, http_fetch]   # optional whitelist
license: MIT                           # informational
---

# Body

Free-form markdown read by the LLM AFTER it calls `load_skill(name)`.
You may reference files in this same directory; the agent has fs/shell tools.
```

Field-name aliases are tolerated:

| Canonical            | Aliases accepted                          |
|----------------------|-------------------------------------------|
| `description`        | `desc`                                    |
| `allowed-tools`      | `allowed_tools`                           |
| `triggers`           | `when_to_use`, `when-to-use`              |

A skill without a `description` is skipped (would be useless to the model).

## Sources

`SkillSource` is a 1-method protocol returning a local directory ready to scan:

| Implementation       | Configured via             | Purpose                              |
|----------------------|----------------------------|--------------------------------------|
| `LocalDirSource`     | `SKILLS_PATHS`             | scan an existing folder              |
| `GitSource`          | `SKILLS_REPOS`             | shallow-clone a repo into the cache  |
| `HttpSource`         | (programmatic)             | fetch from a remote JSON index       |

Adding a new source = implement `SkillSource` and add a branch in `_build_sources()` in [mini_agent/state.py](../mini_agent/state.py).

## Discovery & indexing

[mini_agent/skills/loader.py](../mini_agent/skills/loader.py):

1. Walks each source root for `**/SKILL.md`, max depth 6, skipping `.git`, `node_modules`, `__pycache__`, `.venv`, etc.
2. Splits frontmatter from body via the regex `^---\n(.*?)\n---\n(.*)$`.
3. Parses YAML, applies field aliases.
4. Falls back to a path-derived name when frontmatter omits `name`.
5. Marks the record `trusted` if the SKILL.md sits under `SKILLS_TRUSTED_PATHS`.
6. Earlier entries in `SKILLS_PATHS` win on name collision.

## Triggering — three paths, all coexist

1. **Automatic (default)**: at startup we inject a `name + description` index into the system prompt. The model decides when to call `load_skill`. Don't load speculatively — that's the prompt's instruction.
2. **Manual**: the UI may send a `/skill <name>` command (the frontend can simply prepend a forced `load_skill` tool_call to the next request).
3. **Preload**: comma-separated names in `SKILLS_PRELOAD` are loaded eagerly into the system prompt with their full body.

When the index exceeds `SKILL_MAX_INITIAL_LIST` (default 80), the system prompt is truncated; the model can still find the rest via `list_skills(query=...)`.

## Tools the model gets

| Tool                     | Effect                                                           |
|--------------------------|------------------------------------------------------------------|
| `list_skills(query="")`  | Substring/keyword search over the registry.                      |
| `load_skill(name)`       | Returns full body + `root` path + `allowed_tools`. Marks active. |
| `run_skill_script(...)`  | Run a script inside a **trusted** skill's directory.             |

The Agent observes calls to `load_skill` and emits `Event("skill_loaded", ...)` for the UI to render. After load, the next turn's tool list is intersected with the skill's `allowed_tools` (if declared).

## Security model

| Layer              | Enforcement                                                            |
|--------------------|------------------------------------------------------------------------|
| Trust              | `run_skill_script` refuses if the skill is not under `SKILLS_TRUSTED_PATHS`. |
| Allowed-tools      | Active skill's `allowed-tools` list intersects the registry next turn. |
| Audit events       | `skill_loaded` and `skill_script_executed` are visible in the SSE stream and logged. |
| Future: signing    | `SkillSource.verify(record)` hook reserved for v2.                     |

By default, third-party skills can be **read** (their body becomes part of the model's context) but cannot trigger their own scripts. Promote a path into `SKILLS_TRUSTED_PATHS` only after auditing it.

`/api/skills/refresh` updates the existing in-memory `SkillRegistry` in place when one already exists. Shared runners keep seeing the refreshed records without needing process restart.

`SKILLS_PRELOAD=name1,name2` eagerly appends those skill bodies to the system prompt at agent construction time. Unknown names are logged and skipped.

## Adding / installing a skill (3 steps)

1. Drop a folder containing `SKILL.md` into one of `SKILLS_PATHS`, OR add a Git URL to `SKILLS_REPOS`.
2. Restart the server, or `POST /api/skills/refresh`.
3. Open the UI's Skills panel to confirm it's listed. To make it always-on, add its name to `SKILLS_PRELOAD`.

## Authoring a new skill

```yaml
---
name: refund-policy
description: Use when a user asks about returns, refunds, or store credit.
allowed-tools: [fs_read]
---
```

Body:

```markdown
1. Greet the user.
2. Read `policy.md` (in this directory) for the canonical rules.
3. Answer using only that policy — never invent.
```

Place under `./skills/refund-policy/SKILL.md` (and `policy.md` next to it).
