from __future__ import annotations

import asyncio
import hmac
import json
import threading
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect

from backend.session_manager import manager

STREAMLIT_ORIGIN = "http://127.0.0.1:8501"
MAX_INPUT_CHARS = 16_384
MAX_COLS = 400
MAX_ROWS = 200


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(manager.reconcile_stale)
    try:
        yield
    finally:
        await asyncio.to_thread(manager.shutdown)


app = FastAPI(
    title="Bash Trainer Terminal POC",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/sessions")
async def start_session() -> dict[str, str]:
    try:
        session = await asyncio.to_thread(manager.start)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Docker session could not be started.") from exc
    return {
        "session_id": session.session_id,
        "token": session.token,
        "status": "active",
    }


@app.get("/api/sessions/{session_id}")
async def session_status(session_id: str) -> dict[str, str]:
    status = await asyncio.to_thread(manager.status, session_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    return status


@app.delete("/api/sessions/{session_id}")
async def stop_session(session_id: str) -> dict[str, str]:
    stopped = await asyncio.to_thread(manager.stop, session_id)
    if not stopped:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"session_id": session_id, "status": "terminated"}


def _recv(sock: Any, size: int = 4096) -> bytes:
    if hasattr(sock, "recv"):
        return sock.recv(size)
    if hasattr(sock, "_sock") and hasattr(sock._sock, "recv"):
        return sock._sock.recv(size)
    return sock.read(size)


def _send(sock: Any, data: bytes) -> None:
    if hasattr(sock, "sendall"):
        sock.sendall(data)
    elif hasattr(sock, "_sock") and hasattr(sock._sock, "sendall"):
        sock._sock.sendall(data)
    elif hasattr(sock, "write"):
        sock.write(data)
        if hasattr(sock, "flush"):
            sock.flush()
    else:
        raise RuntimeError(f"Unsupported Docker attach socket: {type(sock)!r}")


@app.websocket("/ws/{session_id}")
async def terminal_socket(websocket: WebSocket, session_id: str) -> None:
    if websocket.headers.get("origin") != STREAMLIT_ORIGIN:
        await websocket.close(code=1008)
        return
    session = manager.get(session_id)
    if session is None:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    docker_socket: Any = None
    reader_stop = threading.Event()
    reader_thread: threading.Thread | None = None
    lock_acquired = False

    try:
        try:
            auth = await asyncio.wait_for(websocket.receive_json(), timeout=5.0)
        except (asyncio.TimeoutError, ValueError):
            await websocket.close(code=1008)
            return
        supplied_token = auth.get("token", "") if isinstance(auth, dict) else ""
        if (
            not isinstance(auth, dict)
            or auth.get("type") != "auth"
            or not hmac.compare_digest(str(supplied_token), session.token)
        ):
            await websocket.close(code=1008)
            return

        if not session.attach_lock.acquire(blocking=False):
            await websocket.close(code=1013, reason="A terminal connection is already active.")
            return
        lock_acquired = True

        await asyncio.to_thread(session.container.reload)
        if session.container.status != "running":
            await websocket.close(code=1011, reason="The shell has terminated.")
            return

        docker_socket = await asyncio.to_thread(
            session.container.attach_socket,
            params={"stdin": 1, "stdout": 1, "stderr": 1, "stream": 1, "logs": 0},
            ws=False,
        )
        output_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=256)
        loop = asyncio.get_running_loop()

        def enqueue(item: bytes | None) -> None:
            try:
                output_queue.put_nowait(item)
            except asyncio.QueueFull:
                reader_stop.set()
                asyncio.create_task(
                    websocket.close(code=1013, reason="Terminal output buffer is full.")
                )

        def read_container() -> None:
            try:
                while not reader_stop.is_set():
                    chunk = _recv(docker_socket)
                    if not chunk:
                        loop.call_soon_threadsafe(enqueue, None)
                        return
                    loop.call_soon_threadsafe(enqueue, bytes(chunk))
            except Exception:
                if not reader_stop.is_set():
                    loop.call_soon_threadsafe(enqueue, None)

        reader_thread = threading.Thread(target=read_container, daemon=True)
        reader_thread.start()
        await websocket.send_json({"type": "ready"})

        async def container_to_browser() -> None:
            while True:
                chunk = await output_queue.get()
                if chunk is None:
                    await websocket.send_json({"type": "exited"})
                    return
                await websocket.send_bytes(chunk)

        async def browser_to_container() -> None:
            while True:
                message = await websocket.receive_text()
                try:
                    event = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "input":
                    value = event.get("data", "")
                    if isinstance(value, str) and len(value) <= MAX_INPUT_CHARS:
                        await asyncio.to_thread(_send, docker_socket, value.encode("utf-8"))
                elif event.get("type") == "resize":
                    cols, rows = event.get("cols"), event.get("rows")
                    if (
                        isinstance(cols, int)
                        and isinstance(rows, int)
                        and 1 <= cols <= MAX_COLS
                        and 1 <= rows <= MAX_ROWS
                    ):
                        await asyncio.to_thread(
                            session.container.resize,
                            height=rows,
                            width=cols,
                        )

        tasks = {
            asyncio.create_task(container_to_browser()),
            asyncio.create_task(browser_to_container()),
        }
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
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        reader_stop.set()
        if docker_socket is not None:
            try:
                docker_socket.close()
            except Exception:
                pass
        if reader_thread is not None:
            reader_thread.join(timeout=1.0)
        if lock_acquired:
            session.attach_lock.release()
