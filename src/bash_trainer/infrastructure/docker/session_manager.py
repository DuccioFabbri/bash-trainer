"""Docker Engine adapter for isolated Bash Trainer attempt containers."""

from __future__ import annotations

import logging
import socket
import threading
import time
from typing import Any
from uuid import UUID

import docker
from docker.errors import DockerException, ImageNotFound, NotFound

from bash_trainer.application.ports import (
    CleanupResult,
    ContainerRef,
    TerminalSession as TerminalSessionPort,
    WorkspaceObservation,
)
from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.exercises import SetupItem
from bash_trainer.infrastructure.docker.workspace import (
    WorkspaceError,
    build_setup_archive,
    inspect_workspace_archive,
)

APP_LABEL = "bash-trainer.managed"
APP_LABEL_VALUE = "true"
ATTEMPT_LABEL = "bash-trainer.attempt-id"


class DockerSessionError(RuntimeError):
    """A Docker operation could not safely complete."""


class DockerImageUnavailable(DockerSessionError):
    """The configured image is not cached locally; implicit pulls are forbidden."""


class ContainerOwnershipError(DockerSessionError):
    """The referenced container is not owned by the requested attempt."""


class _DockerTerminalSession(TerminalSessionPort):
    def __init__(self, client: Any, exec_id: str, socket: Any) -> None:
        self._client = client
        self.exec_id = exec_id
        self._socket = socket
        self._closed = False
        self._lock = threading.Lock()

    def read(self, size: int = 4096) -> bytes:
        if size <= 0:
            raise ValueError("size must be positive.")
        with self._lock:
            if self._closed:
                return b""
        return self._socket.recv(size)

    def write(self, data: bytes) -> None:
        if not isinstance(data, bytes):
            raise TypeError("terminal input must be bytes.")
        with self._lock:
            if self._closed:
                raise DockerSessionError("The terminal session is closed.")
        self._socket.sendall(data)

    def resize(self, columns: int, rows: int) -> None:
        if columns < 1 or rows < 1:
            raise ValueError("Terminal dimensions must be positive.")
        try:
            self._client.api.exec_resize(self.exec_id, height=rows, width=columns)
        except DockerException as exc:
            raise DockerSessionError(f"Could not resize the Bash PTY: {exc}") from exc

    def is_running(self) -> bool:
        if self._closed:
            return False
        try:
            return bool(self._client.api.exec_inspect(self.exec_id).get("Running"))
        except NotFound:
            return False
        except DockerException as exc:
            raise DockerSessionError(f"Could not inspect the Bash process: {exc}") from exc

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._socket.close()


