"""Safe, bounded workspace setup archives and read-only observations."""

from __future__ import annotations

import io
import posixpath
import tarfile

from bash_trainer.application.ports import WorkspaceEntry, WorkspaceObservation
from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.exercises import SetupItem


class WorkspaceError(ValueError):
    """The setup or observed workspace violates the safe workspace contract."""


def build_setup_archive(
    setup: tuple[SetupItem, ...], policy: ContainerPolicy
) -> bytes:
    """Validate the entire setup and return a tar containing only dirs/files."""
    explicit: dict[str, SetupItem] = {}
    file_bytes = 0
    for index, item in enumerate(setup):
        relative = _setup_relative_path(item.path, f"setup item {index}")
        if relative in explicit:
            raise WorkspaceError(f"Duplicate workspace path: /workspace/{relative}.")
        if item.kind not in {"directory", "file"}:
            raise WorkspaceError(f"Unsupported setup type at /workspace/{relative}.")
        if item.kind == "directory" and item.content is not None:
            raise WorkspaceError(f"Directories cannot contain text: /workspace/{relative}.")
        if item.kind == "file" and item.content is not None and not isinstance(item.content, str):
            raise WorkspaceError(f"File content must be text: /workspace/{relative}.")
        if item.kind == "file":
            file_bytes += len((item.content or "").encode("utf-8"))
        explicit[relative] = item

    if file_bytes > policy.workspace_bytes_limit:
        raise WorkspaceError("Setup contents exceed the workspace byte limit.")

    files = {path for path, item in explicit.items() if item.kind == "file"}
    directories = {path for path, item in explicit.items() if item.kind == "directory"}
    for path in explicit:
        parent = posixpath.dirname(path)
        while parent:
            if parent in files:
                raise WorkspaceError(f"A file cannot be a parent path: /workspace/{parent}.")
            directories.add(parent)
            parent = posixpath.dirname(parent)
    if files & directories:
        collision = sorted(files & directories)[0]
        raise WorkspaceError(f"A workspace path is both a file and directory: /workspace/{collision}.")
    if len(files | directories) > policy.workspace_file_limit:
        raise WorkspaceError("Setup exceeds the workspace entry limit.")

    if not explicit:
        return b""

    stream = io.BytesIO()
    uid_text, _, gid_text = policy.user.partition(":")
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(directories, key=lambda value: (value.count("/"), value)):
            header = tarfile.TarInfo(path)
            header.type = tarfile.DIRTYPE
            header.mode = 0o755
            header.uid = int(uid_text)
            header.gid = int(gid_text or uid_text)
            header.mtime = 0
            archive.addfile(header)
        for path in sorted(files):
            content = (explicit[path].content or "").encode("utf-8")
            header = tarfile.TarInfo(path)
            header.type = tarfile.REGTYPE
            header.mode = 0o644
            header.uid = int(uid_text)
            header.gid = int(gid_text or uid_text)
            header.mtime = 0
            header.size = len(content)
            archive.addfile(header, io.BytesIO(content))
    return stream.getvalue()


def inspect_workspace_archive(data: bytes, policy: ContainerPolicy) -> WorkspaceObservation:
    """Parse an Engine archive without extracting or following symlinks."""
    overhead = (policy.workspace_file_limit + 4) * 1024
    if len(data) > policy.workspace_tmpfs_bytes + overhead:
        raise WorkspaceError("Workspace archive exceeds the bounded inspection size.")

    entries: list[WorkspaceEntry] = []
    seen: set[str] = set()
    total_bytes = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
            for member in archive:
                relative = _archive_relative_path(member.name, member.isdir())
                if relative is None:
                    continue
                if relative in seen:
                    raise WorkspaceError(f"Duplicate path in workspace archive: {relative}.")
                seen.add(relative)
                if len(seen) > policy.workspace_file_limit:
                    raise WorkspaceError("Workspace exceeds the workspace entry limit.")

                mode = member.mode & 0o7777
                if member.isdir():
                    entries.append(WorkspaceEntry(f"/workspace/{relative}", "directory", 0, mode))
                elif member.isfile():
                    total_bytes += member.size
                    if total_bytes > policy.workspace_bytes_limit:
                        raise WorkspaceError("Workspace exceeds the workspace byte limit.")
                    content_stream = archive.extractfile(member)
                    content = content_stream.read(member.size + 1) if content_stream else b""
                    if len(content) != member.size:
                        raise WorkspaceError(f"Truncated workspace file: {relative}.")
                    entries.append(WorkspaceEntry(f"/workspace/{relative}", "file", member.size, mode, content))
                elif member.issym():
                    link_target = _validate_link_target(relative, member.linkname)
                    entries.append(WorkspaceEntry(f"/workspace/{relative}", "symlink", len(member.linkname.encode()), mode, link_target=link_target))
                else:
                    raise WorkspaceError(f"Unsupported archive entry type at {relative}.")
    except (tarfile.TarError, OSError) as exc:
        raise WorkspaceError(f"Invalid workspace archive: {exc}") from exc

    return WorkspaceObservation(tuple(entries), total_bytes)


def _setup_relative_path(path: str, where: str) -> str:
    if not isinstance(path, str) or not path.startswith("/workspace/") or "\\" in path:
        raise WorkspaceError(f"{where} must be a normalized path below /workspace.")
    relative = path[len("/workspace/"):]
    parts = relative.split("/")
    if not relative or path.endswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise WorkspaceError(f"{where} must be a normalized path below /workspace.")
    if any("\x00" in part or len(part.encode("utf-8")) > 255 for part in parts):
        raise WorkspaceError(f"{where} contains a path component too long for the container filesystem.")
    if len(relative.encode("utf-8")) > 4096:
        raise WorkspaceError(f"{where} exceeds the container path length limit.")
    return "/".join(parts)


def _archive_relative_path(name: str, is_directory: bool) -> str | None:
    if not isinstance(name, str) or "\\" in name or name.startswith("/"):
        raise WorkspaceError("Workspace archive contains an absolute or invalid path.")
    value = name[:-1] if is_directory and name.endswith("/") else name
    if value in {"", ".", "./"}:
        return None
    if value.startswith("./"):
        value = value[2:]
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise WorkspaceError(f"Workspace archive path is not normalized: {name}.")
    if parts[0] == "workspace":
        parts = parts[1:]
    if not parts:
        return None
    return "/".join(parts)


def _validate_link_target(link_path: str, target: str) -> str:
    if not target or "\\" in target:
        raise WorkspaceError(f"Invalid symlink target at /workspace/{link_path}.")
    if target.startswith("/"):
        if target != "/workspace" and not target.startswith("/workspace/"):
            raise WorkspaceError(f"Symlink escapes /workspace: /workspace/{link_path} -> {target}.")
        target = target[len("/workspace"):].lstrip("/")
        parts: list[str] = []
    else:
        parts = link_path.split("/")[:-1]
    for component in target.split("/"):
        if component in {"", "."}:
            continue
        if component == "..":
            if not parts:
                raise WorkspaceError(f"Symlink escapes /workspace: /workspace/{link_path} -> {target}.")
            parts.pop()
        else:
            parts.append(component)
    return "/workspace/" + "/".join(parts) if parts else "/workspace"
