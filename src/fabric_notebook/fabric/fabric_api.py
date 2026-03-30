"""Fabric metadata, token-exchange, and runtime websocket client primitives."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .fabric_http import preview_json_for_log, redact_headers, request_with_logging
from .json_types import JsonObject, is_json_array, is_json_object
from .state import (
    ArtifactId,
    CapacityId,
    KernelContext,
    KernelId,
    SessionId,
    WorkspaceContext,
    WorkspaceId,
)

if TYPE_CHECKING:
    import aiohttp
    import httpx

    from fabric_notebook.auth.environment import AuthProfile

logger = logging.getLogger(__name__)

_HTTP_BAD_REQUEST_STATUS = 400
_ERROR_DETAIL_MAX_LEN = 256


class FabricAPIError(RuntimeError):
    """Base error for metadata/runtime communication failures."""


class WorkspaceResolutionError(FabricAPIError):
    """Raised when workspace lookup by name fails."""


class ArtifactLookupError(FabricAPIError):
    """Raised when notebook artifact lookup fails."""


class TokenExchangeError(FabricAPIError):
    """Raised when MWC token exchange fails."""


@dataclass(frozen=True, slots=True)
class MwcToken:
    """Runtime token bundle returned by Fabric's `generatemwctoken` exchange.

    Attributes:
        token: Short-lived token used for notebook runtime REST and websocket
            authorization.
        target_uri_host: Runtime host chosen by Fabric for the target notebook
            artifact. REST and websocket calls must use this host instead of the
            metadata endpoint.
    """

    token: str
    target_uri_host: str


type NonEmptyString = Annotated[str, StringConstraints(min_length=1)]


class _WorkspaceModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: NonEmptyString
    capacity_id: NonEmptyString = Field(validation_alias=AliasChoices("capacityObjectId", "capacityId"))


class _ArtifactModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    display_name: NonEmptyString = Field(validation_alias=AliasChoices("displayName", "display_name"))
    artifact_type: str | None = Field(default=None, validation_alias=AliasChoices("type", "artifact_type"))
    artifact_id: NonEmptyString = Field(validation_alias=AliasChoices("objectId", "id", "artifact_id"))


class _MwcTokenModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    token: NonEmptyString = Field(validation_alias=AliasChoices("Token", "token"))
    target_uri_host: NonEmptyString = Field(validation_alias=AliasChoices("TargetUriHost", "target_uri_host"))


class FabricAPI:
    """Thin client for Fabric notebook metadata, runtime, and websocket APIs.

    The class preserves the upstream auth split used by Fabric itself: AAD
    bearer tokens for metadata and MWC token exchange, followed by per-request
    `MwcToken` authorization against the artifact runtime host.
    """

    def __init__(
        self,
        *,
        aad_token: str,
        auth_profile: AuthProfile,
        http_client: httpx.AsyncClient,
        ws_client: aiohttp.ClientSession,
        shared_backend_host: str | None = None,
    ) -> None:
        """Initializes the Fabric API client with shared HTTP and websocket sessions."""
        self._aad_token = aad_token
        self._auth_profile = auth_profile
        self._http_client = http_client
        self._ws_client = ws_client
        self._cached_shared_backend_host = shared_backend_host.rstrip("/") if shared_backend_host else None

    @property
    def ws_client(self) -> aiohttp.ClientSession:
        """Returns the websocket session used for kernel channel connections."""
        return self._ws_client

    async def shared_backend_host(self) -> str:
        """Returns the tenant-specific shared backend host used for metadata requests."""
        return await self._get_shared_backend_host()

    async def _get_shared_backend_host(self) -> str:
        if self._cached_shared_backend_host is None:
            self._cached_shared_backend_host = await self._resolve_shared_backend_host()
        return self._cached_shared_backend_host

    async def list_workspaces(self) -> list[JsonObject]:
        """Fetches the raw workspace list visible to the authenticated user."""
        shared_backend_host = await self._get_shared_backend_host()
        response = await request_with_logging(
            self._http_client,
            method="GET",
            url=f"{shared_backend_host}/metadata/v201606/workspaces/",
            headers=self._aad_headers,
        )
        if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
            _raise_http_error("workspace list request failed", response, error_type=FabricAPIError)
        return _as_list_payload(_response_json(response))

    async def resolve_workspace_by_name(self, workspace_name: str) -> WorkspaceContext:
        """Resolves one workspace name to the identifiers needed for runtime calls.

        Args:
            workspace_name: Display name of the target workspace.

        Returns:
            A normalized workspace context containing workspace and capacity IDs.

        Raises:
            WorkspaceResolutionError: If no workspace matches, multiple
                workspaces match, or the upstream payload is malformed.
        """
        workspaces = await self.list_workspaces()
        matches = [workspace for workspace in workspaces if workspace.get("name") == workspace_name]

        if not matches:
            raise WorkspaceResolutionError(f"Workspace '{workspace_name}' was not found")
        if len(matches) > 1:
            raise WorkspaceResolutionError(f"Workspace '{workspace_name}' is ambiguous")

        try:
            workspace = _WorkspaceModel.model_validate(matches[0])
        except ValidationError as exc:
            raise WorkspaceResolutionError(f"Workspace '{workspace_name}' response was invalid: {exc}") from exc

        return WorkspaceContext(
            workspace_id=WorkspaceId(workspace.id),
            workspace_name=workspace_name,
            capacity_id=CapacityId(workspace.capacity_id),
        )

    async def list_artifacts(self, workspace_id: WorkspaceId) -> list[JsonObject]:
        """Fetches the raw artifact list for a workspace."""
        shared_backend_host = await self._get_shared_backend_host()
        response = await request_with_logging(
            self._http_client,
            method="GET",
            url=f"{shared_backend_host}/metadata/workspaces/{workspace_id}/artifacts",
            headers=self._aad_headers,
        )
        if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
            _raise_http_error("artifact list request failed", response, error_type=FabricAPIError)
        return _as_list_payload(_response_json(response))

    async def resolve_artifact_id(self, workspace_id: WorkspaceId, display_name: str) -> ArtifactId:
        """Resolves a notebook display name to its artifact ID.

        Only notebook artifacts are considered; other artifact types with the
        same display name are ignored.

        Args:
            workspace_id: Workspace containing the notebook artifact.
            display_name: Notebook display name shown in Fabric.

        Returns:
            The artifact ID for the matching notebook.

        Raises:
            ArtifactLookupError: If the artifact is missing, ambiguous, or the
                upstream response shape is invalid.
        """
        artifacts = await self.list_artifacts(workspace_id)
        matches = [
            artifact
            for artifact in artifacts
            if artifact.get("displayName") == display_name and (artifact.get("type") in {None, "Notebook"})
        ]

        if not matches:
            raise ArtifactLookupError(f"Notebook artifact '{display_name}' was not found in workspace {workspace_id}")
        if len(matches) > 1:
            raise ArtifactLookupError(f"Notebook artifact '{display_name}' is ambiguous in workspace {workspace_id}")
        try:
            artifact = _ArtifactModel.model_validate(matches[0])
        except ValidationError as exc:
            raise ArtifactLookupError(f"Notebook artifact '{display_name}' response was invalid: {exc}") from exc
        return ArtifactId(artifact.artifact_id)

    async def generate_mwc_token(
        self,
        *,
        capacity_id: CapacityId,
        workspace_id: WorkspaceId,
        artifact_id: ArtifactId,
    ) -> MwcToken:
        """Exchanges the AAD token for a runtime-scoped MWC token.

        Args:
            capacity_id: Capacity containing the target notebook runtime.
            workspace_id: Workspace containing the notebook artifact.
            artifact_id: Artifact whose runtime access is being requested.

        Returns:
            The runtime token and target host selected by Fabric.

        Raises:
            TokenExchangeError: If the exchange fails or the response payload is
                missing the expected token fields.
        """
        request_payload: JsonObject = {
            "capacityObjectId": str(capacity_id),
            "workspaceObjectId": str(workspace_id),
            "workloadType": "Notebook",
            "artifactObjectIds": [str(artifact_id)],
        }
        response = await request_with_logging(
            self._http_client,
            method="POST",
            url=f"{await self._get_shared_backend_host()}/metadata/v201606/generatemwctoken",
            headers=self._aad_headers,
            json_body=request_payload,
        )
        if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
            _raise_http_error(
                "MWC token exchange failed",
                response,
                error_type=TokenExchangeError,
            )

        payload = _response_json(response)
        try:
            parsed = _MwcTokenModel.model_validate(payload)
        except ValidationError as exc:
            raise TokenExchangeError(f"MWC token response was invalid: {exc}") from exc
        return MwcToken(
            token=parsed.token,
            target_uri_host=parsed.target_uri_host,
        )

    async def create_session(
        self,
        *,
        capacity_id: CapacityId,
        workspace_id: WorkspaceId,
        artifact_id: ArtifactId,
        payload: JsonObject,
    ) -> tuple[httpx.Response, MwcToken]:
        """Creates a notebook session using the Fabric runtime REST API.

        The cache-busting `_` query parameter matches upstream request shape
        observed from the Fabric client.
        """
        timestamp = int(time.time() * 1000)
        return await self._runtime_request(
            capacity_id=capacity_id,
            workspace_id=workspace_id,
            artifact_id=artifact_id,
            method="POST",
            path="/api/sessions",
            params={"_": f"a365_{timestamp}"},
            json_body=payload,
            include_json_content_type=True,
        )

    async def list_sessions(
        self,
        *,
        capacity_id: CapacityId,
        workspace_id: WorkspaceId,
        artifact_id: ArtifactId,
    ) -> tuple[httpx.Response, MwcToken]:
        """Lists runtime sessions for the notebook artifact."""
        return await self._runtime_request(
            capacity_id=capacity_id,
            workspace_id=workspace_id,
            artifact_id=artifact_id,
            method="GET",
            path="/api/sessions",
        )

    async def delete_session(
        self,
        *,
        context: KernelContext,
        session_id: SessionId,
    ) -> tuple[httpx.Response, MwcToken]:
        """Deletes one runtime session identified by session ID."""
        return await self._runtime_request(
            capacity_id=context.capacity_id,
            workspace_id=context.workspace_id,
            artifact_id=context.artifact_id,
            method="DELETE",
            path=f"/api/sessions/{session_id}",
        )

    async def restart_kernel(
        self,
        *,
        context: KernelContext,
        kernel_id: KernelId,
        query_string: str = "",
    ) -> tuple[httpx.Response, MwcToken]:
        """Requests a kernel restart while preserving any caller-supplied query string."""
        return await self._kernel_action(
            context=context,
            kernel_id=kernel_id,
            action="restart",
            query_string=query_string,
        )

    async def interrupt_kernel(
        self,
        *,
        context: KernelContext,
        kernel_id: KernelId,
        query_string: str = "",
    ) -> tuple[httpx.Response, MwcToken]:
        """Requests a kernel interrupt while preserving any caller-supplied query string."""
        return await self._kernel_action(
            context=context,
            kernel_id=kernel_id,
            action="interrupt",
            query_string=query_string,
        )

    async def _kernel_action(
        self,
        *,
        context: KernelContext,
        kernel_id: KernelId,
        action: str,
        query_string: str,
    ) -> tuple[httpx.Response, MwcToken]:
        """Sends a kernel control action to the artifact runtime endpoint."""
        return await self._runtime_request(
            capacity_id=context.capacity_id,
            workspace_id=context.workspace_id,
            artifact_id=context.artifact_id,
            method="POST",
            path=f"/api/kernels/{kernel_id}/{action}",
            query_string=query_string,
        )

    async def _runtime_request(
        self,
        *,
        capacity_id: CapacityId,
        workspace_id: WorkspaceId,
        artifact_id: ArtifactId,
        method: str,
        path: str,
        query_string: str = "",
        params: dict[str, str] | None = None,
        json_body: JsonObject | None = None,
        include_json_content_type: bool = False,
    ) -> tuple[httpx.Response, MwcToken]:
        """Sends one authenticated runtime REST request.

        Each runtime request performs its own MWC token exchange so the caller
        always uses a fresh token and the target host selected for that
        artifact.
        """
        mwc_token = await self.generate_mwc_token(
            capacity_id=capacity_id,
            workspace_id=workspace_id,
            artifact_id=artifact_id,
        )
        endpoint = _notebook_service_path(capacity_id, workspace_id, artifact_id)
        url = f"https://{mwc_token.target_uri_host}{endpoint}{path}"
        if query_string:
            url = f"{url}?{query_string}"

        headers = {"Authorization": f"MwcToken {mwc_token.token}"}
        if include_json_content_type:
            headers["Content-Type"] = "application/json"

        response = await request_with_logging(
            self._http_client,
            method=method,
            url=url,
            headers=headers,
            params=params,
            json_body=json_body,
        )
        return response, mwc_token

    @property
    def _aad_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._aad_token}",
            "Content-Type": "application/json",
        }

    async def _resolve_shared_backend_host(self) -> str:
        """Bootstraps the shared backend hostname for the configured environment."""
        url = f"{self._auth_profile.global_service_endpoint}/spglobalservice/GetOrInsertClusterUrisByTenantLocation"
        response = await request_with_logging(
            self._http_client,
            method="PUT",
            url=url,
            headers={
                "Authorization": f"Bearer {self._aad_token}",
                "Content-Length": "0",
            },
            content=b"",
        )
        if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
            _raise_http_error("shared backend host bootstrap failed", response, error_type=FabricAPIError)

        payload = _response_json(response)
        fixed_cluster_uri = payload.get("FixedClusterUri")
        if not isinstance(fixed_cluster_uri, str) or not fixed_cluster_uri:
            raise FabricAPIError("shared backend bootstrap response missing FixedClusterUri")
        return fixed_cluster_uri.rstrip("/")


def _notebook_service_path(capacity_id: CapacityId, workspace_id: WorkspaceId, artifact_id: ArtifactId) -> str:
    return (
        f"/webapi/capacities/{capacity_id}/workloads/Notebook/Data/Direct/api/"
        f"workspaces/{workspace_id}/artifacts/{artifact_id}/jupyterApi/versions/1"
    )


def _as_list_payload(payload: JsonObject) -> list[JsonObject]:
    """Normalizes Fabric list responses to object lists.

    Fabric endpoints typically return `{"value": [...]}`, but some tests and
    helpers operate on already-normalized payloads. Non-object list items are
    ignored because downstream callers expect JSON objects.
    """
    value = payload.get("value")
    if is_json_array(value):
        return [item for item in value if is_json_object(item)]
    return []


def _response_json(response: httpx.Response) -> JsonObject:
    """Normalizes JSON responses into an object payload.

    Scalar and array payloads are wrapped in `{"value": ...}` so the rest of
    the client can consume one shape when dealing with inconsistent upstream
    response bodies.
    """
    try:
        payload: object = response.json()
    except ValueError as exc:
        raise FabricAPIError("Upstream response was not JSON") from exc

    if is_json_object(payload):
        return payload
    if is_json_array(payload):
        return {"value": payload}
    if isinstance(payload, (str, int, float, bool)) or payload is None:
        return {"value": payload}
    raise FabricAPIError("Upstream response JSON payload has unsupported shape")


def _raise_http_error(
    message: str,
    response: httpx.Response,
    *,
    error_type: type[FabricAPIError],
) -> None:
    """Raises a typed API error with a truncated upstream response preview."""
    detail = response.text
    if len(detail) > _ERROR_DETAIL_MAX_LEN:
        detail = detail[: _ERROR_DETAIL_MAX_LEN - 3] + "..."
    if detail:
        raise error_type(f"{message}: {response.status_code} {detail}")
    raise error_type(f"{message}: {response.status_code}")


__all__ = [
    "ArtifactLookupError",
    "FabricAPI",
    "FabricAPIError",
    "MwcToken",
    "TokenExchangeError",
    "WorkspaceResolutionError",
    "preview_json_for_log",
    "redact_headers",
]
