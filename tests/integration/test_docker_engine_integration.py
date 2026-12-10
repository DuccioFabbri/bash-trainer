from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from uuid import uuid4

import docker
import pytest
from docker.errors import DockerException, ImageNotFound

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.exercises import SetupItem
from bash_trainer.infrastructure.docker.session_manager import DockerSessionManager


@pytest.fixture
def docker_client():
    try:
        client = docker.from_env(timeout=15)
        client.ping()
        client.images.get("ubuntu:24.04")
    except (DockerException, ImageNotFound, OSError) as exc:
        pytest.skip(f"Docker Engine or local ubuntu:24.04 image unavailable: {exc}")
    try:
        yield client
    finally:
        client.close()


def test_real_engine_policy_setup_pty_isolation_and_cleanup(docker_client) -> None:
    policy = ContainerPolicy()
    manager = DockerSessionManager(docker_client)
    first_ref = None
    second_ref = None
    first_shell = None
    try:
        first_ref = manager.create(uuid4(), policy)
        second_ref = manager.create(uuid4(), policy)
        manager.apply_setup(first_ref, (SetupItem("/workspace/first.txt", "file", "one"),))
        manager.apply_setup(second_ref, (SetupItem("/workspace/second.txt", "file", "two"),))

        first_observation = manager.inspect_workspace(first_ref)
        second_observation = manager.inspect_workspace(second_ref)
        assert [entry.path for entry in first_observation.entries if entry.kind == "file"] == ["/workspace/first.txt"]
        assert [entry.path for entry in second_observation.entries if entry.kind == "file"] == ["/workspace/second.txt"]
        assert first_observation.entries[-1].content == b"one"
        assert second_observation.entries[-1].content == b"two"

        first_shell = manager.open_shell(first_ref)
        assert first_shell.is_running()
        first_shell.write(b"echo history_probe\nhistory -w /workspace/history_probe.txt\n")
        for _ in range(50):
            history_observation = manager.inspect_workspace(first_ref)
            history_file = next((entry for entry in history_observation.entries if entry.path == "/workspace/history_probe.txt"), None)
            if history_file is not None:
                break
            time.sleep(0.1)
        assert history_file is not None and history_file.content == b""
        exec_details = docker_client.api.exec_inspect(first_shell.exec_id)
        assert exec_details["Running"] is True
        assert exec_details["ProcessConfig"]["tty"] is True
        first_shell.write(b"printf integration > /workspace/from-pty.txt\n")
        for _ in range(50):
            pty_observation = manager.inspect_workspace(first_ref)
            if any(entry.path == "/workspace/from-pty.txt" for entry in pty_observation.entries):
                break
            time.sleep(0.1)
        pty_file = next(entry for entry in pty_observation.entries if entry.path == "/workspace/from-pty.txt")
        assert pty_file.content == b"integration"

        container = docker_client.containers.get(first_ref.container_id)
        container.reload()
        config = container.attrs["Config"]
        host = container.attrs["HostConfig"]
        assert config["User"] == "1000:1000"
        assert host["NetworkMode"] == "none"
        assert host["ReadonlyRootfs"] is True
        assert host["Memory"] == policy.memory_bytes
        assert host["NanoCpus"] == policy.nano_cpus
        assert host["PidsLimit"] == policy.pids_limit
        assert host["Init"] is True
        assert "ALL" in host["CapDrop"]
        assert "no-new-privileges:true" in host["SecurityOpt"]
        assert not any(mount.get("Type") == "bind" for mount in container.attrs.get("Mounts", []))

        first_shell.write(b"sleep 3 &\ndisown %1\nchild=$!\nprintf '%s' \"$child\" > /tmp/orphan.pid\nexit\n")
        for _ in range(50):
            if not first_shell.is_running():
                break
            time.sleep(0.1)
        assert not first_shell.is_running()
        no_history_file = container.exec_run(
            ["bash", "--noprofile", "--norc", "-c", 'test ! -e "$1"', "check", "/tmp/.bash_history"],
            user=policy.user,
        )
        assert no_history_file.exit_code == 0
        container.reload()
        assert container.status == "running"
        pid_result = container.exec_run(["cat", "/tmp/orphan.pid"], user=policy.user)
        assert pid_result.exit_code == 0
        child_pid = pid_result.output.decode("ascii").strip()
        assert child_pid.isdecimal()
        status = container.exec_run(["cat", f"/proc/{child_pid}/status"], user=policy.user)
        parent = re.search(rb"^PPid:\s+(\d+)$", status.output, re.MULTILINE)
        assert status.exit_code == 0 and parent is not None and parent.group(1) == b"1"

        reap_deadline = time.monotonic() + 6
        while time.monotonic() < reap_deadline:
            proc_exists = container.exec_run(
                ["bash", "--noprofile", "--norc", "-c", 'test -e "/proc/$1"', "check", child_pid],
                user=policy.user,
            )
            if proc_exists.exit_code != 0:
                break
            time.sleep(0.1)
        assert proc_exists.exit_code != 0, "init did not reap the exited orphan process"
        container.reload()
        assert container.status == "running"
    finally:
        if first_shell is not None:
            first_shell.close()
        try:
            if first_ref is not None:
                manager.close_and_remove(first_ref)
        finally:
            if second_ref is not None:
                manager.close_and_remove(second_ref)
