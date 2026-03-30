import json
import re

import httpx
import pytest
import respx
from aiohttp import ClientSession

from fabric_notebook.auth.environment import resolve_auth_profile
from fabric_notebook.fabric.fabric_api import (
    FabricAPI,
    preview_json_for_log,
    redact_headers,
)
from fabric_notebook.fabric.fabric_http import preview_bytes_for_log
from fabric_notebook.fabric.state import (
    ArtifactId,
    CapacityId,
    KernelContext,
    KernelId,
    WorkspaceId,
)


def _workspace_id() -> WorkspaceId:
    return WorkspaceId("workspace-1")


def _capacity_id() -> CapacityId:
    return CapacityId("capacity-1")


def _artifact_id() -> ArtifactId:
    return ArtifactId("artifact-1")


def _kernel_id() -> KernelId:
    return KernelId("kernel-1")


def _kernel_context(*, target_uri_host: str = "target.host", mwc_token: str = "mwc-token") -> KernelContext:
    return KernelContext(
        capacity_id=CapacityId("capacity-1"),
        workspace_id=WorkspaceId("workspace-1"),
        artifact_id=ArtifactId("artifact-1"),
        target_uri_host=target_uri_host,
        mwc_token=mwc_token,
    )


@pytest.mark.asyncio
@respx.mock
async def test_shared_backend_bootstrap_request_shape() -> None:
    captured_request: httpx.Request | None = None

    def handle_request(request: httpx.Request) -> httpx.Response:
        nonlocal captured_request
        captured_request = request
        return httpx.Response(
            200,
            json={"FixedClusterUri": "https://wabi-west-europe-redirect.analysis.windows.net/"},
        )

    respx.put("https://api.powerbi.com/spglobalservice/GetOrInsertClusterUrisByTenantLocation").mock(
        side_effect=handle_request
    )
    respx.get("https://wabi-west-europe-redirect.analysis.windows.net/metadata/v201606/workspaces/").mock(
        return_value=httpx.Response(200, json=[])
    )

    async with httpx.AsyncClient() as http_client, ClientSession() as ws_client:
        api = FabricAPI(
            aad_token="aad-token",
            auth_profile=resolve_auth_profile("GLOBAL"),
            http_client=http_client,
            ws_client=ws_client,
        )
        host = await api.shared_backend_host()

    assert host == "https://wabi-west-europe-redirect.analysis.windows.net"
    if captured_request is None:
        raise RuntimeError("Expected shared backend request to be captured")
    request = captured_request
    assert request.headers["Authorization"] == "Bearer aad-token"
    assert request.headers["Content-Length"] == "0"
    assert request.content == b""


@pytest.mark.asyncio
@respx.mock
async def test_resolve_workspace_by_name() -> None:
    respx.get("https://shared.host/metadata/v201606/workspaces/").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": "workspace-1",
                    "name": "Target Workspace",
                    "capacityObjectId": "capacity-1",
                }
            ],
        )
    )

    async with httpx.AsyncClient() as http_client, ClientSession() as ws_client:
        api = FabricAPI(
            aad_token="aad-token",
            auth_profile=resolve_auth_profile("GLOBAL"),
            http_client=http_client,
            ws_client=ws_client,
            shared_backend_host="https://shared.host",
        )
        workspace = await api.resolve_workspace_by_name("Target Workspace")

    assert workspace.workspace_id == "workspace-1"
    assert workspace.capacity_id == "capacity-1"


@pytest.mark.asyncio
@respx.mock
async def test_resolve_artifact_id() -> None:
    respx.get("https://shared.host/metadata/workspaces/workspace-1/artifacts").mock(
        return_value=httpx.Response(
            200,
            json=[{"id": "artifact-1", "displayName": "Notebook A", "type": "Notebook"}],
        )
    )

    async with httpx.AsyncClient() as http_client, ClientSession() as ws_client:
        api = FabricAPI(
            aad_token="aad-token",
            auth_profile=resolve_auth_profile("GLOBAL"),
            http_client=http_client,
            ws_client=ws_client,
            shared_backend_host="https://shared.host",
        )
        artifact_id = await api.resolve_artifact_id(_workspace_id(), "Notebook A")

    assert artifact_id == "artifact-1"


@pytest.mark.asyncio
@respx.mock
async def test_generate_mwc_token_body_shape() -> None:
    captured_request: httpx.Request | None = None

    def handle_request(request: httpx.Request) -> httpx.Response:
        nonlocal captured_request
        captured_request = request
        return httpx.Response(200, json={"Token": "mwc", "TargetUriHost": "target.host"})

    respx.post("https://shared.host/metadata/v201606/generatemwctoken").mock(side_effect=handle_request)

    async with httpx.AsyncClient() as http_client, ClientSession() as ws_client:
        api = FabricAPI(
            aad_token="aad-token",
            auth_profile=resolve_auth_profile("GLOBAL"),
            http_client=http_client,
            ws_client=ws_client,
            shared_backend_host="https://shared.host",
        )
        token = await api.generate_mwc_token(
            capacity_id=_capacity_id(),
            workspace_id=_workspace_id(),
            artifact_id=_artifact_id(),
        )

    assert token.token == "mwc"
    assert token.target_uri_host == "target.host"

    if captured_request is None:
        raise RuntimeError("Expected token request to be captured")
    request = captured_request
    assert request.headers["Authorization"] == "Bearer aad-token"
    assert json.loads(request.content.decode("utf-8")) == {
        "capacityObjectId": "capacity-1",
        "workspaceObjectId": "workspace-1",
        "workloadType": "Notebook",
        "artifactObjectIds": ["artifact-1"],
    }


