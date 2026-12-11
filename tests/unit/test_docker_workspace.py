from __future__ import annotations

import io
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.exercises import SetupItem
from bash_trainer.infrastructure.docker.workspace import (
    WorkspaceError,
    build_setup_archive,
    inspect_workspace_archive,
)


def _archive(*members: tarfile.TarInfo, contents: dict[str, bytes] | None = None) -> bytes:
    output = io.BytesIO()
    contents = contents or {}
    with tarfile.open(fileobj=output, mode="w") as archive:
        for member in members:
            archive.addfile(member, io.BytesIO(contents[member.name]) if member.name in contents else None)
    return output.getvalue()


def test_builds_bounded_archive_with_implicit_directories_and_text() -> None:
    archive = build_setup_archive(
        (SetupItem("/workspace/docs/readme.txt", "file", "Bash\r\n"),),
        ContainerPolicy(),
    )
    observation = inspect_workspace_archive(archive, ContainerPolicy())
    assert [(entry.path, entry.kind) for entry in observation.entries] == [
        ("/workspace/docs", "directory"),
        ("/workspace/docs/readme.txt", "file"),
    ]
    assert observation.entries[1].content == b"Bash\r\n"
    assert observation.total_file_bytes == 6


@pytest.mark.parametrize("path", [
    "/workspace/../etc/passwd",
    "/workspace/docs//a.txt",
    "/workspace/docs/./a.txt",
    "/workspace/docs/a.txt/",
    "C:/workspace/a.txt",
])
def test_rejects_non_normalized_or_escaping_setup_paths(path: str) -> None:
    with pytest.raises(WorkspaceError):
        build_setup_archive((SetupItem(path, "file", "x"),), ContainerPolicy())


def test_rejects_file_parent_conflicts_and_entry_limit() -> None:
    with pytest.raises(WorkspaceError, match="parent path"):
        build_setup_archive(
            (SetupItem("/workspace/a", "file", "x"), SetupItem("/workspace/a/b", "file", "y")),
            ContainerPolicy(),
        )
    with pytest.raises(WorkspaceError, match="entry limit"):
        build_setup_archive(
            (SetupItem("/workspace/a/b", "file", "x"), SetupItem("/workspace/c", "directory")),
            ContainerPolicy(workspace_file_limit=2),
        )


def test_rejects_setup_content_over_byte_quota() -> None:
    with pytest.raises(WorkspaceError, match="byte limit"):
        build_setup_archive(
            (SetupItem("/workspace/file.txt", "file", "12345"),),
            ContainerPolicy(workspace_bytes_limit=4),
        )


def test_rejects_symlink_that_escapes_workspace_and_accepts_internal_link() -> None:
    outside = tarfile.TarInfo("workspace/docs/out")
    outside.type = tarfile.SYMTYPE
    outside.linkname = "../../etc/passwd"
    with pytest.raises(WorkspaceError, match="escapes /workspace"):
        inspect_workspace_archive(_archive(outside), ContainerPolicy())

    internal = tarfile.TarInfo("workspace/docs/in")
    internal.type = tarfile.SYMTYPE
    internal.linkname = "../readme.txt"
    result = inspect_workspace_archive(_archive(internal), ContainerPolicy())
    assert result.entries[0].link_target == "/workspace/readme.txt"


def test_rejects_tar_path_traversal_and_hardlinks() -> None:
    traversal = tarfile.TarInfo("workspace/../outside")
    with pytest.raises(WorkspaceError, match="not normalized"):
        inspect_workspace_archive(_archive(traversal), ContainerPolicy())

    hardlink = tarfile.TarInfo("workspace/link")
    hardlink.type = tarfile.LNKTYPE
    hardlink.linkname = "workspace/file"
    with pytest.raises(WorkspaceError, match="Unsupported archive entry"):
        inspect_workspace_archive(_archive(hardlink), ContainerPolicy())


def test_workspace_observation_preserves_special_permission_bits() -> None:
    executable = tarfile.TarInfo("workspace/run.sh")
    executable.type = tarfile.REGTYPE
    executable.mode = 0o4755
    executable.size = 1
    observation = inspect_workspace_archive(
        _archive(executable, contents={"workspace/run.sh": b"x"}),
        ContainerPolicy(),
    )
    assert observation.entries[0].mode == 0o4755
