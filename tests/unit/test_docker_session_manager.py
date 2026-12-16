from __future__ import annotations

import io
import sys
import tarfile
from pathlib import Path
from uuid import uuid4

import docker
import pytest
from docker.errors import ImageNotFound, NotFound

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.ports import ContainerRef
from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.exercises import SetupItem
from bash_trainer.infrastructure.docker.workspace import WorkspaceError
from bash_trainer.infrastructure.docker.session_manager import (
    APP_LABEL,
    APP_LABEL_VALUE,
    ATTEMPT_LABEL,
    ContainerOwnershipError,
    DockerImageUnavailable,
    DockerSessionManager,
)


class FakeSocket:
    def __init__(self) -> None:
        self.closed = False
        self.write_shutdown = False
        self.writes: list[bytes] = []

    def recv(self, size: int) -> bytes:
        return b"output"[:size]

    def sendall(self, data: bytes) -> None:
        self.writes.append(data)

    def shutdown(self, how: int) -> None:
        self.write_shutdown = True

    def close(self) -> None:
        self.closed = True


class FakeContainer:
    def __init__(self, container_id: str, labels: dict[str, str]) -> None:
        self.id = container_id
        self.labels = labels
        self.status = "created"
        self.attrs: dict[str, object] = {}
        self.removed = False
        self.fail_remove = False
        self.archive: bytes | None = None

    def start(self) -> None:
        self.status = "running"

    def reload(self) -> None:
        if self.removed:
            raise NotFound("gone")

    def put_archive(self, path: str, data: bytes) -> bool:
        assert path == "/workspace"
        self.archive = data
        return True

    def get_archive(self, path: str) -> tuple[list[bytes], dict[str, object]]:
        assert path == "/workspace"
        return [self.archive or b""], {}

    def stop(self, timeout: int) -> None:
        self.status = "exited"

    def remove(self, force: bool) -> None:
        if self.fail_remove:
            raise docker.errors.APIError("remove failed", response=None, explanation="failed")
        self.removed = True


class FakeImages:
    def __init__(self, missing: bool = False) -> None:
        self.missing = missing
        self.lookups: list[str] = []

    def get(self, image: str) -> object:
        self.lookups.append(image)
        if self.missing:
            raise ImageNotFound("not cached")
        return object()


class FakeContainers:
    def __init__(self) -> None:
        self.created: list[FakeContainer] = []
        self.options: dict[str, object] = {}

    def create(self, **options: object) -> FakeContainer:
        self.options = options
        labels = options["labels"]
        assert isinstance(labels, dict)
        container = FakeContainer(f"container-{len(self.created) + 1}", labels)
        self.created.append(container)
        return container

    def get(self, container_id: str) -> FakeContainer:
        for container in self.created:
            if container.id == container_id and not container.removed:
                return container
        raise NotFound("gone")

    def list(self, *, all: bool, filters: dict[str, object]) -> list[FakeContainer]:
        assert all is True
        assert filters == {"label": [f"{APP_LABEL}={APP_LABEL_VALUE}"]}
        return [container for container in self.created if not container.removed]


class FakeAPI:
    def __init__(self) -> None:
        self.sockets: list[FakeSocket] = []
        self.exec_options: dict[str, object] = {}
        self.create_options: list[dict[str, object]] = []
        self.exec_running = {"exec-setup": False, "exec-inspect": False, "exec-1": True}
        self.archive_chunks: list[bytes] = []
        self.resize: tuple[int, int] | None = None

    def exec_create(self, container_id: str, command: list[str], **options: object) -> dict[str, str]:
        self.exec_options = {"container_id": container_id, "command": command, **options}
        self.create_options.append(self.exec_options)
        if command[0] == "tar":
            exec_id = "exec-inspect" if command[1] == "--create" else "exec-setup"
        else:
            exec_id = "exec-1"
        return {"Id": exec_id}

    def exec_start(self, exec_id: str, **options: object):
        if exec_id == "exec-inspect":
            assert options == {"tty": False, "stream": True}
            return iter(self.archive_chunks)
        tty = exec_id == "exec-1"
        assert options == {"tty": tty, "socket": True}
        socket = FakeSocket()
        self.sockets.append(socket)
        return socket

    def exec_inspect(self, exec_id: str) -> dict[str, object]:
        return {"Running": self.exec_running[exec_id], "ExitCode": 0}

    def exec_resize(self, exec_id: str, *, height: int, width: int) -> None:
        self.resize = (width, height)


