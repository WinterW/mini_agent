# Architecture

## Components

```mermaid
flowchart LR
    UI["Web UI<br/>web/index.html"] -->|"POST /api/chat (SSE)"| API[FastAPI app]
    Service["Optional service client"] -->|"POST /api/service/*/chat (SSE)"| API
    API --> Orch["Scenario orchestrator"]
    Orch --> Memory["MemoryManager<br/>sessions / memories"]
    Orch --> SummaryAdapter["LLMSummarizer adapter"]
    SummaryAdapter --> Memory
    SummaryAdapter --> Provider
    Orch --> Agent[Agent loop]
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
orchestrators/ --> runner.py, orchestrator.py, memory/, agent/messages.py
services/   --> app public APIs only (optional extensions)
agent/      --> tools/, agent/messages.py, agent/prompts.py
providers/  --> agent/messages.py, openai/anthropic SDKs
tools/      --> (nothing internal)
skills/     --> tools/registry, skills/* internal
memory/     --> (no agent/tools/providers imports)
summarizer.py --> memory/ Summarizer protocol, providers/, agent/messages.py
state.py    --> config, skills/*, memory/, runner.py, orchestrators/
```

`agent/` MUST NOT import vendor SDKs. `providers/` is the only place those imports live.

## Data flow per turn

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant Orchestrator
    participant Memory
    participant Agent
    participant Provider
    participant Tool
    UI->>API: POST /api/chat {messages}
    API->>Orchestrator: run(last_user)
    Orchestrator->>Memory: load scoped session + memories
    Orchestrator->>Agent: run(messages)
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
    Orchestrator->>Memory: append new messages
```

## Why these splits

- **`agent/messages.py` as the only shared vocabulary**: lets us swap any provider without touching the loop. New SDKs only need to translate to/from `Message` and `Event`.
- **A single OpenAI-compat provider for five vendors**: OpenAI, DeepSeek, Qwen, vLLM, and Ollama all expose the same `/v1/chat/completions` shape; a `base_url` switch is the entire adapter logic.
- **Skills tools are regular tools**: `load_skill` is just another `@tool`. The model decides when to call it. The Agent observes the call by name to emit audit events.
- **Process-global SkillRegistry via ContextVar**: the Agent binds the registry per run so the global `@tool` functions can read it without dependency injection plumbing through every tool signature.
- **Tool policy is shared**: filesystem, edit, and search tools resolve paths through one workspace-root policy; shell and HTTP fetch read explicit config switches before executing.
- **Scenario orchestrators own business scope**: public APIs do not accept memory scope from untrusted clients. Each scenario fixes tenant/app/namespace and session policy before calling `MemoryManager`.
- **LLM summarization is an outer adapter**: `memory/` owns only the provider-neutral `Summarizer` protocol and compaction policy. `mini_agent/summarizer.py` translates that protocol to agent `Message` and provider `Event` objects, and `state.py` composes them.
- **Company services are optional extensions**: non-generic services live under `services/` and are mounted by `SERVICE_MODULES`, so `mini_agent/main.py` and `mini_agent/state.py` do not import business-specific modules.

For specifics on each box see the topical docs in `.prompts/`.