class DockerSessionManager:
    """Owns labelled containers; the fixed PID 1 is independent of Bash exec."""

    def __init__(self, client: Any | None = None) -> None:
        try:
            self.client = client if client is not None else docker.from_env()
        except DockerException as exc:
            raise DockerSessionError(f"Could not connect to Docker Engine: {exc}") from exc
        self._policies: dict[str, ContainerPolicy] = {}
        self._setup_completed: set[str] = set()
        self._sessions: dict[str, list[_DockerTerminalSession]] = {}
        self._lock = threading.RLock()

    def create(self, attempt_id: UUID, policy: ContainerPolicy) -> ContainerRef:
        try:
            self.client.ping()
            self.client.images.get(policy.image)
        except ImageNotFound as exc:
            raise DockerImageUnavailable(
                f"Docker image {policy.image!r} is not available locally; no pull was attempted."
            ) from exc
        except DockerException as exc:
            raise DockerSessionError(f"Could not verify Docker Engine or image: {exc}") from exc

        attempt_value = str(attempt_id)
        try:
            container = self.client.containers.create(
                image=policy.image,
                command=["sleep", "infinity"],
                user=policy.user,
                working_dir="/workspace",
                environment={"TERM": "xterm-256color", "HOME": "/tmp"},
                init=True,
                network_mode="none",
                read_only=True,
                tmpfs={
                    "/workspace": f"rw,nosuid,nodev,size={policy.workspace_tmpfs_bytes},mode=1777",
                    "/tmp": f"rw,nosuid,nodev,size={policy.temp_tmpfs_bytes},mode=1777",
                },
                cap_drop=list(policy.cap_drop),
                security_opt=["no-new-privileges:true"],
                pids_limit=policy.pids_limit,
                mem_limit=policy.memory_bytes,
                nano_cpus=policy.nano_cpus,
                log_config=docker.types.LogConfig(type="none"),
                labels={APP_LABEL: APP_LABEL_VALUE, ATTEMPT_LABEL: attempt_value},
                stdin_open=False,
                tty=False,
            )
            container.start()
        except DockerException as exc:
            cleanup_error = None
            if "container" in locals():
                try:
                    container.remove(force=True)
                except DockerException as cleanup_exc:
                    cleanup_error = cleanup_exc
            if cleanup_error is not None:
                raise DockerSessionError(
                    f"Could not create or start attempt container ({exc}); partial-container cleanup failed ({cleanup_error})."
                ) from exc
            raise DockerSessionError(f"Could not create or start attempt container: {exc}") from exc

        ref = ContainerRef(attempt_id, container.id)
        with self._lock:
            self._policies[container.id] = policy
            self._sessions[container.id] = []
        return ref

    def apply_setup(self, ref: ContainerRef, setup: tuple[SetupItem, ...]) -> None:
        container = self._get_owned_container(ref)
        if container is None:
            raise DockerSessionError("Attempt container no longer exists.")
        with self._lock:
            policy = self._policies.get(ref.container_id)
            if ref.container_id in self._setup_completed:
                raise DockerSessionError("Workspace setup has already been applied.")
        if policy is None:
            raise DockerSessionError("Container policy is unavailable for this manager instance.")

        try:
            archive = build_setup_archive(setup, policy)
            if archive:
                helper = self.client.api.exec_create(
                    container.id,
                    ["tar", "--extract", "--file=-", "--directory=/workspace", "--no-same-owner", "--no-same-permissions"],
                    stdin=True,
                    stdout=True,
                    stderr=True,
                    tty=False,
                    privileged=False,
                    user=policy.user,
                    workdir="/workspace",
                )
                stream = self.client.api.exec_start(helper["Id"], tty=False, socket=True)
                try:
                    stream.sendall(archive)
                    shutdown = getattr(stream, "shutdown", None)
                    if shutdown is not None:
                        try:
                            shutdown(socket.SHUT_WR)
                        except (OSError, AttributeError):
                            stream.close()
                    else:
                        stream.close()
                    deadline = time.monotonic() + 10
                    result = self.client.api.exec_inspect(helper["Id"])
                    while result.get("Running") and time.monotonic() < deadline:
                        time.sleep(0.02)
                        result = self.client.api.exec_inspect(helper["Id"])
                    if result.get("Running"):
                        raise DockerSessionError("Workspace setup helper did not finish in time.")
                    if result.get("ExitCode") != 0:
                        raise DockerSessionError("Docker rejected the validated workspace setup archive.")
                finally:
                    stream.close()
            with self._lock:
                self._setup_completed.add(ref.container_id)
        except Exception as exc:
            try:
                self.close_and_remove(ref)
            except Exception as cleanup_exc:
                raise DockerSessionError(
                    f"Workspace setup failed ({exc}); container cleanup also failed ({cleanup_exc})."
                ) from exc
            if isinstance(exc, DockerSessionError):
                raise
            raise DockerSessionError(f"Workspace setup failed; the container was removed: {exc}") from exc

    def open_shell(self, ref: ContainerRef) -> TerminalSessionPort:
        container = self._get_owned_container(ref)
        if container is None:
            raise DockerSessionError("Attempt container no longer exists.")
        try:
            container.reload()
            if container.status != "running":
                raise DockerSessionError("Attempt container is not running.")
            with self._lock:
                policy = self._policies.get(ref.container_id)
                setup_completed = ref.container_id in self._setup_completed
            if policy is None:
                raise DockerSessionError("Container policy is unavailable for this manager instance.")
            if not setup_completed:
                raise DockerSessionError("Workspace setup must finish before Bash is opened.")
            # Bash keeps no in-memory history (HISTSIZE=0); any history write is discarded to /dev/null.
            exec_info = self.client.api.exec_create(
                container.id,
                ["bash", "--noprofile", "--norc", "-i"],
                stdin=True,
                stdout=True,
                stderr=True,
                tty=True,
                privileged=False,
                user=policy.user,
                environment={
                    "TERM": "xterm-256color",
                    "HOME": "/tmp",
                    "HISTFILE": "/dev/null",
                    "HISTSIZE": "0",
                    "HISTFILESIZE": "0",
                },
                workdir="/workspace",
            )
            socket = self.client.api.exec_start(exec_info["Id"], tty=True, socket=True)
        except DockerSessionError:
            raise
        except DockerException as exc:
            raise DockerSessionError(f"Could not open Bash PTY: {exc}") from exc

        session = _DockerTerminalSession(self.client, exec_info["Id"], socket)
        with self._lock:
            self._sessions.setdefault(ref.container_id, []).append(session)
        return session

    def inspect_workspace(self, ref: ContainerRef) -> WorkspaceObservation:
        container = self._get_owned_container(ref)
        if container is None:
            raise DockerSessionError("Attempt container no longer exists.")
        with self._lock:
            policy = self._policies.get(ref.container_id)
        if policy is None:
            raise DockerSessionError("Container policy is unavailable for this manager instance.")
        archive_limit = policy.workspace_tmpfs_bytes + (policy.workspace_file_limit + 4) * 1024
        try:
            helper = self.client.api.exec_create(
                container.id,
                ["tar", "--create", "--file=-", "--directory=/workspace", "."],
                stdin=False,
                stdout=True,
                stderr=True,
                tty=False,
                privileged=False,
                user=policy.user,
                workdir="/workspace",
            )
            chunks = self.client.api.exec_start(helper["Id"], tty=False, stream=True)
            archive = bytearray()
            try:
                for chunk in chunks:
                    archive.extend(chunk)
                    if len(archive) > archive_limit:
                        raise WorkspaceError("Workspace archive exceeds the bounded inspection size.")
            finally:
                close_stream = getattr(chunks, "close", None)
                if close_stream is not None:
                    close_stream()
            result = self.client.api.exec_inspect(helper["Id"])
            if result.get("Running") or result.get("ExitCode") != 0:
                raise DockerSessionError("The workspace inspection helper failed.")
            return inspect_workspace_archive(bytes(archive), policy)
        except WorkspaceError:
            raise
        except DockerException as exc:
            raise DockerSessionError(f"Could not inspect the attempt workspace: {exc}") from exc

    def close_and_remove(self, ref: ContainerRef) -> CleanupResult:
        container = self._get_owned_container(ref)
        if container is None:
            return CleanupResult(removed=True)
        with self._lock:
            sessions = self._sessions.pop(ref.container_id, [])
            self._policies.pop(ref.container_id, None)
        for session in sessions:
            session.close()
        try:
            container.reload()
            if container.status == "running":
                try:
                    container.stop(timeout=2)
                except NotFound:
                    return CleanupResult(removed=True)
                except DockerException:
                    # Force removal below is scoped to this verified container only.
                    pass
            container.remove(force=True)
        except NotFound:
            return CleanupResult(removed=True)
        except DockerException as exc:
            raise DockerSessionError(f"Could not remove attempt container: {exc}") from exc
        return CleanupResult(removed=True)

    def close_client(self) -> None:
        """Close this adapter's Engine client when its owning process shuts down."""
        self.client.close()

    def remove_owned_containers(self) -> tuple[str, ...]:
        """Remove containers carrying both Bash Trainer ownership labels."""
        removed: list[str] = []
        try:
            containers = self.client.containers.list(
                all=True, filters={"label": [f"{APP_LABEL}={APP_LABEL_VALUE}"]}
            )
            for container in containers:
                labels = getattr(container, "labels", {}) or {}
                attempt_value = labels.get(ATTEMPT_LABEL)
                if labels.get(APP_LABEL) != APP_LABEL_VALUE or not attempt_value:
                    continue
                try:
                    attempt_id = UUID(attempt_value)
                except (ValueError, TypeError, AttributeError):
                    continue
                ref = ContainerRef(attempt_id, container.id)
                try:
                    result = self.close_and_remove(ref)
                    if result.removed:
                        removed.append(container.id)
                    else:
                        logging.getLogger(__name__).error(
                            "Docker did not confirm removal of owned container %s", container.id
                        )
                except Exception as exc:
                    # A bad container must not prevent cleanup of later owned ones.
                    logging.getLogger(__name__).exception(
                        "Could not remove owned container %s: %s", container.id, exc
                    )
        except DockerSessionError:
            raise
        except (DockerException, ValueError, TypeError) as exc:
            raise DockerSessionError(f"Could not remove stale Bash Trainer containers: {exc}") from exc
        return tuple(removed)

    def remove_owned_container(self, ref: ContainerRef) -> bool:
        """Remove one attempt's container after checking both ownership labels.

        A missing container is already clean; ownership mismatches remain errors.
        """
        return self.close_and_remove(ref).removed

    def _get_owned_container(self, ref: ContainerRef) -> Any | None:
        try:
            container = self.client.containers.get(ref.container_id)
        except NotFound:
            return None
        except DockerException as exc:
            raise DockerSessionError(f"Could not access attempt container: {exc}") from exc
        labels = getattr(container, "labels", {}) or {}
        if labels.get(APP_LABEL) != APP_LABEL_VALUE or labels.get(ATTEMPT_LABEL) != str(ref.attempt_id):
            raise ContainerOwnershipError("Container labels do not match this Bash Trainer attempt.")
        return container
