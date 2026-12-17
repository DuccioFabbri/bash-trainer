from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.config import Settings
from bash_trainer.domain.attempts import AttemptOutcome, AttemptStatus
from bash_trainer.presentation.terminal_api.app import TOKEN_TTL, create_app


class Terminal:
    def __init__(self):
        self.writes = []
        self.resizes = []
        self.closed = False
        self.output = b"hello"

    def read(self, size=4096):
        value, self.output = self.output, b""
        if not value:
            import time
            time.sleep(0.05)
        return value

    def write(self, data):
        self.writes.append(data)

    def resize(self, cols, rows):
        self.resizes.append((cols, rows))

    def close(self):
        self.closed = True


class Repository:
    def __init__(self):
        self.records = {}

    def get(self, attempt_id):
        return self.records.get(attempt_id)


class Attempts:
    def __init__(self, repository):
        self.repository = repository
        self._active = {}
        self.abandon_calls = 0

    def start(self, exercise):
        attempt_id = uuid4()
        terminal = Terminal()
        self._active[attempt_id] = (None, exercise, None, terminal)
        self.repository.records[attempt_id] = SimpleNamespace(outcome=None, status=AttemptStatus.RUNNING)
        return SimpleNamespace(attempt_id=attempt_id, terminal=terminal)

    def abandon(self, attempt_id):
        self.abandon_calls += 1
        self.repository.records[attempt_id].outcome = AttemptOutcome.ABANDONED
        self.repository.records[attempt_id].status = AttemptStatus.ABANDONED
        self._active.pop(attempt_id, None)


class Catalog:
    def __init__(self):
        self.exercise = SimpleNamespace(ref=SimpleNamespace(exercise_id="BASH-0001"))

    def enabled_exercises(self):
        return (self.exercise,)


@pytest.fixture
def client():
    settings = Settings.for_project(Path.cwd())
    repository = Repository()
    attempts = Attempts(repository)
    app = create_app(attempts, Catalog(), settings, attempt_repository=repository)
    with TestClient(app) as test_client:
        yield test_client, attempts, repository


def begin(client):
    response = client.post("/api/attempts", json={"exercise_id": "BASH-0001"})
    assert response.status_code == 201
    attempt_id = response.json()["attempt_id"]
    abandonment_token = response.json()["abandonment_token"]
    token_response = client.post("/api/terminal-token", json={"attempt_id": attempt_id,
                                                               "abandonment_token": abandonment_token})
    assert token_response.status_code == 200
    return attempt_id, token_response.json()["token"], abandonment_token


def ws_connect(api, attempt_id, token, *, origin="http://127.0.0.1:8501"):
    # Browser-compatible credential transport that keeps secrets out of logged URLs.
    return api.websocket_connect(
        f"/ws/attempts/{attempt_id}",
        subprotocols=[f"bash-trainer-token.{token}", "bash-trainer"],
        headers={"origin": origin},
    )


def test_health_and_start_validation(client):
    api, _, _ = client
    assert api.get("/health").json() == {"status": "ok"}
    assert api.post("/api/attempts", json={"exercise_id": "missing"}).status_code == 404
    assert api.post("/api/attempts", json={"exercise_id": "BASH-0001"}).status_code == 201
    assert api.post("/api/attempts", json={"exercise_id": "BASH-0001"}).status_code == 409


def test_scheduler_selection_accepts_both_modes_and_rejects_invalid_mode(client):
    api, _, _ = client
    assert api.post("/api/exercises/select", json={"mode": "sequential"}).json() == {"exercise_id": "BASH-0001"}
    assert api.post("/api/exercises/select", json={"mode": "random"}).json() == {"exercise_id": "BASH-0001"}
    assert api.post("/api/exercises/select", json={"mode": "bad"}).status_code == 422


