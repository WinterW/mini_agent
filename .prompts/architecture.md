# Architecture

## Components

```mermaid
flowchart LR
    UI["Web UI<br/>web/index.html"] -->|"POST /api/chat (SSE)"| API[FastAPI app]
    API --> Agent[Agent loop]
    Agent -->|"stream(messages, tools)"| Provider["LLMProvider protocol"]
    Provider --> OAI[OpenAICompatProvider]
    Provider --> ANT[AnthropicProvider]
    OAI --> OpenAI[(OpenAI / DeepSeek / Qwen / vLLM / Ollama)]
    ANT --> Claude[(Anthropic)]
    Agent -->|"invoke(name, args)"| Registry["Tool registry"]
    Registry --> Policy["Tool safety policy<br/>workspace roots / shell / fetch"]
    Registry --> ShellT[shell]
    Registry --> FsT[fs_read/write/list]
    Registry --> HttpT[http_fetch]
    Registry --> SkillsT[list_skills / load_skill / run_skill_script]
    SkillsT --> SkillReg[SkillRegistry]
    Agent -->|"SSE events"| API
```

## Dependency direction (strict)

```
api/        --> agent/, providers/, tools/, skills/, state.py
agent/      --> tools/, agent/messages.py, agent/prompts.py
providers/  --> agent/messages.py, openai/anthropic SDKs
tools/      --> (nothing internal)
skills/     --> tools/registry, skills/* internal
state.py    --> config, skills/*
```

`agent/` MUST NOT import vendor SDKs. `providers/` is the only place those imports live.

## Data flow per turn

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant Agent
    participant Provider
    participant Tool
    UI->>API: POST /api/chat {messages}
    API->>Agent: run(last_user)
    loop until done or max_steps
        Agent->>Provider: stream(messages, tool_schemas)
        Provider-->>Agent: token / tool_call events
        Agent-->>API: SSE token / tool_call
        opt tool_calls present
            Agent->>Tool: invoke(name, args)
            Tool-->>Agent: result (str)
            Agent-->>API: SSE tool_result
        end
        opt no tool_calls
            Agent-->>API: SSE done
        end
    end
```

## Why these splits

- **`agent/messages.py` as the only shared vocabulary**: lets us swap any provider without touching the loop. New SDKs only need to translate to/from `Message` and `Event`.
- **A single OpenAI-compat provider for five vendors**: OpenAI, DeepSeek, Qwen, vLLM, and Ollama all expose the same `/v1/chat/completions` shape; a `base_url` switch is the entire adapter logic.
- **Skills tools are regular tools**: `load_skill` is just another `@tool`. The model decides when to call it. The Agent observes the call by name to emit audit events.
- **Process-global SkillRegistry via ContextVar**: the Agent binds the registry per run so the global `@tool` functions can read it without dependency injection plumbing through every tool signature.
- **Tool policy is shared**: filesystem, edit, and search tools resolve paths through one workspace-root policy; shell and HTTP fetch read explicit config switches before executing.

For specifics on each box see the topical docs in `.prompts/`.
