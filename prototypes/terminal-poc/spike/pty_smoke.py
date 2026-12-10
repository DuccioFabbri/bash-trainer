from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from typing import Any

import docker
from docker.errors import NotFound

LABEL_KEY = "bash-trainer.poc"
LABEL_VALUE = "true"


class AttachStream:
    def __init__(self, sock: Any) -> None:
        self.sock = sock
        self.data: queue.Queue[bytes | BaseException | None] = queue.Queue()
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._read_loop, daemon=True)
        self.thread.start()

    def _recv(self, size: int) -> bytes:
        if hasattr(self.sock, "recv"):
            return self.sock.recv(size)
        if hasattr(self.sock, "_sock") and hasattr(self.sock._sock, "recv"):
            return self.sock._sock.recv(size)
        return self.sock.read(size)

    def _read_loop(self) -> None:
        try:
            while not self.closed.is_set():
                chunk = self._recv(4096)
                if not chunk:
                    self.data.put(None)
                    return
                self.data.put(bytes(chunk))
        except BaseException as exc:
            if not self.closed.is_set():
                self.data.put(exc)

    def send(self, value: bytes) -> None:
        if hasattr(self.sock, "sendall"):
            self.sock.sendall(value)
        elif hasattr(self.sock, "_sock") and hasattr(self.sock._sock, "sendall"):
            self.sock._sock.sendall(value)
        elif hasattr(self.sock, "write"):
            self.sock.write(value)
            if hasattr(self.sock, "flush"):
                self.sock.flush()
        else:
            raise RuntimeError(f"Unsupported Docker attach socket type: {type(self.sock)!r}")

    def wait_for(self, marker: bytes, timeout: float = 6.0) -> bytes:
        deadline = time.monotonic() + timeout
        received = bytearray()
        while time.monotonic() < deadline:
            try:
                item = self.data.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                break
            if item is None:
                break
            if isinstance(item, BaseException):
                raise RuntimeError(f"Docker attach read failed: {item}") from item
            received.extend(item)
            if marker in received:
                return bytes(received)
        raise TimeoutError(f"Did not receive marker {marker!r}; received={bytes(received)!r}")

    def close(self) -> None:
        self.closed.set()
        try:
            self.sock.close()
        except Exception:
            pass
        self.thread.join(timeout=1.0)


def connect(container: Any) -> AttachStream:
    sock = container.attach_socket(
        params={"stdin": 1, "stdout": 1, "stderr": 1, "stream": 1, "logs": 0},
        ws=False,
    )
    return AttachStream(sock)


def main() -> int:
    results: dict[str, Any] = {
        "engine": None,
        "container_id": None,
        "tests": {},
        "cleanup": False,
    }
    client = docker.from_env()
    container = None
    stream = None
    try:
        client.ping()
        info = client.info()
        results["engine"] = {"version": client.version().get("Version"), "os": info.get("OperatingSystem"), "ostype": info.get("OSType")}
        client.images.get("ubuntu:24.04")
        session_id = str(uuid.uuid4())
        container = client.containers.create(
            image="ubuntu:24.04",
            command=["bash", "--noprofile", "--norc", "-i"],
            user="1000:1000",
            working_dir="/workspace",
            environment={
                "TERM": "xterm-256color",
                "HOME": "/tmp",
                "HISTFILE": "/tmp/.bash_history",
                "PS1": "PTY-SPIKE$ ",
            },
            stdin_open=True,
            tty=True,
            network_disabled=True,
            read_only=True,
            tmpfs={
                "/workspace": "rw,nosuid,nodev,size=32m,mode=1777",
                "/tmp": "rw,nosuid,nodev,size=16m,mode=1777",
            },
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            pids_limit=64,
            mem_limit="256m",
            nano_cpus=500_000_000,
            labels={LABEL_KEY: LABEL_VALUE, "bash-trainer.poc.kind": "pty-spike", "bash-trainer.poc.session": session_id},
            detach=True,
        )
        results["container_id"] = container.id
        container.start()
        stream = connect(container)
        stream.send(b"printf '__SPIKE_READY__\\n'\n")
        stream.wait_for(b"__SPIKE_READY__")
        results["tests"]["pty_input_output"] = True

        stream.send(b"export SPIKE_VAR=preserved; cd /workspace; printf '__STATE__%s:%s\\n' \"$SPIKE_VAR\" \"$PWD\"\n")
        state = stream.wait_for(b"__STATE__preserved:/workspace")
        results["tests"]["same_shell_state"] = b"__STATE__preserved:/workspace" in state

        stream.send(b"printf 'spike' > /workspace/spike.txt; test -f /workspace/spike.txt && echo __WORKSPACE_OK__\n")
        stream.wait_for(b"__WORKSPACE_OK__")
        results["tests"]["writable_workspace"] = True

        stream.send(b"printf '\\033[31m__ANSI_RED__\\033[0m\\n'\n")
        ansi = stream.wait_for(b"__ANSI_RED__")
        results["tests"]["ansi_bytes"] = b"\x1b[31m__ANSI_RED__\x1b[0m" in ansi

        stream.send(b"read -r -p 'READ_PROMPT:' REPLY; printf '__READ_VALUE__%s\\n' \"$REPLY\"\n")
        stream.wait_for(b"READ_PROMPT:")
        stream.send(b"input-through-pty\n")
        read_result = stream.wait_for(b"__READ_VALUE__input-through-pty")
        results["tests"]["interactive_read"] = b"__READ_VALUE__input-through-pty" in read_result

        stream.send(b"sleep 60\n")
        time.sleep(0.4)
        stream.send(b"\x03")
        time.sleep(0.4)
        stream.send(b"printf '__AFTER_CTRL_C__\\n'\n")
        ctrlc = stream.wait_for(b"__AFTER_CTRL_C__", timeout=6.0)
        results["tests"]["ctrl_c"] = b"__AFTER_CTRL_C__" in ctrlc

        stream.close()
        stream = None
        time.sleep(0.2)
        stream = connect(container)
        stream.send(b"printf '__REATTACHED__%s\\n' \"$SPIKE_VAR\"\n")
        reattached = stream.wait_for(b"__REATTACHED__preserved", timeout=8.0)
        results["tests"]["reattach_same_shell"] = b"__REATTACHED__preserved" in reattached

        if not all(results["tests"].values()):
            raise RuntimeError("One or more PTY checks returned false")
        print(json.dumps(results, indent=2))
        return 0
    except BaseException as exc:
        results["error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(results, indent=2))
        return 1
    finally:
        if stream is not None:
            stream.close()
        if container is not None:
            try:
                container.reload()
                if container.status == "running":
                    container.stop(timeout=2)
            except NotFound:
                pass
            finally:
                try:
                    container.remove(force=True)
                    results["cleanup"] = True
                except NotFound:
                    results["cleanup"] = True
                except Exception as exc:
                    results["cleanup_error"] = f"{type(exc).__name__}: {exc}"
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
