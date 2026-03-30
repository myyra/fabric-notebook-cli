"""Fabric notebook session discovery, creation, reuse, and closing helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from fabric_notebook.fabric.fabric_api import ArtifactLookupError
from fabric_notebook.fabric.json_types import JsonObject, is_json_array, is_json_object
from fabric_notebook.fabric.state import (
    ArtifactId,
    KernelContext,
    KernelExecutionState,
    KernelId,
    SessionId,
    WorkspaceContext,
    parse_kernel_execution_state,
)
from fabric_notebook.notebooks import build_artifact_index, preferred_source_path
from fabric_notebook.runtime.ws_normalization import normalize_model_timestamps

if TYPE_CHECKING:
    import httpx

    from fabric_notebook.fabric.fabric_api import FabricAPI
    from fabric_notebook.notebooks import NotebookArtifact, ResolvedNotebook

_DEFAULT_KERNEL_NAME = "synapse_pyspark"
_HTTP_BAD_REQUEST_STATUS = 400
_HTTP_NOT_FOUND_STATUS = 404
type NonEmptyString = Annotated[str, StringConstraints(min_length=1)]


class NotebookSessionError(RuntimeError):
    """Structured runtime error for Fabric session lifecycle operations.

    Attributes:
        code: Stable error category used by higher layers to distinguish
            ambiguity, upstream failures, and invalid responses.
        details: Optional machine-readable context from the upstream response or
            local resolution step.
    """

    def __init__(self, *, code: str, message: str, details: dict[str, object] | None = None) -> None:
        """Initializes the session error with a stable code and optional details."""
        super().__init__(message)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True, slots=True)
class NotebookSession:
    """Resolved notebook identity paired with the active Fabric session state.

    The object keeps both parsed identifiers and the original upstream session
    and kernel models because later commands need the IDs for control calls but
    also surface raw state such as the execution status.
    """

    artifact_display_name: str
    artifact_id: ArtifactId
    local_source_path: Path | None
    context: KernelContext
    session_id: SessionId
    session_model: JsonObject
    kernel_id: KernelId
    kernel_model: JsonObject
    execution_state: KernelExecutionState


@dataclass(frozen=True, slots=True)
class ParsedSessionModel:
    """Validated session payload with typed identifiers and normalized raw model."""

    raw_model: JsonObject
    session_id: SessionId
    kernel_model: JsonObject
    kernel_id: KernelId
    execution_state: KernelExecutionState


class _KernelModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: NonEmptyString


class _SessionModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: NonEmptyString
    kernel: _KernelModel


async def start_or_reuse_session(
    *,
    notebook: ResolvedNotebook,
    workspace: WorkspaceContext,
    fabric_api: FabricAPI,
    kernel_name_override: str | None = None,
) -> NotebookSession:
    """Returns the single active session for a notebook, creating one if needed.

    Session reuse is path-scoped at the notebook artifact level. If Fabric
    already reports multiple active sessions for the same notebook, the command
    fails as ambiguous instead of guessing which session should receive
    execution traffic.

    Args:
        notebook: Resolved local notebook whose artifact identity scopes the
            session.
        workspace: Workspace containing the notebook artifact.
        fabric_api: Fabric API client used for artifact lookup and session
            management.
        kernel_name_override: Optional kernel name to send in the session create
            payload instead of using notebook metadata or the default.

    Returns:
        The resolved remote session snapshot.

    Raises:
        NotebookSessionError: If session resolution is ambiguous or an upstream
            request fails.
    """
    artifact_id = await fabric_api.resolve_artifact_id(workspace.workspace_id, notebook.artifact.display_name)
    sessions, _context = await _list_sessions_for_artifact(
        workspace=workspace,
        artifact_id=artifact_id,
        artifact=notebook.artifact,
        fabric_api=fabric_api,
    )
    if len(sessions) > 1:
        raise NotebookSessionError(
            code="session_ambiguous",
            message=(
                f"Notebook '{notebook.source_path}' has multiple active sessions. "
                "Close them first with `fabric-notebook session close <notebook-path>`."
            ),
            details={"session_ids": [item.session_id for item in sessions]},
        )
    if sessions:
        return sessions[0]

    kernel_name = (
        kernel_name_override
        if isinstance(kernel_name_override, str) and kernel_name_override
        else _default_kernel_name(notebook)
    )
    payload: JsonObject = {
        "path": _canonical_notebook_path(notebook.artifact),
        "name": _canonical_notebook_name(notebook.artifact),
        "type": "notebook",
        "kernel": {"name": kernel_name},
    }
    response, token = await fabric_api.create_session(
        capacity_id=workspace.capacity_id,
        workspace_id=workspace.workspace_id,
        artifact_id=artifact_id,
        payload=payload,
    )
    if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
        raise _upstream_error(
            code="upstream_error",
            message=(
                f"Fabric session create failed for '{notebook.artifact.display_name}': "
                f"{response.status_code} {_response_detail(response)}"
            ),
            response=response,
        )
    session_model = _parse_single_session_or_error(
        response=response,
        code="upstream_error",
        context_message="Fabric session create response was invalid",
    )
    return _session_from_model(
        artifact_display_name=notebook.artifact.display_name,
        artifact_id=artifact_id,
        local_source_path=notebook.source_path,
        context=KernelContext(
            capacity_id=workspace.capacity_id,
            workspace_id=workspace.workspace_id,
            artifact_id=artifact_id,
            target_uri_host=token.target_uri_host,
            mwc_token=token.token,
        ),
        session_model=session_model,
    )


async def get_session_for_notebook(
    *,
    notebook: ResolvedNotebook,
    workspace: WorkspaceContext,
    fabric_api: FabricAPI,
) -> NotebookSession | None:
    """Returns the single active session for a notebook, if one exists.

    Raises:
        NotebookSessionError: If Fabric reports multiple active sessions for the
            same notebook.
    """
    artifact_id = await fabric_api.resolve_artifact_id(workspace.workspace_id, notebook.artifact.display_name)
    sessions, _ = await _list_sessions_for_artifact(
        workspace=workspace,
        artifact_id=artifact_id,
        artifact=notebook.artifact,
        fabric_api=fabric_api,
    )
    if len(sessions) > 1:
        raise NotebookSessionError(
            code="session_ambiguous",
            message=(
                f"Notebook '{notebook.source_path}' has multiple active sessions. "
                "Close them first with `fabric-notebook session close <notebook-path>`."
            ),
            details={"session_ids": [item.session_id for item in sessions]},
        )
    return sessions[0] if sessions else None


async def close_sessions_for_notebook(
    *,
    notebook: ResolvedNotebook,
    workspace: WorkspaceContext,
    fabric_api: FabricAPI,
) -> tuple[NotebookSession, ...]:
    """Closes every active session associated with the notebook artifact.

    Missing sessions during deletion are treated as already gone so `session
    close` remains idempotent across partially stale listings.
    """
    artifact_id = await fabric_api.resolve_artifact_id(workspace.workspace_id, notebook.artifact.display_name)
    sessions, _ = await _list_sessions_for_artifact(
        workspace=workspace,
        artifact_id=artifact_id,
        artifact=notebook.artifact,
        fabric_api=fabric_api,
    )
    for session in sessions:
        response, _ = await fabric_api.delete_session(context=session.context, session_id=session.session_id)
        if response.status_code == _HTTP_NOT_FOUND_STATUS:
            continue
        if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
            raise _upstream_error(
                code="upstream_error",
                message=(
                    f"Fabric session close failed for '{notebook.artifact.display_name}' "
                    f"(session_id={session.session_id}): {response.status_code} {_response_detail(response)}"
                ),
                response=response,
            )
    return tuple(sessions)


async def list_workspace_sessions(
    *,
    workspace_root: Path,
    workspace: WorkspaceContext,
    fabric_api: FabricAPI,
) -> tuple[NotebookSession, ...]:
    """Lists notebook sessions visible in the workspace and enriches them with local paths.

    Local paths are matched by display name from the current checkout when
    possible. Sessions for artifacts that cannot be resolved as notebooks are
    ignored.
    """
    artifacts = await fabric_api.list_artifacts(workspace.workspace_id)
    local_paths: dict[str, Path] = {}
    for artifact in build_artifact_index(workspace_root).artifacts:
        local_path = _preferred_relative_source_path(artifact)
        if local_path is not None and artifact.display_name not in local_paths:
            local_paths[artifact.display_name] = local_path

    sessions: list[NotebookSession] = []
    for artifact in artifacts:
        if artifact.get("type") not in {None, "Notebook"}:
            continue
        artifact_display_name = artifact.get("displayName")
        artifact_id = artifact.get("objectId") or artifact.get("id")
        if not isinstance(artifact_display_name, str) or not artifact_display_name:
            continue
        if not isinstance(artifact_id, str) or not artifact_id:
            continue
        try:
            listed, _ = await _list_sessions_for_artifact(
                workspace=workspace,
                artifact_id=ArtifactId(artifact_id),
                artifact=None,
                fabric_api=fabric_api,
                artifact_display_name=artifact_display_name,
                local_source_path=local_paths.get(artifact_display_name),
            )
        except ArtifactLookupError:
            continue
        sessions.extend(listed)
    return tuple(sessions)


async def _list_sessions_for_artifact(
    *,
    workspace: WorkspaceContext,
    artifact_id: ArtifactId,
    artifact: NotebookArtifact | None,
    fabric_api: FabricAPI,
    artifact_display_name: str | None = None,
    local_source_path: Path | None = None,
) -> tuple[list[NotebookSession], KernelContext]:
    """Lists active sessions for one artifact and returns the shared runtime context.

    The returned context captures the fresh MWC token and target runtime host
    associated with the listing request so later control calls can reuse that
    context immediately.
    """
    if artifact_display_name is not None:
        display_name = artifact_display_name
    elif artifact is not None:
        display_name = artifact.display_name
    else:
        raise NotebookSessionError(code="artifact_unresolved", message="Notebook display name is required")
    response, token = await fabric_api.list_sessions(
        capacity_id=workspace.capacity_id,
        workspace_id=workspace.workspace_id,
        artifact_id=artifact_id,
    )
    if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
        raise _upstream_error(
            code="upstream_error",
            message=f"Fabric session list failed for notebook '{display_name}': {response.status_code} {_response_detail(response)}",
            response=response,
        )
    context = KernelContext(
        capacity_id=workspace.capacity_id,
        workspace_id=workspace.workspace_id,
        artifact_id=artifact_id,
        target_uri_host=token.target_uri_host,
        mwc_token=token.token,
    )
    source_path = local_source_path
    if source_path is None and artifact is not None:
        source_path = preferred_source_path(artifact)
    sessions = [
        _session_from_model(
            artifact_display_name=display_name,
            artifact_id=artifact_id,
            local_source_path=source_path,
            context=context,
            session_model=session_model,
        )
        for session_model in _parse_sessions_or_error(
            response=response,
            code="upstream_error",
            context_message=f"Fabric session list response was invalid for '{display_name}'",
        )
    ]
    return sessions, context


def _session_from_model(
    *,
    artifact_display_name: str,
    artifact_id: ArtifactId,
    local_source_path: Path | None,
    context: KernelContext,
    session_model: ParsedSessionModel,
) -> NotebookSession:
    """Builds the public session record from a parsed upstream session model."""
    return NotebookSession(
        artifact_display_name=artifact_display_name,
        artifact_id=artifact_id,
        local_source_path=local_source_path,
        context=context,
        session_id=session_model.session_id,
        session_model=session_model.raw_model,
        kernel_id=session_model.kernel_id,
        kernel_model=session_model.kernel_model,
        execution_state=session_model.execution_state,
    )


def _parse_single_session_or_error(
    *,
    response: httpx.Response,
    code: str,
    context_message: str,
) -> ParsedSessionModel:
    """Parses a response that must contain exactly one session object."""
    sessions = _parse_sessions_or_error(
        response=response,
        code=code,
        context_message=context_message,
        allow_array=False,
    )
    if len(sessions) != 1:
        raise NotebookSessionError(code=code, message=f"{context_message}: expected single session object")
    return sessions[0]


def _parse_sessions_or_error(
    *,
    response: httpx.Response,
    code: str,
    context_message: str,
    allow_array: bool = True,
) -> list[ParsedSessionModel]:
    """Parses Fabric session payloads and rewrites validation failures as session errors."""
    try:
        payload: object = response.json()
    except ValueError as exc:
        raise NotebookSessionError(code=code, message=f"{context_message}: response was not valid JSON") from exc

    values: list[object]
    if is_json_array(payload):
        if not allow_array:
            raise NotebookSessionError(code=code, message=f"{context_message}: expected JSON object")
        values = list(payload)
    elif is_json_object(payload):
        if allow_array:
            maybe_value = payload.get("value")
            values = list(maybe_value) if is_json_array(maybe_value) else [payload]
        else:
            values = [payload]
    else:
        raise NotebookSessionError(code=code, message=f"{context_message}: expected JSON object or array")

    parsed_models: list[ParsedSessionModel] = []
    for value in values:
        if not is_json_object(value):
            continue
        normalized = normalize_model_timestamps(value)
        if not is_json_object(normalized):
            raise NotebookSessionError(code=code, message=f"{context_message}: normalized session was not an object")
        try:
            parsed = _SessionModel.model_validate(normalized)
        except ValidationError as exc:
            raise NotebookSessionError(code=code, message=f"{context_message}: {exc}") from exc
        kernel_model = normalized.get("kernel")
        assert is_json_object(kernel_model)
        parsed_models.append(
            ParsedSessionModel(
                raw_model=normalized,
                session_id=SessionId(parsed.id),
                kernel_model=kernel_model,
                kernel_id=KernelId(parsed.kernel.id),
                execution_state=parse_kernel_execution_state(kernel_model.get("execution_state")),
            )
        )
    return parsed_models


def _default_kernel_name(notebook: ResolvedNotebook) -> str:
    """Prefers the notebook kernelspec name and falls back to Fabric's default PySpark kernel."""
    metadata = notebook.notebook.get("metadata")
    if is_json_object(metadata):
        kernelspec = metadata.get("kernelspec")
        if is_json_object(kernelspec):
            name = kernelspec.get("name")
            if isinstance(name, str) and name:
                return name
    return _DEFAULT_KERNEL_NAME


