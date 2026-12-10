"""Validated, centralized application and container configuration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ContainerPolicy:
    """Resource and isolation limits shared by every exercise container."""

    image: str = "ubuntu:24.04"
    timeout_seconds: int = 30 * 60
    memory_bytes: int = 256 * 1024 * 1024
    nano_cpus: int = 1_000_000_000
    pids_limit: int = 64
    workspace_file_limit: int = 100
    workspace_bytes_limit: int = 10 * 1024 * 1024
    terminal_output_bytes_limit: int = 1 * 1024 * 1024
    workspace_tmpfs_bytes: int = 64 * 1024 * 1024
    temp_tmpfs_bytes: int = 16 * 1024 * 1024
    network_disabled: bool = True
    read_only_rootfs: bool = True
    user: str = "1000:1000"
    cap_drop: tuple[str, ...] = ("ALL",)
    no_new_privileges: bool = True

    def __post_init__(self) -> None:
        if not self.image.strip() or any(char.isspace() for char in self.image):
            raise ValueError("image must be a non-empty Docker image reference.")
        for field_name in (
            "timeout_seconds",
            "memory_bytes",
            "nano_cpus",
            "pids_limit",
            "workspace_file_limit",
            "workspace_bytes_limit",
            "terminal_output_bytes_limit",
            "workspace_tmpfs_bytes",
            "temp_tmpfs_bytes",
        ):
            value = getattr(self, field_name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{field_name} must be a positive integer.")
        if not self.network_disabled or not self.read_only_rootfs:
            raise ValueError("V1 requires disabled networking and a read-only rootfs.")
        if not isinstance(self.user, str) or self.user.count(":") != 1:
            raise ValueError("user must use the UID:GID format.")
        uid, gid = self.user.split(":")
        if not uid.isdecimal() or not gid.isdecimal():
            raise ValueError("user must use numeric UID:GID values.")
        if int(uid) == 0 or int(gid) == 0:
            raise ValueError("V1 containers must use non-root UID and GID values.")
        if self.cap_drop != ("ALL",):
            raise ValueError("V1 containers must drop all Linux capabilities.")
        if not self.no_new_privileges:
            raise ValueError("V1 containers require no-new-privileges.")


@dataclass(frozen=True, slots=True)
class Settings:
    """Local process settings; exercise YAML cannot override container policy."""

    project_root: Path
    database_path: Path
    exercise_root: Path
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    streamlit_host: str = "127.0.0.1"
    streamlit_port: int = 8501
    container_policy: ContainerPolicy = ContainerPolicy()

    def __post_init__(self) -> None:
        if self.api_host not in ("127.0.0.1", "localhost"):
            raise ValueError("The local API must bind to loopback only.")
        if self.streamlit_host not in ("127.0.0.1", "localhost"):
            raise ValueError("Streamlit must bind to loopback only.")
        if not 1 <= self.api_port <= 65535:
            raise ValueError("api_port must be between 1 and 65535.")
        if not 1 <= self.streamlit_port <= 65535:
            raise ValueError("streamlit_port must be between 1 and 65535.")

    @classmethod
    def for_project(cls, project_root: Path) -> Settings:
        root = project_root.resolve()
        return cls(
            project_root=root,
            database_path=root / "data" / "bash-trainer.sqlite3",
            exercise_root=root / "exercises",
        )
