# Orchestration Layer

The orchestration layer sits between API entry points and the Agent kernel. It coordinates memory, context assembly, and agent execution.

## Design Principle: One Orchestrator Per Scenario

Instead of one "god" orchestrator with many parameters, each business scenario writes its own Orchestrator class that composes shared building blocks.

## Building Blocks

### AgentRunner (`app/runner.py`)

The minimal building block for creating and streaming an Agent. Stateless — does not handle sessions or memory.

```python
runner = AgentRunner(
    tool_registry=REGISTRY,
    skill_registry=skill_registry,
    default_provider="openai",
    default_model="gpt-4o-mini",
    max_steps=10,
)

async for event in runner.run(messages, system_prompt="...", provider_name="...", model="..."):
    ...
```

Features:
- Tool filtering via `tool_names` parameter
- Provider/model override per-call
- Separates last user message from history for `Agent.run(user_input)`
- Optional `on_new_messages` callback for per-run persistence. `last_new_messages` remains for compatibility but orchestrators should not use it for concurrent session saves.

### DefaultOrchestrator (`app/orchestrator.py`)

Built-in orchestrator for personal assistant and general multi-turn chat.

Pipeline:
1. Load session history (if `session_id` provided)
2. Retrieve relevant memories (if memory enabled)
3. Assemble system prompt + memory block
4. Call `AgentRunner.run()`
5. Save new messages, compress if needed

`DefaultOrchestrator` captures new messages in a local list for each async run, so concurrent sessions using the shared runner cannot overwrite each other's persisted turns.

```python
orch = DefaultOrchestrator(runner=runner, memory=memory_manager)

async for event in orch.run(
    messages=[Message("user", "Hello")],
    session_id="abc123",
    namespace="default",
    system_prompt="You are helpful.",
):
    ...
```

## Adding a New Scenario

1. Create a new Orchestrator class
2. Compose `AgentRunner` + `MemoryManager` + your business logic
3. Implement `run()` with your scenario's pipeline
4. Register an API endpoint that uses your orchestrator

Example:

```python
class MyOrchestrator:
    def __init__(self, runner: AgentRunner, memory: MemoryManager, my_api: MyAPI):
        self.runner = runner
        self.memory = memory
        self.my_api = my_api

    async def run(self, user_id: str, query: str) -> AsyncIterator[Event]:
        # 1. Fetch business data
        profile = await self.my_api.get_profile(user_id)

        # 2. Load session + memories
        session_id = f"my_{user_id}"
        history, memory_block = await self.memory.load_context(session_id, query)

        # 3. Build system prompt with business context
        sys_prompt = f"User profile: {profile}\n{memory_block}"

        # 4. Run agent
        msgs = [Message.from_dict(m) for m in history] + [Message("user", query)]
        async for ev in self.runner.run(msgs, system_prompt=sys_prompt):
            yield ev

        # 5. Save turn
        await self.memory.save_turn(session_id, [...])
```

## State Management (`app/state.py`)

Global singletons managed by `state.py`:
- `get_skill_registry()` — discovered skills
- `get_memory_manager()` — session + memory (None if disabled)
- `get_agent_runner()` — shared runner instance
- `get_default_orchestrator()` — DefaultOrchestrator instance

Initialization happens in `app/main.py` lifespan:
1. `init_skills()` — discover skills
2. `init_memory()` — create stores based on `MEMORY_BACKEND` config

## Why This Design

| Parameterized Orchestrator | Per-Scenario Orchestrator |
|---|---|
| `run(extra_context, tool_filter, ...)` param explosion | Each class has only what it needs |
| One class handles all scenario branches | Each class does one thing |
| New scenario = more params | New scenario = new class |
| Hard to test (param combinations) | Each orchestrator testable in isolation |
