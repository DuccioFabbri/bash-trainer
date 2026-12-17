from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.presentation.streamlit.terminal import MAX_OUTPUT_CHARS, terminal_html


def test_terminal_document_bounds_retained_output() -> None:
    document = terminal_html("attempt-1", "token-1")

    assert f"const maxOutputChars={MAX_OUTPUT_CHARS};" in document
    assert "(out.textContent+text).slice(-maxOutputChars)" in document


def test_terminal_document_uses_provided_attempt_and_token() -> None:
    document = terminal_html("attempt-1", "token-1")

    assert '"attempt": "attempt-1"' in document
    assert '"token": "token-1"' in document


def test_streamlit_component_keeps_one_connection_for_same_attempt() -> None:
    component = Path(__file__).resolve().parents[2] / "src/bash_trainer/presentation/streamlit/terminal_component/index.html"
    document = component.read_text(encoding="utf-8")

    assert "connectedAttempt===args.attempt_id" in document
    assert "bash-trainer-token.'+args.token" in document
    assert "streamlit:render" in document


def test_streamlit_app_shows_result_after_success_and_clears_old_attempt_state() -> None:
    app = Path(__file__).resolve().parents[2] / "src/bash_trainer/presentation/streamlit/app.py"
    source = app.read_text(encoding="utf-8")

    catalog = source.index("if attempt is None:")
    assert source.index("previous = st.session_state.get(\"last_result\")", catalog) > catalog
    assert "st.success(previous[\"message\"])" in source
    assert "st.session_state.solution = None" in source
    assert "st.session_state.last_result = None" in source
