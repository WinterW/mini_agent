from __future__ import annotations

from pathlib import Path


def test_skill_rendering_avoids_user_controlled_innerhtml():
    html = Path("web/index.html").read_text(encoding="utf-8")
    assert "wrap.innerHTML" not in html
    assert "item.innerHTML" not in html
    assert "textContent" in html


def test_drawer_scrolls_and_session_requests_do_not_replay_history():
    html = Path("web/index.html").read_text(encoding="utf-8")
    assert "#drawer {" in html
    assert "overflow-y: auto" in html
    assert "function messagesForCurrentTurn(text)" in html
    assert "return [{ role: 'user', content: text }];" in html
    assert "$newSession.disabled = true" in html