class FakeDockerClient:
    def __init__(self, missing_image: bool = False) -> None:
        self.images = FakeImages(missing_image)
        self.containers = FakeContainers()
        self.api = FakeAPI()
        self.pinged = False
        self.closed = False

    def ping(self) -> bool:
        self.pinged = True
        return True

    def close(self) -> None:
        self.closed = True


def test_create_applies_full_policy_and_attempt_labels_without_host_mounts() -> None:
    client = FakeDockerClient()
    manager = DockerSessionManager(client)
    attempt_id = uuid4()
    policy = ContainerPolicy()
    ref = manager.create(attempt_id, policy)
    options = client.containers.options

    assert ref == ContainerRef(attempt_id, "container-1")
    assert options["image"] == "ubuntu:24.04"
    assert options["command"] == ["sleep", "infinity"]
    assert options["init"] is True
    assert options["user"] == "1000:1000"
    assert options["network_mode"] == "none"
    assert options["read_only"] is True
    assert options["pids_limit"] == 64
    assert options["mem_limit"] == 256 * 1024 * 1024
    assert options["nano_cpus"] == 1_000_000_000
    assert options["cap_drop"] == ["ALL"]
    assert options["security_opt"] == ["no-new-privileges:true"]
    assert options["tmpfs"]["/workspace"].endswith("size=67108864,mode=1777")
    assert options["tmpfs"]["/tmp"].endswith("size=16777216,mode=1777")
    assert "volumes" not in options and "privileged" not in options
    assert options["labels"] == {APP_LABEL: APP_LABEL_VALUE, ATTEMPT_LABEL: str(attempt_id)}


def test_missing_image_is_explicit_and_never_creates_a_container() -> None:
    client = FakeDockerClient(missing_image=True)
    manager = DockerSessionManager(client)
    with pytest.raises(DockerImageUnavailable, match="no pull was attempted"):
        manager.create(uuid4(), ContainerPolicy())
    assert not client.containers.created


def test_shell_exec_is_pty_and_does_not_own_container_lifecycle() -> None:
    client = FakeDockerClient()
    manager = DockerSessionManager(client)
    attempt_id = uuid4()
    ref = manager.create(attempt_id, ContainerPolicy())
    with pytest.raises(Exception, match="setup must finish"):
        manager.open_shell(ref)
    manager.apply_setup(ref, (SetupItem("/workspace/a.txt", "file", "hi"),))
    session = manager.open_shell(ref)

    assert client.api.exec_options["command"] == ["bash", "--noprofile", "--norc", "-i"]
    assert client.api.exec_options["tty"] is True
    assert client.api.exec_options["stdin"] is True
    session.write(b"echo test\n")
    assert client.api.sockets[-1].writes == [b"echo test\n"]
    assert session.read(6) == b"output"
    session.resize(120, 40)
    assert client.api.resize == (120, 40)
    assert session.is_running()

    client.api.exec_running["exec-1"] = False
    assert not session.is_running()
    assert client.containers.created[0].status == "running"

    manager.close_and_remove(ref)
    assert all(socket.closed for socket in client.api.sockets)
    setup_exec = client.api.create_options[0]
    assert setup_exec["command"] == ["tar", "--extract", "--file=-", "--directory=/workspace", "--no-same-owner", "--no-same-permissions"]
    assert setup_exec["privileged"] is False and setup_exec["user"] == "1000:1000"
    assert client.containers.created[0].removed
    assert manager.close_and_remove(ref).removed


