"""Thin HTTP and WebSocket adapter for the application attempt services."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from bash_trainer.application.services.attempts import AttemptService, AttemptServiceError
from bash_trainer.application.services.catalog import ExerciseCatalog
from bash_trainer.application.services.scheduler import ExerciseScheduler
from bash_trainer.config import Settings
from bash_trainer.domain.attempts import AttemptOutcome, AttemptStatus

logger = logging.getLogger(__name__)
TOKEN_TTL = timedelta(minutes=5)
MAX_INPUT_CHARS = 16_384
MAX_COLS = 400
MAX_ROWS = 200


@dataclass(frozen=True)
class _Token:
    value: str
    abandonment_token: str
    attempt_id: UUID
    expires_at: datetime


class StartRequest(BaseModel):
    exercise_id: str


class SelectRequest(BaseModel):
    mode: str


class TokenRequest(BaseModel):
    attempt_id: UUID
    abandonment_token: str


class AbandonRequest(BaseModel):
    attempt_id: UUID
    token: str


class SubmitRequest(BaseModel):
    attempt_id: UUID
    answer: object = None


def create_app(
    attempts: AttemptService,
    catalog: ExerciseCatalog,
    settings: Settings,
    *,
    attempt_repository=None,
) -> FastAPI:
    """Construct an API around already initialized application services."""
    app = FastAPI(title="Bash Trainer API", docs_url=None, redoc_url=None)
    app.state.attempts = attempts
    app.state.catalog = catalog
    app.state.scheduler = ExerciseScheduler(catalog)
    app.state.settings = settings
    app.state.attempt_repository = attempt_repository or attempts.repository
    app.state.active_attempt_id = None
    app.state.active_terminal = None
    app.state.tokens = {}
    app.state.used_socket_attempts = set()
    app.state.frontend_origin = f"http://{settings.streamlit_host}:{settings.streamlit_port}"
    # Streamlit's JSON POST is cross-origin; this narrowly scoped middleware
    # handles its browser preflight and exposes no other frontend origins.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[app.state.frontend_origin],
        allow_methods=["POST"],
        allow_headers=["content-type"],
    )

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/exercises")
    async def list_exercises():
        return {"exercises": [{
            "id": item.ref.exercise_id,
            "title": item.exercise.title,
            "description": item.exercise.description,
            "category": item.metadata.category,
            "duration": item.metadata.estimated_duration_seconds,
            "mode": item.evaluation.mode,
            "input_label": item.evaluation.user_input.label if item.evaluation.user_input else None,
        } for item in catalog.enabled_exercises()]}

    @app.post("/api/exercises/select")
    async def select_exercise(request: SelectRequest):
        try:
            item = app.state.scheduler.select(request.mode.upper())
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="No enabled exercises are available.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Choose sequential or random mode.") from exc
        return {"exercise_id": item.ref.exercise_id}

    @app.post("/api/attempts", status_code=201)
    async def start_attempt(request: StartRequest):
        if app.state.active_attempt_id is not None:
            record = app.state.attempt_repository.get(app.state.active_attempt_id)
            if record is not None and record.outcome is None:
                raise HTTPException(status_code=409, detail="An attempt is already active.")
            app.state.active_attempt_id = None
        exercise = next((item for item in catalog.enabled_exercises()
                         if item.ref.exercise_id == request.exercise_id), None)
        if exercise is None:
            raise HTTPException(status_code=404, detail="Enabled exercise not found.")
        try:
            started = await asyncio.to_thread(attempts.start, exercise)
        except AttemptServiceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Could not start attempt")
            raise HTTPException(status_code=503, detail="Could not start the exercise attempt.") from exc
        app.state.active_attempt_id = started.attempt_id
        app.state.active_terminal = started.terminal
        # This separate in-memory credential permits abandonment after the short
        # lived WebSocket token expires, without granting another socket attach.
        abandonment_token = secrets.token_urlsafe(32)
        app.state.tokens[started.attempt_id] = _Token("", abandonment_token, started.attempt_id,
                                                       datetime.min.replace(tzinfo=timezone.utc))
        return {"attempt_id": str(started.attempt_id), "status": AttemptStatus.RUNNING.value,
                "abandonment_token": abandonment_token}

    @app.post("/api/terminal-token")
    async def issue_token(request: TokenRequest):
        _require_active(app, request.attempt_id)
        if not _abandonment_token_valid(app, request.attempt_id, request.abandonment_token):
            raise HTTPException(status_code=403, detail="Invalid terminal credential.")
        if request.attempt_id in app.state.used_socket_attempts:
            raise HTTPException(status_code=409, detail="Terminal connection already used.")
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + TOKEN_TTL
        current = app.state.tokens[request.attempt_id]
        app.state.tokens[request.attempt_id] = _Token(token, current.abandonment_token,
                                                       request.attempt_id, expires)
        return {"token": token, "expires_at": expires.isoformat()}

    @app.post("/api/attempts/abandon")
    async def abandon(request: AbandonRequest):
        if not _abandonment_token_valid(app, request.attempt_id, request.token):
            raise HTTPException(status_code=403, detail="Invalid abandonment credential.")
        record = app.state.attempt_repository.get(request.attempt_id)
        if record is not None and record.outcome is AttemptOutcome.ABANDONED:
            return {"attempt_id": str(request.attempt_id), "status": record.status.value}
        _require_active(app, request.attempt_id)
        try:
            await asyncio.to_thread(attempts.abandon, request.attempt_id)
        except AttemptServiceError as exc:
            # A concurrent timeout/finish may have already abandoned it.
            record = app.state.attempt_repository.get(request.attempt_id)
            if record is None or record.outcome is not AttemptOutcome.ABANDONED:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        app.state.active_attempt_id = None
        app.state.active_terminal = None
        record = app.state.attempt_repository.get(request.attempt_id)
        return {"attempt_id": str(request.attempt_id), "status": record.status.value}

    @app.post("/api/attempts/submit")
    async def submit(request: SubmitRequest):
        _require_active(app, request.attempt_id)
        try:
            response = await asyncio.to_thread(attempts.submit, request.attempt_id, answer=request.answer)
        except AttemptServiceError as exc:
            record = app.state.attempt_repository.get(request.attempt_id)
            if record is None or record.outcome is not None:
                app.state.active_attempt_id = None
                app.state.active_terminal = None
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        record = app.state.attempt_repository.get(request.attempt_id)
        if record is None:
            raise HTTPException(status_code=500, detail="Could not read the attempt state.")
        if record.outcome is not None:
            app.state.active_attempt_id = None
            app.state.active_terminal = None
        return {"outcome": response.result.outcome.value,
                "status": record.status.value,
                "failed_checks": list(response.result.failed_check_ids),
                "message": response.feedback.message,
                "cleanup_error": response.cleanup_error}

    @app.get("/api/attempts/{attempt_id}/solution")
    async def solution(attempt_id: UUID):
        _require_active(app, attempt_id)
        try:
            return {"solution": await asyncio.to_thread(attempts.show_solution, attempt_id)}
        except AttemptServiceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.websocket("/ws/attempts/{attempt_id}")
    async def terminal_socket(websocket: WebSocket, attempt_id: UUID):
        if websocket.headers.get("origin") != app.state.frontend_origin:
            await websocket.close(code=1008)
            return
        token = _offered_token(websocket)
        binding = app.state.tokens.get(attempt_id)
        if (not token or not _token_valid(app, attempt_id, token) or not _is_active(app, attempt_id)
                or attempt_id in app.state.used_socket_attempts):
            await websocket.close(code=1008)
            return
        # A terminal handle is never reattached to a second page/connection.
        app.state.used_socket_attempts.add(attempt_id)
        if app.state.active_terminal is None:
            await websocket.close(code=1008)
            return
        terminal = app.state.active_terminal
        await websocket.accept(subprotocol="bash-trainer")
        await websocket.send_json({"type": "ready"})

        async def send_output():
            while _is_active(app, attempt_id):
                chunk = await asyncio.to_thread(terminal.read, 4096)
                if not chunk:
                    await websocket.send_json({"type": "exited"})
                    await websocket.close(code=1000)
                    return
                await websocket.send_bytes(chunk)

        async def receive_input():
            while _is_active(app, attempt_id):
                message = await websocket.receive_text()
                try:
                    event = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "input":
                    value = event.get("data")
                    if isinstance(value, str) and len(value) <= MAX_INPUT_CHARS:
                        await asyncio.to_thread(terminal.write, value.encode("utf-8"))
                elif event.get("type") == "resize":
                    cols, rows = event.get("cols"), event.get("rows")
                    if (type(cols) is int and type(rows) is int and 1 <= cols <= MAX_COLS
                            and 1 <= rows <= MAX_ROWS):
                        await asyncio.to_thread(terminal.resize, cols, rows)

        tasks = [asyncio.create_task(send_output()), asyncio.create_task(receive_input())]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                try:
                    task.result()
                except WebSocketDisconnect:
                    pass
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Terminal transport failed for attempt %s", attempt_id)
            try:
                await websocket.close(code=1011)
            except Exception:
                pass
        finally:
            # Treat any socket exit as a best-effort abandonment signal. Do
            # this before terminal cleanup, which can block while a PTY reader
            # unwinds after cancellation.
            if app.state.active_attempt_id == attempt_id:
                try:
                    await asyncio.to_thread(attempts.abandon, attempt_id)
                except AttemptServiceError:
                    pass
                except Exception:
                    logger.exception("Could not abandon disconnected attempt %s", attempt_id)
                finally:
                    if app.state.active_attempt_id == attempt_id:
                        app.state.active_attempt_id = None
                        app.state.active_terminal = None
            for task in tasks:
                if not task.done():
                    task.cancel()
            # Closing the PTY stops a blocked reader and prevents shell restoration.
            try:
                await asyncio.to_thread(terminal.close)
            except Exception:
                logger.exception("Could not close terminal transport for attempt %s", attempt_id)
            await asyncio.gather(*tasks, return_exceptions=True)

    return app


def _offered_token(websocket: WebSocket) -> str | None:
    # Browser WebSocket APIs cannot set arbitrary headers. A subprotocol carries
    # the credential without putting it in the URL (which servers may log).
    prefix = "bash-trainer-token."
    for protocol in websocket.scope.get("subprotocols", []):
        if protocol.startswith(prefix):
            return protocol[len(prefix):]
    return None


def _is_active(app: FastAPI, attempt_id: UUID) -> bool:
    if app.state.active_attempt_id != attempt_id:
        return False
    record = app.state.attempt_repository.get(attempt_id)
    return record is not None and record.outcome is None


def _require_active(app: FastAPI, attempt_id: UUID) -> None:
    if not _is_active(app, attempt_id):
        raise HTTPException(status_code=404, detail="Active attempt not found.")


def _token_valid(app: FastAPI, attempt_id: UUID, supplied: str) -> bool:
    token = app.state.tokens.get(attempt_id)
    return bool(token and token.expires_at > datetime.now(timezone.utc)
                and hmac.compare_digest(token.value, supplied))


def _abandonment_token_valid(app: FastAPI, attempt_id: UUID, supplied: str) -> bool:
    token = app.state.tokens.get(attempt_id)
    return bool(token and token.abandonment_token
                and hmac.compare_digest(token.abandonment_token, supplied))