def _canonical_notebook_name(artifact: NotebookArtifact) -> str:
    """Returns the canonical notebook filename expected by the Fabric session API."""
    return f"{artifact.display_name}.ipynb"


def _canonical_notebook_path(artifact: NotebookArtifact) -> str:
    """Returns the canonical POSIX notebook path sent in session create requests."""
    return PurePosixPath(_canonical_notebook_name(artifact)).as_posix()


def _preferred_relative_source_path(artifact: NotebookArtifact) -> Path | None:
    """Returns the preferred local source path relative to the workspace root."""
    if artifact.relative_dir is None:
        return None
    source_path = preferred_source_path(artifact)
    if source_path is None:
        return None
    return Path(artifact.relative_dir) / source_path.name


def _response_detail(response: httpx.Response) -> str:
    """Returns a response body preview suitable for user-facing session errors."""
    detail = response.text
    return detail or "<empty body>"


def _upstream_error(*, code: str, message: str, response: httpx.Response) -> NotebookSessionError:
    """Builds a `NotebookSessionError` with preserved HTTP response context."""
    return NotebookSessionError(
        code=code,
        message=message,
        details={"status_code": response.status_code, "body": _response_detail(response)},
    )


__all__ = [
    "NotebookSession",
    "NotebookSessionError",
    "close_sessions_for_notebook",
    "get_session_for_notebook",
    "list_workspace_sessions",
    "start_or_reuse_session",
]
