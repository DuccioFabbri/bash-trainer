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

    assert 'src="./terminal.js"' in document
    assert 'href="./terminal.css"' in document
    assert "streamlit:render" in document

    config = component.with_name("vite.config.js").read_text(encoding="utf-8")
    assert 'fileName: () => "terminal.js"' in config
    assert 'cssFileName: "terminal"' in config


def test_xterm_source_forwards_input_resize_and_ctrl_c_without_reconnect() -> None:
    source = Path(__file__).resolve().parents[2] / "src/bash_trainer/presentation/streamlit/terminal_component/src/terminal.js"
    document = source.read_text(encoding="utf-8")
    assert '@xterm/xterm' in document
    assert 'type: "input", data' in document
    assert 'type: "resize"' in document
    assert "bash-trainer-token." in document
    assert "retry" not in document.lower()


def test_streamlit_app_shows_result_after_success_and_clears_old_attempt_state() -> None:
    app = Path(__file__).resolve().parents[2] / "src/bash_trainer/presentation/streamlit/app.py"
    source = app.read_text(encoding="utf-8")

    assert 'st.session_state.last_result' in source
    assert 'st.success(f"Esercizio completato. {previous[\'message\']}")' in source
    assert "st.session_state.solution = None" in source
    assert "st.session_state.last_result = None" in source
