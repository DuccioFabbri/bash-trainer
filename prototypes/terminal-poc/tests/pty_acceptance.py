from __future__ import annotations

import asyncio
import json
from typing import Any

import docker
import httpx
import websockets
from websockets.exceptions import ConnectionClosed

API = "http://127.0.0.1:8765"
WS_ORIGIN = "http://127.0.0.1:8501"
LABEL_FILTER = "bash-trainer.poc.kind=terminal"


async def receive_until(socket: Any, marker: bytes, timeout: float = 8.0) -> bytes:
    deadline = asyncio.get_running_loop().time() + timeout
    output = bytearray()
    while marker not in output:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError(f"Marker {marker!r} not received; bytes={bytes(output)!r}")
        frame = await asyncio.wait_for(socket.recv(), timeout=remaining)
        if isinstance(frame, str):
            try:
                event = json.loads(frame)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "exited":
                raise RuntimeError("The Bash process exited unexpectedly.")
            continue
        output.extend(frame)
    return bytes(output)


async def authenticate(socket: Any, token: str) -> None:
    await socket.send(json.dumps({"type": "auth", "token": token}))
    event = json.loads(await asyncio.wait_for(socket.recv(), timeout=5.0))
    assert event == {"type": "ready"}, event


async def send_input(socket: Any, value: str) -> None:
    await socket.send(json.dumps({"type": "input", "data": value}))


async def main() -> None:
    results: dict[str, Any] = {}
    session_id: str | None = None
    token: str | None = None
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            health = await client.get(API + "/health")
            assert health.status_code == 200 and health.json()["status"] == "ok"
            results["backend_health"] = True

            response = await client.post(API + "/api/sessions")
            assert response.status_code == 200, response.text
            created = response.json()
            session_id = created["session_id"]
            token = created["token"]
            assert created["status"] == "active"
            results["session_created"] = True

            docker_client = docker.from_env()
            containers = docker_client.containers.list(
                all=True,
                filters={"label": f"bash-trainer.poc.session={session_id}"},
            )
            assert len(containers) == 1
            config = containers[0].attrs["Config"]
            host = containers[0].attrs["HostConfig"]
            assert config["Tty"] is True
            assert config["User"] == "1000:1000"
            assert host["NetworkMode"] == "none"
            assert host["ReadonlyRootfs"] is True
            assert "ALL" in (host.get("CapDrop") or [])
            assert "no-new-privileges:true" in (host.get("SecurityOpt") or [])
            assert not host.get("Binds")
            assert host.get("LogConfig", {}).get("Type") == "none"
            results["container_isolation"] = True

            url = f"ws://127.0.0.1:8765/ws/{session_id}"
            async with websockets.connect(url, origin=WS_ORIGIN, close_timeout=2) as socket:
                await authenticate(socket, token)

                await send_input(socket, "printf '__BIDIRECTIONAL__\\n'\n")
                await receive_until(socket, b"__BIDIRECTIONAL__")
                results["pty_input_output"] = True

                await send_input(socket, "export POC_STATE=retained; cd /workspace; printf '__STATE__%s:%s\\n' \"$POC_STATE\" \"$PWD\"\n")
                await receive_until(socket, b"__STATE__retained:/workspace")
                results["same_shell_state"] = True

                await send_input(socket, "printf 'poc' > /workspace/proof.txt; test -f /workspace/proof.txt && echo __WORKSPACE__\n")
                await receive_until(socket, b"__WORKSPACE__")
                results["writable_workspace"] = True

                await send_input(socket, "printf '\\033[31m__ANSI__\\033[0m\\n'\n")
                ansi = await receive_until(socket, b"__ANSI__")
                assert b"\x1b[31m__ANSI__\x1b[0m" in ansi
                results["ansi"] = True

                await send_input(socket, "read -r -p 'READ_PROMPT:' ANSWER; printf '__READ__%s\\n' \"$ANSWER\"\n")
                await receive_until(socket, b"READ_PROMPT:")
                await send_input(socket, "interactive-value\n")
                await receive_until(socket, b"__READ__interactive-value")
                results["interactive_read"] = True

                await send_input(socket, "printf '__HISTORY__\\n'\n")
                await receive_until(socket, b"__HISTORY__")
                await send_input(socket, "\x1b[A\n")
                await receive_until(socket, b"__HISTORY__")
                results["readline_history_arrow_up"] = True

                await send_input(socket, "echo BACKSPAXX")
                await send_input(socket, "\x7f\x7fCE_OK\n")
                backspace = await receive_until(socket, b"BACKSPACE_OK")
                assert b"BACKSPACE_OK" in backspace
                results["readline_backspace"] = True

                await send_input(socket, "sleep 30\n")
                await asyncio.sleep(0.35)
                await send_input(socket, "\x03")
                await asyncio.sleep(0.35)
                await send_input(socket, "printf '__AFTER_CTRL_C__\\n'\n")
                await receive_until(socket, b"__AFTER_CTRL_C__")
                results["ctrl_c"] = True

                await send_input(socket, "printf '__RECONNECT_VALUE__%s\\n' \"$POC_STATE\"\n")
                await receive_until(socket, b"__RECONNECT_VALUE__retained")
                results["pre_disconnect_shell_state"] = True

            async with websockets.connect(url, origin=WS_ORIGIN, close_timeout=2) as socket:
                await authenticate(socket, token)
                await send_input(socket, "printf '__REATTACHED__%s\\n' \"$POC_STATE\"\n")
                await receive_until(socket, b"__REATTACHED__retained")
                results["reattach_same_shell"] = True

            async with websockets.connect(url, origin=WS_ORIGIN, close_timeout=2) as bad_socket:
                await bad_socket.send(json.dumps({"type": "auth", "token": "invalid"}))
                try:
                    await asyncio.wait_for(bad_socket.recv(), timeout=3.0)
                    raise AssertionError("Invalid token was accepted.")
                except ConnectionClosed as exc:
                    assert exc.code == 1008, exc.code
            results["unauthorized_websocket_rejected"] = True

            status = await client.get(f"{API}/api/sessions/{session_id}")
            assert status.status_code == 200 and status.json()["status"] == "active"
            stop = await client.delete(f"{API}/api/sessions/{session_id}")
            assert stop.status_code == 200, stop.text
            session_id = None
            results["session_stop_api"] = True

            leftovers = docker_client.containers.list(
                all=True,
                filters={"label": LABEL_FILTER},
            )
            assert not leftovers, [container.id for container in leftovers]
            results["container_removed"] = True
            docker_client.close()
        finally:
            if session_id is not None:
                await client.delete(f"{API}/api/sessions/{session_id}")

    print(json.dumps(results, indent=2))
    assert all(results.values()), results


if __name__ == "__main__":
    asyncio.run(main())
