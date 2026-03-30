"""Typed identifiers and lightweight runtime state records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import NewType

WorkspaceId = NewType("WorkspaceId", str)
CapacityId = NewType("CapacityId", str)
ArtifactId = NewType("ArtifactId", str)
SessionId = NewType("SessionId", str)
KernelId = NewType("KernelId", str)


class KernelExecutionState(StrEnum):
    """Kernel execution states surfaced by Fabric payloads."""

    IDLE = "idle"
    BUSY = "busy"
    STARTING = "starting"
    RESTARTING = "restarting"
    DEAD = "dead"
    UNKNOWN = "unknown"


def parse_kernel_execution_state(value: object) -> KernelExecutionState:
    """Normalizes unknown upstream execution-state values to `UNKNOWN`."""
    if isinstance(value, str):
        try:
            return KernelExecutionState(value.lower())
        except ValueError:
            pass
    return KernelExecutionState.UNKNOWN


@dataclass(slots=True)
class WorkspaceContext:
    """Identifiers that scope metadata and runtime requests to one workspace."""

    workspace_id: WorkspaceId
    workspace_name: str
    capacity_id: CapacityId


@dataclass(slots=True)
class KernelContext:
    """Artifact runtime context needed for kernel REST calls and websocket traffic."""

    capacity_id: CapacityId
    workspace_id: WorkspaceId
    artifact_id: ArtifactId
    target_uri_host: str
    mwc_token: str
