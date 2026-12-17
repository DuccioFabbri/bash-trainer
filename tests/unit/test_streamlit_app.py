from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "src/bash_trainer/presentation/streamlit/app.py"


class Response:
    def __init__(self, value):
        self.value = value

    def raise_for_status(self):
        return None

    def json(self):
        return self.value


def test_streamlit_catalog_selection_and_start():
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/health"):
            return Response({"status": "ok"})
        if url.endswith("/api/exercises"):
            return Response({"exercises": [{
                "id": "BASH-0001", "title": "First", "description": "Instructions",
                "category": "basics", "duration": 60, "mode": "user_input", "input_label": "Answer",
            }, {
                "id": "BASH-0002", "title": "Second", "description": "More instructions",
                "category": "files", "duration": 90, "mode": "automatic", "input_label": None,
            }]})
        if url.endswith("/api/exercises/select"):
            return Response({"exercise_id": "BASH-0001"})
        if url.endswith("/api/attempts"):
            return Response({"attempt_id": "attempt-1", "abandonment_token": "secret", "status": "RUNNING"})
        if url.endswith("/api/terminal-token"):
            return Response({"token": "terminal-secret"})
        raise AssertionError(url)

    with patch("httpx.request", side_effect=request):
        app = AppTest.from_file(str(APP)).run()
        assert any("Scegli un esercizio" in item.value for item in app.subheader)
        assert any("BASH-0001" in item.value for item in app.markdown)
        assert any("BASH-0002" in item.value for item in app.markdown)
        app.radio[0].set_value("random").run()
        app.button[0].click().run()
        assert any("First" in item.value for item in app.markdown)
        assert calls[-1][2]["json"] == {"mode": "random"}
        app.button[1].click().run()
        assert any("Stato tentativo: RUNNING" in item.value for item in app.info)
        assert any(call[1].endswith("/api/attempts") for call in calls)


def test_streamlit_failed_retry_success_and_solution():
    calls = []
    attempt_counter = 0
    submissions = iter([
        {"outcome": "FAILED", "status": "RUNNING", "message": "Create the requested file."},
        {"outcome": "SUCCESS", "status": "COMPLETED", "message": "All checks passed."},
    ])

    def request(method, url, **kwargs):
        nonlocal attempt_counter
        calls.append((method, url, kwargs))
        if url.endswith("/health"):
            return Response({"status": "ok"})
        if url.endswith("/api/exercises"):
            return Response({"exercises": [{
                "id": "BASH-0001", "title": "First", "description": "Instructions",
                "category": "basics", "duration": 60, "mode": "user_input", "input_label": "Answer",
            }]})
        if url.endswith("/api/exercises/select"):
            return Response({"exercise_id": "BASH-0001"})
        if url.endswith("/api/attempts"):
            attempt_counter += 1
            return Response({"attempt_id": f"attempt-{attempt_counter}", "abandonment_token": "secret", "status": "RUNNING"})
        if url.endswith("/api/terminal-token"):
            return Response({"token": "terminal-secret"})
        if url.endswith("/solution"):
            return Response({"solution": "touch answer.txt"})
        if url.endswith("/submit"):
            return Response(next(submissions))
        raise AssertionError(url)

    with patch("httpx.request", side_effect=request):
        app = AppTest.from_file(str(APP)).run()
        app.radio[0].set_value("random").run()
        app.button[0].click().run()
        app.button[1].click().run()
        assert any("Stato tentativo: RUNNING" in item.value for item in app.info)
        assert any("Instructions" in str(item.value) for item in app.markdown)
        assert any("terminal-token" in call[1] for call in calls)

        app.text_input[0].set_value("wrong")
        app.button(key="submit_attempt").click().run()
        assert any("Create the requested file." in item.value for item in app.warning)
        assert app.session_state.attempt["attempt_id"] == "attempt-1"

        app.text_input[0].set_value("right")
        app.button(key="submit_attempt").click().run()
        assert app.session_state.attempt["state"] == "COMPLETED"
        assert any("Esercizio completato" in item.value for item in app.success)
        assert any("Stato tentativo: COMPLETED" in item.value for item in app.info)
        assert app.button(key="submit_attempt").disabled
        assert len([c for c in calls if c[1].endswith("/submit")]) == 2

        app.button(key="return_to_catalog").click().run()
        assert app.session_state.attempt is None
        assert any("Scegli un esercizio" in item.value for item in app.subheader)
        app.button[0].click().run()
        app.button(key="start_attempt").click().run()
        assert app.session_state.attempt["attempt_id"] == "attempt-2"
        assert app.session_state.attempt["state"] == "RUNNING"


def test_streamlit_solution_and_abandon_active_attempt():
    calls = []
    attempt_counter = 0

    def request(method, url, **kwargs):
        nonlocal attempt_counter
        calls.append((method, url, kwargs))
        if url.endswith("/health"):
            return Response({"status": "ok"})
        if url.endswith("/api/exercises"):
            return Response({"exercises": [{
                "id": "BASH-0001", "title": "First", "description": "Instructions",
                "category": "basics", "duration": 60, "mode": "self_assessment", "input_label": None,
            }]})
        if url.endswith("/api/exercises/select"):
            return Response({"exercise_id": "BASH-0001"})
        if url.endswith("/api/attempts"):
            attempt_counter += 1
            return Response({"attempt_id": f"attempt-{attempt_counter}", "abandonment_token": "secret", "status": "RUNNING"})
        if url.endswith("/api/terminal-token"):
            return Response({"token": "terminal-secret"})
        if url.endswith("/solution"):
            return Response({"solution": "echo done"})
        if url.endswith("/abandon"):
            return Response({"attempt_id": "attempt-1", "status": "ABANDONED"})
        raise AssertionError(url)

    with patch("httpx.request", side_effect=request):
        app = AppTest.from_file(str(APP)).run()
        app.button[0].click().run()
        app.button[1].click().run()
        app.button(key="show_solution").click().run()
        assert any("echo done" in item.value for item in app.code)
        assert app.session_state.attempt["attempt_id"] == "attempt-1"
        app.button(key="abandon_attempt").click().run()
        assert app.session_state.attempt["state"] == "ABANDONED"
        assert any("Tentativo abbandonato" in item.value for item in app.success)
        assert any("Stato tentativo: ABANDONED" in item.value for item in app.info)
        assert app.button(key="submit_attempt").disabled
        abandon = next(call for call in calls if call[1].endswith("/abandon"))
        assert abandon[2]["json"] == {"attempt_id": "attempt-1", "token": "secret"}

        app.button(key="return_to_catalog").click().run()
        assert app.session_state.attempt is None
        assert any("Scegli un esercizio" in item.value for item in app.subheader)
        app.button[0].click().run()
        app.button(key="start_attempt").click().run()
        assert app.session_state.attempt["attempt_id"] == "attempt-2"
        assert app.session_state.attempt["state"] == "RUNNING"


def test_streamlit_backend_unavailable_and_empty_catalog_messages():
    def unavailable(method, url, **kwargs):
        raise httpx.ConnectError("internal connection detail")

    with patch("httpx.request", side_effect=unavailable):
        app = AppTest.from_file(str(APP)).run()
        assert any("Backend non disponibile" in item.value for item in app.error)
        assert all("internal connection detail" not in item.value for item in app.error)

    def empty_catalog(method, url, **kwargs):
        return Response({"status": "ok"} if url.endswith("/health") else {"exercises": []})

    with patch("httpx.request", side_effect=empty_catalog):
        app = AppTest.from_file(str(APP)).run()
        assert any("Nessun esercizio abilitato" in item.value for item in app.info)
