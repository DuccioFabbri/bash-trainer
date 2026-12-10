from __future__ import annotations

import secrets
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

import docker
from docker.errors import NotFound

POC_LABEL = "bash-trainer.poc.kind"
POC_LABEL_VALUE = "terminal"


@dataclass
class TerminalSession:
    session_id: str
    token: str
    container: Any
    attach_lock: threading.Lock = field(default_factory=threading.Lock)


class SessionManager:
    """Owns the single temporary Bash container and its bearer token."""

    def __init__(self) -> None:
        self.client = docker.from_env()
        self._active: TerminalSession | None = None
        self._lock = threading.RLock()

    def reconcile_stale(self) -> int:
        """Remove only containers explicitly labelled as this POC's sessions."""
        self.client.ping()
        stale = self.client.containers.list(
            all=True,
            filters={"label": f"{POC_LABEL}={POC_LABEL_VALUE}"},
        )
        removed = 0
        for container in stale:
            if container.labels.get(POC_LABEL) == POC_LABEL_VALUE:
                container.remove(force=True)
                removed += 1
        with self._lock:
            self._active = None
        return removed

    def start(self) -> TerminalSession:
        with self._lock:
            if self._active is not None:
                previous = self._active
                try:
                    previous.container.reload()
                except NotFound:
                    pass
                else:
                    if previous.container.status == "running":
                        raise RuntimeError("A terminal session is already active.")
                    previous.container.remove(force=True)
                self._active = None

            self.client.ping()
            self.client.images.get("ubuntu:24.04")
            session_id = uuid.uuid4().hex
            container = self.client.containers.create(
                image="ubuntu:24.04",
                command=["bash", "--noprofile", "--norc", "-i"],
                user="1000:1000",
                working_dir="/workspace",
                environment={
                    "TERM": "xterm-256color",
                    "HOME": "/tmp",
                    "HISTFILE": "/tmp/.bash_history",
                    "PS1": "trainer:\\w$ ",
                },
                stdin_open=True,
                tty=True,
                network_mode="none",
                read_only=True,
                tmpfs={
                    "/workspace": "rw,nosuid,nodev,size=64m,mode=1777",
                    "/tmp": "rw,nosuid,nodev,size=16m,mode=1777",
                },
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
                pids_limit=128,
                mem_limit="512m",
                nano_cpus=1_000_000_000,
                log_config=docker.types.LogConfig(type="none"),
                labels={
                    POC_LABEL: POC_LABEL_VALUE,
                    "bash-trainer.poc.session": session_id,
                },
            )
            try:
                container.start()
            except Exception:
                try:
                    container.remove(force=True)
                except Exception:
                    pass
                raise

            session = TerminalSession(
                session_id=session_id,
                token=secrets.token_urlsafe(32),
                container=container,
            )
            self._active = session
            return session

    def get(self, session_id: str) -> TerminalSession | None:
        with self._lock:
            if self._active is None or self._active.session_id != session_id:
                return None
            return self._active

    def status(self, session_id: str) -> dict[str, Any] | None:
        session = self.get(session_id)
        if session is None:
            return None
        try:
            session.container.reload()
            state = session.container.status
        except NotFound:
            state = "removed"
            with self._lock:
                if self._active is session:
                    self._active = None
        return {
            "session_id": session.session_id,
            "status": "active" if state == "running" else "terminated",
        }

    def stop(self, session_id: str) -> bool:
        with self._lock:
            session = self._active
            if session is None or session.session_id != session_id:
                return False
            try:
                session.container.reload()
                if session.container.status == "running":
                    session.container.stop(timeout=2)
            except NotFound:
                self._active = None
                return True
            session.container.remove(force=True)
            self._active = None
            return True

    def shutdown(self) -> None:
        with self._lock:
            session = self._active
        if session is not None:
            try:
                self.stop(session.session_id)
            except Exception:
                # The next startup reconciliation handles labelled leftovers.
                pass
        self.client.close()


manager = SessionManager()
