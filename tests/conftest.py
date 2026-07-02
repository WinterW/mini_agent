from __future__ import annotations

import pytest

from mini_agent.config import get_settings


@pytest.fixture(autouse=True)
def _test_tool_roots(monkeypatch):
    monkeypatch.setenv("TOOL_WORKSPACE_ROOTS", ".:/private/tmp:/private/var/folders")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
