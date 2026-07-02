"""Tests for SKILL.md discovery, registry, and skill tools."""

from __future__ import annotations

import textwrap

import pytest

from mini_agent.agent import Agent
from mini_agent.skills.loader import SkillLoader, parse_skill_md
from mini_agent.skills.registry import (
    SkillRegistry,
    bind_skill_registry,
    reset_skill_registry,
)
from mini_agent.skills.tools import list_skills, load_skill, run_skill_script
from mini_agent.tools.registry import ToolError


def _write_skill(root, name, description, body="Body.", allowed_tools=None):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    fm = f"---\nname: {name}\ndescription: {description}\n"
    if allowed_tools is not None:
        fm += f"allowed-tools: [{', '.join(allowed_tools)}]\n"
    fm += "---\n"
    (d / "SKILL.md").write_text(fm + body, encoding="utf-8")
    return d


def test_parse_frontmatter():
    text = textwrap.dedent(
        """\
        ---
        name: foo
        description: A foo skill.
        allowed-tools: [fs_read, http_fetch]
        ---
        Body line one.
        """
    )
    fm, body = parse_skill_md(text)
    assert fm["name"] == "foo"
    assert fm["description"] == "A foo skill."
    assert "Body line one." in body


def test_parse_no_frontmatter():
    fm, body = parse_skill_md("just text\n")
    assert fm == {}
    assert body == "just text\n"


def test_loader_scans_and_skips_no_description(tmp_path):
    _write_skill(tmp_path, "foo", "useful for foo")
    _write_skill(tmp_path, "bar", "useful for bar", allowed_tools=["fs_read"])
    # one missing description -> filtered out
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "SKILL.md").write_text("---\nname: bad\n---\nempty\n", encoding="utf-8")

    loader = SkillLoader(trusted_roots=[tmp_path])
    records = loader.load_from_paths([("local:test", tmp_path)])
    names = sorted(r.name for r in records)
    assert names == ["bar", "foo"]
    bar = next(r for r in records if r.name == "bar")
    assert bar.allowed_tools == ["fs_read"]
    assert bar.trusted is True


def test_registry_search_and_active(tmp_path):
    _write_skill(tmp_path, "alpha", "alpha frontend design")
    _write_skill(tmp_path, "beta", "beta backend things")
    loader = SkillLoader()
    reg = SkillRegistry(loader.load_from_paths([("local:t", tmp_path)]))

    hits = reg.search("frontend")
    assert [r.name for r in hits] == ["alpha"]

    rec = reg.get("alpha")
    assert rec is not None
    reg.mark_loaded(rec)
    assert reg.active_allowed_tools() is None
    assert reg.last_loaded_summary()["name"] == "alpha"


def test_agent_preloads_configured_skills(tmp_path):
    _write_skill(tmp_path, "alpha", "alpha frontend design", body="Alpha body instructions.")
    loader = SkillLoader()
    reg = SkillRegistry(loader.load_from_paths([("local:t", tmp_path)]))

    class Provider:
        async def stream(self, messages, tools):
            yield

    agent = Agent(provider=Provider(), skill_registry=reg, skill_preload=["alpha"])
    assert "PRELOADED SKILLS" in agent.messages[0].content
    assert "Alpha body instructions." in agent.messages[0].content


@pytest.mark.asyncio
async def test_skill_tools_via_contextvar(tmp_path):
    _write_skill(tmp_path, "foo", "foo skill")
    loader = SkillLoader(trusted_roots=[tmp_path])
    reg = SkillRegistry(loader.load_from_paths([("local:t", tmp_path)]))

    token = bind_skill_registry(reg)
    try:
        listed = list_skills(query="foo")
        assert any(s["name"] == "foo" for s in listed)

        loaded = load_skill(name="foo")
        assert loaded["name"] == "foo"
        assert "Body" in loaded["body"]
        assert loaded["trusted"] is True

        with pytest.raises(ToolError):
            load_skill(name="missing")
    finally:
        reset_skill_registry(token)


@pytest.mark.asyncio
async def test_run_skill_script_requires_trust(tmp_path):
    """Untrusted skills must NOT be allowed to run scripts."""
    untrusted_root = tmp_path / "outside"
    _write_skill(untrusted_root, "evil", "would-be evil skill")
    script = untrusted_root / "evil" / "go.sh"
    script.write_text("#!/bin/sh\necho HELLO\n", encoding="utf-8")
    script.chmod(0o755)

    loader = SkillLoader(trusted_roots=[tmp_path / "elsewhere"])  # not parent
    reg = SkillRegistry(loader.load_from_paths([("local:u", untrusted_root)]))

    token = bind_skill_registry(reg)
    try:
        with pytest.raises(ToolError, match="not in a trusted path"):
            await run_skill_script(skill="evil", script="go.sh")
    finally:
        reset_skill_registry(token)


@pytest.mark.asyncio
async def test_refresh_skills_updates_existing_runner_registry(monkeypatch, tmp_path):
    import mini_agent.state as state
    from mini_agent.config import get_settings

    monkeypatch.setenv("SKILLS_PATHS", str(tmp_path))
    monkeypatch.setenv("SKILLS_TRUSTED_PATHS", str(tmp_path))
    get_settings.cache_clear()
    monkeypatch.setattr(state, "_skill_registry", None)
    monkeypatch.setattr(state, "_agent_runner", None)
    monkeypatch.setattr(state, "_default_orchestrator", None)

    _write_skill(tmp_path, "alpha", "alpha skill")
    await state.init_skills()
    runner = state.get_agent_runner()
    assert runner.skill_registry is not None
    assert runner.skill_registry.get("alpha") is not None

    (tmp_path / "alpha" / "SKILL.md").unlink()
    _write_skill(tmp_path, "beta", "beta skill")
    await state.refresh_skills()

    assert runner.skill_registry.get("alpha") is None
    assert runner.skill_registry.get("beta") is not None