def test_abandonment_browser_preflight_allows_only_configured_frontend(client):
    api, _, _ = client
    allowed = api.options(
        "/api/attempts/abandon",
        headers={
            "Origin": "http://127.0.0.1:8501",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:8501"
    denied = api.options(
        "/api/attempts/abandon",
        headers={
            "Origin": "http://evil.local",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert "access-control-allow-origin" not in denied.headers


def test_token_expiration_wrong_attempt_and_websocket_origin(client):
    api, _, _ = client
    attempt_id, token, _ = begin(api)
    with pytest.raises(WebSocketDisconnect):
        with ws_connect(api, str(uuid4()), token) as ws:
            ws.receive_json()
    record = api.app.state.tokens[__import__("uuid").UUID(attempt_id)]
    api.app.state.tokens[__import__("uuid").UUID(attempt_id)] = record.__class__(
        record.value, record.abandonment_token, record.attempt_id,
        datetime.now(timezone.utc) - TOKEN_TTL
    )
    with pytest.raises(WebSocketDisconnect):
        with ws_connect(api, attempt_id, token):
            pass
    # Restore a valid, unexpired token so this assertion exercises Origin alone.
    api.app.state.tokens[__import__("uuid").UUID(attempt_id)] = record.__class__(
        record.value, record.abandonment_token, record.attempt_id,
        datetime.now(timezone.utc) + TOKEN_TTL
    )
    with pytest.raises(WebSocketDisconnect):
        with ws_connect(api, attempt_id, record.value, origin="http://evil.local"):
            pass


def test_pty_normal_exit_closes_websocket(client):
    api, attempts, _ = client
    attempt_id, token, _ = begin(api)
    terminal = attempts._active[__import__("uuid").UUID(attempt_id)][3]
    terminal.output = b""
    with ws_connect(api, attempt_id, token) as ws:
        assert ws.accepted_subprotocol == "bash-trainer"
        assert ws.receive_json() == {"type": "ready"}
        assert ws.receive_json() == {"type": "exited"}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert terminal.closed


def test_terminal_forwards_input_resize_ctrl_c_and_consumes_token(client):
    api, attempts, _ = client
    attempt_id, token, _ = begin(api)
    terminal = attempts._active[__import__("uuid").UUID(attempt_id)][3]
    with ws_connect(api, attempt_id, token) as ws:
        assert ws.receive_json() == {"type": "ready"}
        assert ws.receive_bytes() == b"hello"
        ws.send_json({"type": "input", "data": "\x03"})
        ws.send_json({"type": "resize", "cols": 100, "rows": 30})
        ws.send_text("x")
        ws.close()
    assert terminal.writes == [b"\x03"]
    assert terminal.resizes == [(100, 30)]

    stored = api.app.state.tokens[__import__("uuid").UUID(attempt_id)]
    assert api.post("/api/terminal-token", json={"attempt_id": attempt_id,
                                                  "abandonment_token": stored.abandonment_token}).status_code == 404
    with pytest.raises(Exception):
        with ws_connect(api, attempt_id, token):
            pass


def test_abandonment_requires_token_and_is_idempotent(client):
    api, attempts, _ = client
    attempt_id, token, abandonment_token = begin(api)
    assert api.post("/api/attempts/abandon", json={"attempt_id": attempt_id, "token": "bad"}).status_code == 403
    request = {"attempt_id": attempt_id, "token": abandonment_token}
    assert api.post("/api/attempts/abandon", json=request).status_code == 200
    assert api.post("/api/attempts/abandon", json=request).status_code == 200
    assert attempts.abandon_calls == 1


def test_abandonment_remains_available_after_terminal_token_expiry(client):
    api, attempts, _ = client
    attempt_id, token, abandonment_token = begin(api)
    attempt_uuid = __import__("uuid").UUID(attempt_id)
    stored = api.app.state.tokens[attempt_uuid]
    api.app.state.tokens[attempt_uuid] = stored.__class__(
        token, abandonment_token, attempt_uuid, datetime.now(timezone.utc) - TOKEN_TTL
    )
    request = {"attempt_id": attempt_id, "token": abandonment_token}
    assert api.post("/api/attempts/abandon", json=request).status_code == 200
    assert api.post("/api/attempts/abandon", json=request).status_code == 200
    assert attempts.abandon_calls == 1


def test_attempt_id_alone_cannot_issue_terminal_token(client):
    api, _, _ = client
    attempt = api.post("/api/attempts", json={"exercise_id": "BASH-0001"}).json()
    assert api.post("/api/terminal-token", json={"attempt_id": attempt["attempt_id"]}).status_code == 422


def test_terminal_content_is_not_persisted(client):
    api, attempts, repository = client
    attempt_id, token, _ = begin(api)
    with ws_connect(api, attempt_id, token) as ws:
        ws.receive_json()
        ws.receive_bytes()
        ws.send_json({"type": "input", "data": "secret command"})
    record = repository.get(__import__("uuid").UUID(attempt_id))
    assert set(vars(record)) == {"outcome", "status"}
    assert "secret command" not in repr(record)
    assert "hello" not in repr(record)


def test_websocket_disconnect_abandons_active_attempt(client):
    api, attempts, repository = client
    attempt_id, token, _ = begin(api)
    terminal = attempts._active[__import__("uuid").UUID(attempt_id)][3]
    def keep_open(size=4096):
        import time
        time.sleep(0.01)
        return b"still connected"
    terminal.read = keep_open
    with ws_connect(api, attempt_id, token) as ws:
        assert ws.receive_json() == {"type": "ready"}
        ws.send_text("close")
        ws.close()
    import time
    for _ in range(50):
        if attempts.abandon_calls:
            break
        time.sleep(0.02)
    assert attempts.abandon_calls == 1
    assert repository.get(__import__("uuid").UUID(attempt_id)).outcome is AttemptOutcome.ABANDONED