@pytest.mark.asyncio
@respx.mock
async def test_create_session_request_headers() -> None:
    respx.post("https://shared.host/metadata/v201606/generatemwctoken").mock(
        return_value=httpx.Response(
            200,
            json={"Token": "mwc-token", "TargetUriHost": "target.host"},
        )
    )
    captured_request: httpx.Request | None = None

    def handle_session_request(request: httpx.Request) -> httpx.Response:
        nonlocal captured_request
        captured_request = request
        return httpx.Response(201, json={"id": "session-1", "kernel": {"id": "kernel-1"}})

    respx.post(
        re.compile(
            r"https://target\.host/webapi/capacities/capacity-1/workloads/Notebook/"
            r"Data/Direct/api/workspaces/workspace-1/artifacts/artifact-1/"
            r"jupyterApi/versions/1/api/sessions"
        )
    ).mock(side_effect=handle_session_request)

    async with httpx.AsyncClient() as http_client, ClientSession() as ws_client:
        api = FabricAPI(
            aad_token="aad-token",
            auth_profile=resolve_auth_profile("GLOBAL"),
            http_client=http_client,
            ws_client=ws_client,
            shared_backend_host="https://shared.host",
        )
        response, _ = await api.create_session(
            capacity_id=_capacity_id(),
            workspace_id=_workspace_id(),
            artifact_id=_artifact_id(),
            payload={"path": "Notebook A.ipynb"},
        )

    assert response.status_code == 201

    if captured_request is None:
        raise RuntimeError("Expected session create request to be captured")
    request = captured_request
    assert request.headers["Authorization"] == "MwcToken mwc-token"
    assert request.headers["Content-Type"].startswith("application/json")
    assert request.url.params.get("_", "").startswith("a365_")
    assert json.loads(request.content.decode("utf-8")) == {"path": "Notebook A.ipynb"}


@pytest.mark.asyncio
@respx.mock
async def test_list_sessions_request_headers() -> None:
    respx.post("https://shared.host/metadata/v201606/generatemwctoken").mock(
        return_value=httpx.Response(
            200,
            json={"Token": "mwc-token", "TargetUriHost": "target.host"},
        )
    )
    captured_request: httpx.Request | None = None

    def handle_list_request(request: httpx.Request) -> httpx.Response:
        nonlocal captured_request
        captured_request = request
        return httpx.Response(200, json=[{"id": "session-1", "kernel": {"id": "kernel-1"}}])

    respx.get(
        "https://target.host/webapi/capacities/capacity-1/workloads/Notebook/"
        "Data/Direct/api/workspaces/workspace-1/artifacts/artifact-1/"
        "jupyterApi/versions/1/api/sessions"
    ).mock(side_effect=handle_list_request)

    async with httpx.AsyncClient() as http_client, ClientSession() as ws_client:
        api = FabricAPI(
            aad_token="aad-token",
            auth_profile=resolve_auth_profile("GLOBAL"),
            http_client=http_client,
            ws_client=ws_client,
            shared_backend_host="https://shared.host",
        )
        response, _ = await api.list_sessions(
            capacity_id=_capacity_id(),
            workspace_id=_workspace_id(),
            artifact_id=_artifact_id(),
        )

    assert response.status_code == 200
    if captured_request is None:
        raise RuntimeError("Expected session list request to be captured")
    assert captured_request.headers["Authorization"] == "MwcToken mwc-token"


@pytest.mark.asyncio
@respx.mock
async def test_restart_kernel_forwards_query_string() -> None:
    respx.post("https://shared.host/metadata/v201606/generatemwctoken").mock(
        return_value=httpx.Response(
            200,
            json={"Token": "mwc-token", "TargetUriHost": "target.host"},
        )
    )
    restart_route = respx.post(
        "https://target.host/webapi/capacities/capacity-1/workloads/Notebook/"
        "Data/Direct/api/workspaces/workspace-1/artifacts/artifact-1/"
        "jupyterApi/versions/1/api/kernels/kernel-1/restart?1772193013929"
    ).mock(return_value=httpx.Response(200, json={"status": "ok"}))

    async with httpx.AsyncClient() as http_client, ClientSession() as ws_client:
        api = FabricAPI(
            aad_token="aad-token",
            auth_profile=resolve_auth_profile("GLOBAL"),
            http_client=http_client,
            ws_client=ws_client,
            shared_backend_host="https://shared.host",
        )
        response, _ = await api.restart_kernel(
            context=_kernel_context(mwc_token="cached-token"),
            kernel_id=_kernel_id(),
            query_string="1772193013929",
        )

    assert response.status_code == 200
    assert restart_route.called


def test_redact_headers_masks_authorization() -> None:
    redacted = redact_headers({
        "Authorization": "Bearer secret-token",
        "Content-Type": "application/json",
    })
    assert redacted == {
        "Authorization": "<redacted>",
        "Content-Type": "application/json",
    }


def test_preview_json_for_log_masks_sensitive_keys() -> None:
    preview = preview_json_for_log({
        "Token": "super-secret-token",
        "nested": {"client_secret": "abc123"},
        "safe": "value",
    })
    assert "super-secret-token" not in preview
    assert "abc123" not in preview
    assert '"Token": "<redacted>"' in preview
    assert '"client_secret": "<redacted>"' in preview


def test_preview_bytes_for_log_parses_and_masks_json() -> None:
    preview = preview_bytes_for_log(
        b'{"token":"super-secret-token","safe":"value"}',
        content_type="application/json",
        max_chars=None,
    )

    assert "super-secret-token" not in preview
    assert '"token": "<redacted>"' in preview
    assert '"safe": "value"' in preview
