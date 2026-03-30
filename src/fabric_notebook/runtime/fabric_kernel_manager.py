"""Jupyter client and kernel-manager adapters for Fabric notebook sessions."""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import replace
from datetime import datetime
from queue import Empty
from typing import TYPE_CHECKING, Any, Self, cast, override

import aiohttp
from jupyter_client.asynchronous.client import AsyncKernelClient
from jupyter_core.utils import ensure_async
from jupyter_server.gateway.managers import GatewayKernelManager
from traitlets import DottedObjectName, Type

from fabric_notebook.fabric.json_types import is_json_object
from fabric_notebook.fabric.state import (
    ArtifactId,
    CapacityId,
    KernelContext,
    KernelId,
    SessionId,
    WorkspaceContext,
    WorkspaceId,
)
from fabric_notebook.runtime.session_manager import NotebookSession, start_or_reuse_session
from fabric_notebook.runtime.ws_normalization import (
    normalize_client_ws_message,
    normalize_upstream_ws_message,
    with_required_session_id,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fabric_notebook.fabric.fabric_api import FabricAPI
    from fabric_notebook.notebooks import ResolvedNotebook

_DEFAULT_JUPYTER_WS_PROTOCOL = "v1.kernel.websocket.jupyter.org"
_HTTP_BAD_REQUEST_STATUS = 400
_KERNEL_READY_TIMEOUT_SECONDS = 60.0
_EXECUTION_READY_TIMEOUT_SECONDS = 180.0
_SHELL_REPLY_TIMEOUT_SECONDS = 30.0
_STARTUP_STATUS_INTERVAL_SECONDS = 10.0


def _dedupe_protocols(protocols: list[str]) -> list[str]:
    """Preserves protocol order while removing duplicate websocket subprotocols."""
    ordered: list[str] = []
    seen: set[str] = set()
    for protocol in protocols:
        if protocol in seen:
            continue
        seen.add(protocol)
        ordered.append(protocol)
    return ordered


class FabricAsyncChannel:
    """Small async channel adapter over the single Fabric websocket stream.

    Fabric exposes all Jupyter traffic over one websocket. This adapter gives
    `jupyter_client` the queue-based channel interface it expects per channel
    name without creating separate socket connections.
    """

    def __init__(
        self,
        *,
        channel_name: str,
        send_message: Any,
        log: Any,
    ) -> None:
        self.channel_name = channel_name
        self._send_message = send_message
        self.log = log
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._running = False

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False
        self._drain_queue()

    def is_alive(self) -> bool:
        return self._running

    def send(self, msg: dict[str, Any]) -> None:
        self.log.debug(
            "Sending message on channel: %s, msg_id: %s, msg_type: %s",
            self.channel_name,
            msg.get("msg_id"),
            msg.get("msg_type"),
        )
        self._send_message(msg)

    async def get_msg(self, timeout: float | None = None) -> dict[str, Any]:  # noqa: ASYNC109
        if timeout is None:
            return await self._queue.get()
        try:
            return await asyncio.wait_for(self._queue.get(), timeout)
        except TimeoutError as exc:
            raise Empty from exc

    async def get_msgs(self) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        while True:
            try:
                messages.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                return messages

    async def msg_ready(self) -> bool:
        return not self._queue.empty()

    def queue_message(self, msg: dict[str, Any]) -> None:
        if self._running:
            self._queue.put_nowait(msg)

    def _drain_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                return


class FabricHBChannel:
    """Minimal heartbeat channel shim for clients that expect heartbeat state."""

    def __init__(self) -> None:
        self._running = False

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False

    def is_alive(self) -> bool:
        return self._running

    def is_beating(self) -> bool:
        return self._running


class FabricKernelClient(AsyncKernelClient):
    """Async Jupyter kernel client backed by a single aiohttp websocket."""

    def __init__(
        self,
        kernel_id: KernelId,
        *,
        kernel_context: KernelContext,
        session_id: SessionId,
        ws_client: aiohttp.ClientSession,
        **kwargs: object,
    ) -> None:
        """Initializes a Fabric-backed async kernel client for one session kernel."""
        super().__init__(**kwargs)
        self.kernel_id = kernel_id
        self._kernel_context = kernel_context
        self._session_id = session_id
        self._ws_client = ws_client
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._pending_send_tasks: set[asyncio.Task[None]] = set()
        self._channels_stopped = False
        self._shell_channel: FabricAsyncChannel | None = None
        self._iopub_channel: FabricAsyncChannel | None = None
        self._stdin_channel: FabricAsyncChannel | None = None
        self._control_channel: FabricAsyncChannel | None = None
        self._hb_channel: FabricHBChannel | None = None

    async def __aenter__(self) -> Self:
        """Opens websocket channels for this Fabric kernel client."""
        await ensure_async(self.start_channels())
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        """Closes websocket channels for this Fabric kernel client."""
        del exc_type, exc, tb
        await ensure_async(self.stop_channels())

    @override
    async def start_channels(  # pyright: ignore[reportIncompatibleMethodOverride]
        self,
        shell: bool = True,
        iopub: bool = True,
        stdin: bool = True,
        hb: bool = True,
        control: bool = True,
    ) -> None:
        """Opens one Fabric websocket and exposes it as the standard Jupyter channels.

        Fabric expects the session ID in the query string and the MWC token in
        the websocket subprotocol list, so channel startup has to assemble a
        Fabric-specific connection shape before the generic Jupyter client can
        operate.
        """
        self._channels_stopped = False
        query_string = with_required_session_id("", self._session_id)
        endpoint = _notebook_service_path(
            self._kernel_context.capacity_id,
            self._kernel_context.workspace_id,
            self._kernel_context.artifact_id,
        )
        ws_url = f"{_ws_base_url(self._kernel_context.target_uri_host)}{endpoint}/api/kernels/{self.kernel_id}/channels"
        if query_string:
            ws_url = f"{ws_url}?{query_string}"
        protocols = _dedupe_protocols([
            "synapse",
            f"MwcToken%20{self._kernel_context.mwc_token}",
            _DEFAULT_JUPYTER_WS_PROTOCOL,
        ])
        self._ws = await self._ws_client.ws_connect(ws_url, protocols=protocols)
        if iopub:
            self.iopub_channel.start()
        if shell:
            self.shell_channel.start()
        if stdin:
            self.stdin_channel.start()
            self.allow_stdin = True
        else:
            self.allow_stdin = False
        if hb:
            self.hb_channel.start()
        if control:
            self.control_channel.start()
        self._reader_task = asyncio.create_task(self._read_messages())

    @override
    async def stop_channels(self) -> None:  # pyright: ignore[reportIncompatibleMethodOverride]
        """Stops channel shims, flushes pending sends, and closes the websocket cleanly."""
        self._channels_stopped = True
        for channel in (self._shell_channel, self._iopub_channel, self._stdin_channel, self._control_channel):
            if channel is not None:
                channel.stop()
        if self._hb_channel is not None:
            self._hb_channel.stop()
        if self._pending_send_tasks:
            await asyncio.gather(*self._pending_send_tasks, return_exceptions=True)
            self._pending_send_tasks.clear()
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        if self._reader_task is not None:
            try:
                await self._reader_task
            except Exception:
                if not self._channels_stopped:
                    raise
            self._reader_task = None
        self._ws = None

    @override
    async def wait_for_ready(self, timeout: float | None = None) -> None:  # noqa: ASYNC109
        """Delegates readiness waiting to the base async kernel client."""
        await super().wait_for_ready(timeout)

    async def wait_for_kernel_ready(
        self,
        *,
        status_callback: Callable[[str], None] | None = print,
    ) -> None:
        """Waits until the connected kernel satisfies Jupyter protocol readiness."""
        await _wait_with_status_updates(
            wait_coro=ensure_async(self.wait_for_ready(timeout=_KERNEL_READY_TIMEOUT_SECONDS)),
            timeout_seconds=_KERNEL_READY_TIMEOUT_SECONDS,
            status_callback=status_callback,
            status_message="Waiting for Fabric kernel to become ready...",
        )

    async def wait_for_execution_ready(
        self,
        *,
        status_callback: Callable[[str], None] | None = print,
    ) -> None:
        """Waits until the connected kernel can execute code end-to-end."""
        await self.wait_for_kernel_ready(status_callback=status_callback)
        await _warm_up_execution(client=self, status_callback=status_callback)

    async def is_alive(self) -> bool:
        """Reports whether the underlying websocket is still open for channel traffic."""
        return self._ws is not None and not self._ws.closed and not self._channels_stopped

    @property
    def shell_channel(self) -> FabricAsyncChannel:
        """Returns the adapter for shell-channel request and reply traffic."""
        if self._shell_channel is None:
            self._shell_channel = FabricAsyncChannel(
                channel_name="shell",
                send_message=self._send_message,
                log=self.log,
            )
        return self._shell_channel

    @property
    def iopub_channel(self) -> FabricAsyncChannel:
        """Returns the adapter for IOPub message traffic."""
        if self._iopub_channel is None:
            self._iopub_channel = FabricAsyncChannel(
                channel_name="iopub",
                send_message=self._send_message,
                log=self.log,
            )
        return self._iopub_channel

    @property
    def stdin_channel(self) -> FabricAsyncChannel:
        """Returns the adapter for stdin request traffic."""
        if self._stdin_channel is None:
            self._stdin_channel = FabricAsyncChannel(
                channel_name="stdin",
                send_message=self._send_message,
                log=self.log,
            )
        return self._stdin_channel

    @property
    def control_channel(self) -> FabricAsyncChannel:
        """Returns the adapter for control-channel traffic."""
        if self._control_channel is None:
            self._control_channel = FabricAsyncChannel(
                channel_name="control",
                send_message=self._send_message,
                log=self.log,
            )
        return self._control_channel

    @property
    def hb_channel(self) -> FabricHBChannel:
        """Returns the lightweight heartbeat-channel shim."""
        if self._hb_channel is None:
            self._hb_channel = FabricHBChannel()
        return self._hb_channel

    def _send_message(self, msg: dict[str, Any]) -> None:
        """Serializes one Jupyter message and sends its normalized websocket form."""
        if self._ws is None:
            raise RuntimeError("Fabric websocket is not connected")
        payload = json.dumps(msg, default=_serialize_datetime).replace("</", "<\\/")
        normalized = normalize_client_ws_message(payload)
        loop = asyncio.get_running_loop()
        task = loop.create_task(self._ws.send_str(normalized))
        self._pending_send_tasks.add(task)
        task.add_done_callback(self._pending_send_tasks.discard)

    async def _read_messages(self) -> None:
        """Reads upstream websocket frames and routes them into per-channel queues."""
        assert self._ws is not None
        try:
            async for message in self._ws:
                if message.type not in {aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY}:
                    continue
                payload_text = _payload_text(message.data)
                normalized = normalize_upstream_ws_message(payload_text)
                response_message = json.loads(normalized)
                channel_name = response_message.get("channel")
                channel = self._channel_for_name(channel_name if isinstance(channel_name, str) else None)
                if channel is not None:
                    channel.queue_message(response_message)
        finally:
            self._channels_stopped = True

    def _channel_for_name(self, channel_name: str | None) -> FabricAsyncChannel | None:
        """Maps a Jupyter channel name to its local channel adapter."""
        if channel_name == "shell":
            return self._shell_channel
        if channel_name == "iopub":
            return self._iopub_channel
        if channel_name == "stdin":
            return self._stdin_channel
        if channel_name == "control":
            return self._control_channel
        return None


class FabricKernelManager(GatewayKernelManager):
    """Kernel manager that binds Jupyter clients directly to a Fabric notebook session."""

    client_class = DottedObjectName("fabric_notebook.runtime.fabric_kernel_manager.FabricKernelClient")
    client_factory = Type(klass="fabric_notebook.runtime.fabric_kernel_manager.FabricKernelClient")

    def __init__(
        self,
        *,
        notebook: ResolvedNotebook | None,
        workspace: WorkspaceContext,
        fabric_api: FabricAPI,
        session: NotebookSession | None = None,
        **kwargs: object,
    ) -> None:
        """Initializes the manager with notebook metadata and optional existing session."""
        super().__init__(**kwargs)
        self._notebook = notebook
        self._workspace = workspace
        self._fabric_api = fabric_api
        self._session: NotebookSession | None = session
        if session is not None:
            self._apply_session(session)

    def client(self, **kwargs: object) -> FabricKernelClient:
        """Builds a client preloaded with the current session context."""
        if self._session is None:
            raise RuntimeError("Kernel session has not been started")
        kwargs.setdefault("kernel_context", self._session.context)
        kwargs.setdefault("session_id", self._session.session_id)
        kwargs.setdefault("ws_client", self._fabric_api.ws_client)
        kwargs.setdefault("parent", self)
        factory = cast("Callable[..., FabricKernelClient]", self.client_factory)
        return factory(kernel_id=self._session.kernel_id, **kwargs)

    @override
    async def start_kernel(self, **kwargs: object) -> None:
        """Starts or reuses the backing Fabric session before exposing a kernel client.

        Unlike a normal gateway manager, this does not provision an abstract
        kernel by name alone. It resolves or creates the notebook-scoped Fabric
        session first, then binds the manager to that session's kernel.
        """
        if self._notebook is None:
            raise RuntimeError("Notebook metadata is required to start a new Fabric kernel session")
        kernel_name = kwargs.get("kernel_name")
        if not isinstance(kernel_name, str) or not kernel_name:
            inherited_kernel_name = getattr(self, "kernel_name", None)
            kernel_name = inherited_kernel_name if isinstance(inherited_kernel_name, str) else None
        session = await start_or_reuse_session(
            notebook=self._notebook,
            workspace=self._workspace,
            fabric_api=self._fabric_api,
            kernel_name_override=kernel_name,
        )
        self._apply_session(session)

    @override
    async def shutdown_kernel(self, now: bool = False, restart: bool = False) -> None:
        """Deletes the remote Fabric session associated with this manager."""
        del now, restart
        if self._session is None:
            return
        await self._fabric_api.delete_session(context=self._session.context, session_id=self._session.session_id)
        self.kernel = None
        self.kernel_id = None
        self._session = None

    @override
    async def restart_kernel(self, now: bool = False, **kwargs: object) -> None:
        """Restarts the remote kernel and refreshes the runtime token/host context."""
        del now, kwargs
        if self._session is None:
            raise RuntimeError("Kernel session has not been started")
        response, token = await self._fabric_api.restart_kernel(
            context=self._session.context,
            kernel_id=self._session.kernel_id,
        )
        self._session = _with_refreshed_token(self._session, token.token, token.target_uri_host)
        if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
            raise RuntimeError(f"Kernel restart failed with status {response.status_code}")

    @override
    async def interrupt_kernel(self) -> None:
        """Interrupts the remote kernel and refreshes the runtime token/host context."""
        if self._session is None:
            raise RuntimeError("Kernel session has not been started")
        response, token = await self._fabric_api.interrupt_kernel(
            context=self._session.context,
            kernel_id=self._session.kernel_id,
        )
        self._session = _with_refreshed_token(self._session, token.token, token.target_uri_host)
        if response.status_code >= _HTTP_BAD_REQUEST_STATUS:
            raise RuntimeError(f"Kernel interrupt failed with status {response.status_code}")

    @override
    async def is_alive(self) -> bool:
        """Reports whether the manager is currently bound to a Fabric session."""
        return self._session is not None

    async def _async_is_alive(self) -> bool:
        return self._session is not None

    @override
    def cleanup_resources(self, restart: bool = False) -> None:
        """Keeps the gateway-manager cleanup hook as a no-op for Fabric sessions."""
        del restart

    def _apply_session(self, session: NotebookSession) -> None:
        """Copies session-derived kernel state onto the manager fields expected by nbclient."""
        self._session = session
        self.kernel_id = session.kernel_id
        self.kernel = session.kernel_model
        self.execution_state = session.execution_state.value


def _payload_text(value: str | bytes) -> str:
    """Normalizes websocket text and binary frames to UTF-8 text."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _serialize_datetime(value: object) -> float | None:
    """Serializes datetimes as epoch seconds for outbound Jupyter messages."""
    if isinstance(value, datetime):
        return value.timestamp()
    return None


def _with_refreshed_token(
    session: NotebookSession, token: str, target_uri_host: str
) -> NotebookSession:
    """Returns a session copy with refreshed runtime auth context after control calls."""
    return replace(
        session,
        context=KernelContext(
            capacity_id=session.context.capacity_id,
            workspace_id=session.context.workspace_id,
            artifact_id=session.context.artifact_id,
            target_uri_host=target_uri_host,
            mwc_token=token,
        ),
    )


def _workspace_for_session(session: NotebookSession) -> WorkspaceContext:
    return WorkspaceContext(
        workspace_id=session.context.workspace_id,
        workspace_name="",
        capacity_id=session.context.capacity_id,
    )


def _notebook_service_path(capacity_id: CapacityId, workspace_id: WorkspaceId, artifact_id: ArtifactId) -> str:
    return (
        f"/webapi/capacities/{capacity_id}/workloads/Notebook/Data/Direct/api/"
        f"workspaces/{workspace_id}/artifacts/{artifact_id}/jupyterApi/versions/1"
    )


def _ws_base_url(target_host: str) -> str:
    if target_host.startswith(("ws://", "wss://")):
        return target_host
    if target_host.startswith("http://"):
        return "ws://" + target_host[len("http://") :]
    if target_host.startswith("https://"):
        return "wss://" + target_host[len("https://") :]
    return f"wss://{target_host}"


def open_session_kernel_client(*, session: NotebookSession, fabric_api: FabricAPI) -> FabricKernelClient:
    """Builds a local kernel client for an existing remote Fabric session snapshot."""
    manager = FabricKernelManager(
        notebook=None,
        workspace=_workspace_for_session(session),
        fabric_api=fabric_api,
        session=session,
    )
    return manager.client()


async def _warm_up_execution(
    *,
    client: FabricKernelClient,
    status_callback: Callable[[str], None] | None = None,
) -> None:
    """Uses a silent empty execute request to prove end-to-end execution readiness."""
    msg_id = await ensure_async(client.execute("", silent=True, store_history=False, allow_stdin=False, stop_on_error=True))
    await wait_for_shell_reply(
        client=client,
        msg_id=msg_id,
        timeout_seconds=_EXECUTION_READY_TIMEOUT_SECONDS,
        status_callback=status_callback,
        status_message="Waiting for Fabric kernel execution readiness...",
    )


async def wait_for_shell_reply(
    *,
    client: FabricKernelClient,
    msg_id: str,
    timeout_seconds: float = _SHELL_REPLY_TIMEOUT_SECONDS,
    status_callback: Callable[[str], None] | None = None,
    status_message: str | None = None,
) -> dict[str, object] | None:
    """Waits for the shell reply matching one client message ID."""
    async def _wait_for_matching_reply() -> dict[str, object] | None:
        while True:
            message = await client.shell_channel.get_msg(timeout=timeout_seconds)
            parent_header = message.get("parent_header")
            if not is_json_object(parent_header):
                continue
            if parent_header.get("msg_id") == msg_id:
                return message

    return await _wait_with_status_updates(
        wait_coro=_wait_for_matching_reply(),
        timeout_seconds=timeout_seconds,
        status_callback=status_callback,
        status_message=status_message,
    )


async def _wait_with_status_updates[T](
    *,
    wait_coro: Awaitable[T],
    timeout_seconds: float,
    status_callback: Callable[[str], None] | None,
    status_message: str | None,
) -> T:
    """Waits for one startup step while emitting periodic status updates."""
    task: asyncio.Future[T] = asyncio.ensure_future(wait_coro)
    ticker_task = _start_status_ticker(
        task=task,
        status_callback=status_callback,
        status_message=status_message,
    )

    try:
        return await asyncio.wait_for(task, timeout=timeout_seconds)
    except Empty as exc:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Empty):
            await task
        message = status_message or "Operation timed out"
        raise TimeoutError(f"{message.rstrip('.')} after {timeout_seconds:.0f}s") from exc
    except TimeoutError as exc:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        message = status_message or "Operation timed out"
        raise TimeoutError(f"{message.rstrip('.')} after {timeout_seconds:.0f}s") from exc
    finally:
        if ticker_task is not None:
            ticker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await ticker_task


def _start_status_ticker[T](
    *,
    task: asyncio.Future[T],
    status_callback: Callable[[str], None] | None,
    status_message: str | None,
) -> asyncio.Task[None] | None:
    """Starts delayed periodic status updates for one in-flight wait task."""
    if status_callback is None or status_message is None:
        return None

    async def _emit_status_updates() -> None:
        elapsed_seconds = 0.0
        await asyncio.sleep(_STARTUP_STATUS_INTERVAL_SECONDS)
        while True:
            if task.done():
                return
            elapsed_seconds += _STARTUP_STATUS_INTERVAL_SECONDS
            status_callback(f"{status_message} ({_format_elapsed_seconds(elapsed_seconds)})")
            await asyncio.sleep(_STARTUP_STATUS_INTERVAL_SECONDS)

    return asyncio.create_task(_emit_status_updates())


def _format_elapsed_seconds(elapsed_seconds: float) -> str:
    """Formats elapsed wait time for simple CLI status output."""
    if elapsed_seconds.is_integer():
        return f"{int(elapsed_seconds)}s"
    return f"{elapsed_seconds:.2f}s"


__all__ = [
    "FabricKernelClient",
    "FabricKernelManager",
    "open_session_kernel_client",
    "wait_for_shell_reply",
]
