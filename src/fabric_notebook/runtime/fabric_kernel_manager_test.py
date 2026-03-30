from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, cast

import nbformat
import pytest

from fabric_notebook.fabric.state import (
    ArtifactId,
    CapacityId,
    KernelContext,
    KernelExecutionState,
    KernelId,
    SessionId,
    WorkspaceContext,
    WorkspaceId,
)
from fabric_notebook.notebooks import NotebookArtifact, ResolvedNotebook, SourceFormat
from fabric_notebook.runtime.fabric_kernel_manager import FabricKernelClient, FabricKernelManager
from fabric_notebook.runtime.session_manager import NotebookSession

if TYPE_CHECKING:
    from fabric_notebook.fabric.fabric_api import FabricAPI


class _UnusedFabricAPI:
    ws_client = object()


class _RecordingClient(FabricKernelClient):
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs


def _resolved_notebook() -> ResolvedNotebook:
    artifact_dir = Path("/Users/myyra/Git/github.com/myyra/fabric-workspace/Test Notebook.Notebook")
    artifact = NotebookArtifact(
        logical_id="logical-1",
        display_name="Demo Notebook",
        artifact_dir=artifact_dir,
        platform_path=artifact_dir / ".platform",
        ipynb_path=artifact_dir / "notebook-content.ipynb",
        py_path=None,
    )
    notebook = nbformat.v4.new_notebook(
        metadata={"kernelspec": {"name": "synapse_pyspark", "display_name": "synapse_pyspark", "language": "python"}},
        cells=[nbformat.v4.new_code_cell("print('hello')")],
    )
    return ResolvedNotebook(
        artifact=artifact,
        source_path=artifact.ipynb_path or artifact_dir / "notebook-content.ipynb",
        source_format=SourceFormat.IPYNB,
        notebook=notebook,
        cells=(),
    )


def _session() -> NotebookSession:
    context = KernelContext(
        capacity_id=CapacityId("capacity-1"),
        workspace_id=WorkspaceId("workspace-1"),
        artifact_id=ArtifactId("artifact-1"),
        target_uri_host="cluster.fabric.microsoft.com",
        mwc_token="token-1",
    )
    return NotebookSession(
        artifact_display_name="Demo Notebook",
        artifact_id=ArtifactId("artifact-1"),
        local_source_path=Path(
            "/Users/myyra/Git/github.com/myyra/fabric-workspace/Test Notebook.Notebook/notebook-content.ipynb"
        ),
        context=context,
        session_id=SessionId("session-1"),
        session_model={"id": "session-1", "kernel": {"id": "kernel-1"}},
        kernel_id=KernelId("kernel-1"),
        kernel_model={"id": "kernel-1", "execution_state": "idle"},
        execution_state=KernelExecutionState.IDLE,
    )


def test_client_includes_session_context_for_existing_session() -> None:
    manager = FabricKernelManager(
        notebook=None,
        workspace=WorkspaceContext(
            workspace_id=WorkspaceId("workspace-1"),
            workspace_name="demo",
            capacity_id=CapacityId("capacity-1"),
        ),
        fabric_api=cast("FabricAPI", _UnusedFabricAPI()),
        session=_session(),
    )
    manager.client_factory = _RecordingClient

    client = manager.client()

    assert isinstance(client, _RecordingClient)
    assert client.kwargs["kernel_id"] == "kernel-1"
    assert client.kwargs["session_id"] == "session-1"
    assert isinstance(client.kwargs["kernel_context"], KernelContext)
    assert client.kwargs["kernel_context"].artifact_id == "artifact-1"


@pytest.mark.asyncio
async def test_start_kernel_uses_manager_kernel_name(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, str | None] = {}
    session = _session()

    async def fake_start_or_reuse_session(**kwargs: object) -> NotebookSession:
        kernel_name_override = kwargs.get("kernel_name_override")
        captured["kernel_name_override"] = kernel_name_override if isinstance(kernel_name_override, str) else None
        await asyncio.sleep(0)
        return session

    monkeypatch.setattr(
        "fabric_notebook.runtime.fabric_kernel_manager.start_or_reuse_session", fake_start_or_reuse_session
    )

    manager = FabricKernelManager(
        notebook=_resolved_notebook(),
        workspace=WorkspaceContext(
            workspace_id=WorkspaceId("workspace-1"),
            workspace_name="demo",
            capacity_id=CapacityId("capacity-1"),
        ),
        fabric_api=cast("FabricAPI", _UnusedFabricAPI()),
        kernel_name="custom-kernel",
    )

    await manager.start_kernel()

    assert captured == {"kernel_name_override": "custom-kernel"}
    assert manager.kernel_id == "kernel-1"
