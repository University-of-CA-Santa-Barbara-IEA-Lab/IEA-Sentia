from __future__ import annotations

import asyncio
import logging
import shutil
import shlex
import tarfile
import json
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

from agents import RunConfig
from agents.run_config import SandboxRunConfig

from .config import PACKAGE_DIR, SENTIA_AGENTS_ARTIFACTS_DIR, SNAPSHOTS_DIR, settings

logger = logging.getLogger(__name__)


class SandboxUnavailableError(RuntimeError):
    """Raised when sentia_agents cannot create its required sandbox session."""


def _build_sandbox_image_if_missing(docker_client: Any, image_name: str) -> None:
    """Build the sandbox image from Dockerfile.sandbox when it is not available locally.

    On first launch (or after Docker Desktop restarts) the local image cache may not be
    immediately visible, causing the SDK to attempt a Docker Hub pull that always fails
    for a locally-built image.  Building from the bundled Dockerfile.sandbox ensures the
    image is present before the SDK tries to create a container.
    """
    import docker.errors  # type: ignore

    try:
        docker_client.images.get(image_name)
        return  # image already present — nothing to do
    except docker.errors.ImageNotFound:
        pass

    dockerfile_path = PACKAGE_DIR / "Dockerfile.sandbox"
    if not dockerfile_path.exists():
        raise SandboxUnavailableError(f"Sandbox image {image_name} is missing, and {dockerfile_path} does not exist.")

    try:
        logger.info("Building sandbox image '%s' from Dockerfile.sandbox ...", image_name)
        # Consume the build stream and inspect the requested tag. The high-level
        # builder may inspect a short intermediate ID that Docker Desktop cannot resolve.
        build_log = []
        for event in docker_client.api.build(
            path=str(PACKAGE_DIR),
            dockerfile="Dockerfile.sandbox",
            tag=image_name,
            rm=True,
            decode=True,
        ):
            build_log.append(event)
            if "error" in event:
                raise docker.errors.BuildError(event["error"], build_log)
        docker_client.images.get(image_name)
        logger.info("Sandbox image '%s' built successfully.", image_name)
    except Exception as exc:
        raise SandboxUnavailableError(f"Failed to build local sandbox image {image_name}: {exc}") from exc


async def create_shared_sandbox_session(session_id: str) -> tuple[Any, Any]:
    """Create a single Docker sandbox session to share across all sandbox agents in one run.

    Uses a LocalSnapshot keyed by session_id so the workspace (analytics artifacts, memory
    files) persists across multiple runs of the same session. On the first run the snapshot
    doesn't exist yet and the session starts fresh; subsequent runs restore the prior workspace.

    Returns (client, session). The caller must start the session with
    `async with session:` before use.
    """
    if not settings.use_docker_sandbox:
        raise SandboxUnavailableError("SENTIA_AGENTS_USE_DOCKER=0, but sentia_agents sandbox agents require Docker.")
    try:
        from docker import from_env as docker_from_env  # type: ignore
        from agents.sandbox.sandboxes.docker import DockerSandboxClient, DockerSandboxClientOptions
        from agents.sandbox.snapshot import LocalSnapshot
    except Exception as exc:
        raise SandboxUnavailableError(f"Docker sandbox imports unavailable: {exc}") from exc
    try:
        docker_client = docker_from_env()
        sdk_client = DockerSandboxClient(docker_client)
    except Exception as exc:
        raise SandboxUnavailableError(f"Docker daemon unavailable: {exc}") from exc
    try:
        loop = asyncio.get_running_loop()
        image_name = settings.sandbox_image
        # Docker Desktop's containerd image store may list the short alias but
        # return 404 when inspecting it. Normalize the bundled image's old name.
        if image_name in {"sentia-agents-sandbox", "sentia-agents-sandbox:latest"}:
            image_name = "docker.io/library/sentia-agents-sandbox:latest"
        await loop.run_in_executor(None, _build_sandbox_image_if_missing, docker_client, image_name)
        from .sandbox_agents import shared_sandbox_manifest
        SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        snapshot = LocalSnapshot(id=session_id, base_path=SNAPSHOTS_DIR)
        session = await sdk_client.create(
            options=DockerSandboxClientOptions(image=image_name),
            manifest=shared_sandbox_manifest(session_id),
            snapshot=snapshot,
        )
        return sdk_client, session
    except Exception as exc:
        raise SandboxUnavailableError(f"Failed to create sandbox session: {exc}") from exc


async def ensure_current_session_artifact_root(session: Any, session_id: str) -> None:
    """Keep only the active session artifact directory visible in the sandbox workspace."""
    script = "\n".join(
        [
            "from pathlib import Path",
            "import shutil",
            "root = Path('sentia_agents_artifacts')",
            f"current = Path({json.dumps(session_id)}).name",
            "root.mkdir(exist_ok=True)",
            "(root / current).mkdir(parents=True, exist_ok=True)",
            "for path in root.iterdir():",
            "    if path.name == current:",
            "        continue",
            "    if path.is_dir():",
            "        shutil.rmtree(path)",
            "    else:",
            "        path.unlink()",
        ]
    )
    result = await session.exec(f"python -c {shlex.quote(script)}", timeout=30)
    if not result.ok():
        stderr = result.stderr.decode("utf-8", errors="replace") if isinstance(result.stderr, bytes) else str(result.stderr)
        raise SandboxUnavailableError(f"Failed to isolate current session artifact directory: {stderr}")


async def export_artifacts_from_session(session: Any, session_id: str) -> list[Path]:
    """Copy generated artifact files from the sandbox workspace to the host artifact directory.

    LocalDir entries are materialized into the sandbox workspace, so files written
    by the sandbox are not automatically copied back to the source directory.
    """
    artifact_root = PurePosixPath("sentia_agents_artifacts") / session_id
    host_root = (SENTIA_AGENTS_ARTIFACTS_DIR / session_id).resolve()
    SENTIA_AGENTS_ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

    archive_command = (
        f"if [ -d {shlex.quote(artifact_root.as_posix())} ]; then "
        f"tar -C {shlex.quote(artifact_root.as_posix())} -cf - .; "
        "fi"
    )
    try:
        result = await session.exec(archive_command, timeout=30)
    except Exception:
        return []
    if not result.ok():
        return []
    if not result.stdout:
        return []

    exported: list[Path] = []
    try:
        archive = tarfile.open(fileobj=BytesIO(result.stdout), mode="r:*")
    except tarfile.TarError:
        return []

    with archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            try:
                relative_path = PurePosixPath(member.name).relative_to(".")
            except ValueError:
                relative_path = PurePosixPath(member.name)
            if member.name.startswith("/") or ".." in relative_path.parts:
                continue
            if not relative_path.parts:
                continue
            host_path = (host_root / Path(*relative_path.parts)).resolve()
            try:
                host_path.relative_to(host_root)
            except ValueError:
                continue

            source = archive.extractfile(member)
            if source is None:
                continue
            with source:
                host_path.parent.mkdir(parents=True, exist_ok=True)
                with host_path.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
            exported.append(host_path)

    return exported


def run_config_with_shared_session(
    workflow_name: str,
    client: Any,
    session: Any,
    *,
    session_id: str | None = None,
) -> RunConfig:
    """RunConfig that injects a pre-created live session so all sandbox agents share it."""
    return RunConfig(
        workflow_name=workflow_name,
        tracing_disabled=settings.tracing_disabled,
        group_id=session_id,
        trace_metadata={"session_id": session_id or "", "agent_core": "sentia_agents"},
        sandbox=SandboxRunConfig(client=client, session=session),
    )