def test_setup_failure_removes_container_and_wrong_owner_is_preserved() -> None:
    client = FakeDockerClient()
    manager = DockerSessionManager(client)
    ref = manager.create(uuid4(), ContainerPolicy())
    with pytest.raises(Exception, match="Workspace setup failed"):
        manager.apply_setup(ref, (SetupItem("/workspace/../bad", "file", "x"),))
    assert client.containers.created[0].removed

    other = manager.create(uuid4(), ContainerPolicy())
    wrong_ref = ContainerRef(uuid4(), other.container_id)
    with pytest.raises(ContainerOwnershipError):
        manager.close_and_remove(wrong_ref)
    assert not client.containers.created[1].removed


def test_recovery_removes_only_containers_with_both_valid_bash_trainer_labels() -> None:
    client = FakeDockerClient()
    manager = DockerSessionManager(client)
    manager.create(uuid4(), ContainerPolicy())
    unrelated = FakeContainer("unrelated", {"other": "yes"})
    client.containers.created.append(unrelated)
    missing_attempt = FakeContainer("missing-attempt", {APP_LABEL: APP_LABEL_VALUE})
    client.containers.created.append(missing_attempt)

    assert len(manager.remove_owned_containers()) == 1
    assert client.containers.created[0].removed
    assert not unrelated.removed
    assert not missing_attempt.removed


def test_recovery_continues_after_one_owned_container_removal_fails():
    client = FakeDockerClient()
    manager = DockerSessionManager(client)
    first = manager.create(uuid4(), ContainerPolicy())
    second = manager.create(uuid4(), ContainerPolicy())
    client.containers.created[0].fail_remove = True

    removed = manager.remove_owned_containers()

    assert removed == (second.container_id,)
    assert not client.containers.created[0].removed
    assert client.containers.created[1].removed


def test_open_shell_uses_non_privileged_user_and_fixed_workspace() -> None:
    client = FakeDockerClient()
    manager = DockerSessionManager(client)
    ref = manager.create(uuid4(), ContainerPolicy())
    manager.apply_setup(ref, ())
    manager.open_shell(ref)
    options = client.api.exec_options
    assert options["privileged"] is False
    assert options["user"] == "1000:1000"
    assert options["workdir"] == "/workspace"
    assert options["environment"]["HISTFILE"] == "/dev/null"
    assert options["environment"]["HISTSIZE"] == "0"
    assert options["environment"]["HISTFILESIZE"] == "0"


def test_workspace_inspection_uses_fixed_bounded_tar_exec_and_returns_content() -> None:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        member = tarfile.TarInfo("./note.txt")
        member.size = 4
        archive.addfile(member, io.BytesIO(b"text"))
    client = FakeDockerClient()
    client.api.archive_chunks = [output.getvalue()]
    manager = DockerSessionManager(client)
    ref = manager.create(uuid4(), ContainerPolicy())

    observation = manager.inspect_workspace(ref)

    assert observation.entries[0].path == "/workspace/note.txt"
    assert observation.entries[0].content == b"text"
    inspect_exec = client.api.create_options[-1]
    assert inspect_exec["command"] == ["tar", "--create", "--file=-", "--directory=/workspace", "."]
    assert inspect_exec["privileged"] is False and inspect_exec["user"] == "1000:1000"
    manager.close_and_remove(ref)


def test_workspace_inspection_rejects_external_symlink_without_following_it() -> None:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        member = tarfile.TarInfo("./escape")
        member.type = tarfile.SYMTYPE
        member.linkname = "../../etc/passwd"
        archive.addfile(member)
    client = FakeDockerClient()
    client.api.archive_chunks = [output.getvalue()]
    manager = DockerSessionManager(client)
    ref = manager.create(uuid4(), ContainerPolicy())

    with pytest.raises(WorkspaceError, match="escapes /workspace"):
        manager.inspect_workspace(ref)
    manager.close_and_remove(ref)
