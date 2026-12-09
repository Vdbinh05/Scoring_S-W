"""ASGI streaming body-size cap, bounded O(1) oversized-body drain, X-Request-Id correlation, and security headers."""
from __future__ import annotations

import asyncio
import json
import secrets
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send


def generate_request_id() -> str:
    return f"req_{secrets.token_hex(16)}"


class RequestIdAndBodyLimitMiddleware:
    """Enforces per-endpoint `max_body_size` at the ASGI stream level before JSON buffering (`OWASP API4:2023`, `INT-008`)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_size_bytes: int = 65536,
        max_visual_upload_bytes: int = 5_242_880,
        max_audio_upload_bytes: int = 26_214_400,
        max_drain_bytes: int = 1_048_576,
        max_drain_seconds: float = 1.0,
    ) -> None:
        self.app = app
        self.max_body_size_bytes = max_body_size_bytes
        self.max_visual_upload_bytes = max_visual_upload_bytes
        self.max_audio_upload_bytes = max_audio_upload_bytes
        self.max_drain_bytes = max(max_body_size_bytes, int(max_drain_bytes))
        self.max_drain_seconds = max(0.01, float(max_drain_seconds))

    def _effective_limit_for_scope(self, scope: Scope) -> int:
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", ""))
        if method == "POST":
            if path == "/api/v2/writing/visual-assets":
                return self.max_visual_upload_bytes
            if path == "/api/v2/speaking/audio-artifacts":
                return self.max_audio_upload_bytes
        return self.max_body_size_bytes

    async def _drain_request_bounded(self, receive: Receive, *, already_read_bytes: int = 0) -> bool:
        """Drain and immediately discard remaining request chunks in O(1) memory up to strict byte & time bounds.

        Prevents Windows loopback `TCP RST` (`read ECONNRESET` in Next.js rewrite proxy, which sends `Connection: close`)
        when rejecting oversized bodies within `max_drain_bytes`, while capping multi-MB or slow-loris streams.
        """
        total_bytes = already_read_bytes
        if total_bytes > self.max_drain_bytes:
            return False
        deadline = time.monotonic() + self.max_drain_seconds

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                message = await asyncio.wait_for(receive(), timeout=remaining)
            except TimeoutError:
                return False

            msg_type = message.get("type")
            if msg_type == "http.disconnect":
                return True
            if msg_type != "http.request":
                return False

            chunk = message.get("body", b"")
            total_bytes += len(chunk)
            more_body = bool(message.get("more_body", False))
            del chunk, message
            if not more_body:
                return True
            if total_bytes > self.max_drain_bytes:
                return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_raw = dict(scope.get("headers") or [])
        incoming_req_id = headers_raw.get(b"x-request-id", b"").decode("latin1", errors="ignore").strip()
        request_id = incoming_req_id if (1 <= len(incoming_req_id) <= 128) else generate_request_id()
        scope.setdefault("state", {})["request_id"] = request_id

        effective_limit = self._effective_limit_for_scope(scope)

        # Fast-reject declared Content-Length exceeding effective_limit
        content_len_raw = headers_raw.get(b"content-length")
        if content_len_raw is not None:
            try:
                declared_len = int(content_len_raw.decode("ascii"))
            except ValueError:
                await self._send_bad_content_length(send, request_id)
                return
            if declared_len < 0:
                await self._send_bad_content_length(send, request_id)
                return
            if declared_len > effective_limit:
                if declared_len <= self.max_drain_bytes:
                    fully_drained = await self._drain_request_bounded(receive, already_read_bytes=0)
                    await self._send_payload_too_large(
                        send, request_id, limit_bytes=effective_limit, close_connection=not fully_drained
                    )
                else:
                    await self._send_payload_too_large(
                        send, request_id, limit_bytes=effective_limit, close_connection=True
                    )
                return

        # Stream-inspect request chunks up to effective_limit before handing off to FastAPI
        # so chunked requests without Content-Length also abort immediately with `422 payload_too_large`
        # (instead of being caught by FastAPI's generic body parser as `400 Bad Request`).
        method = str(scope.get("method", "GET")).upper()
        replay_messages: list[Message] = []
        if method not in {"GET", "HEAD", "OPTIONS"} or content_len_raw is not None:
            chunks: list[bytes] = []
            bytes_seen = 0
            while True:
                message = await receive()
                msg_type = message.get("type")
                if msg_type == "http.disconnect":
                    replay_messages.append(message)
                    break
                if msg_type == "http.request":
                    chunk = message.get("body", b"")
                    bytes_seen += len(chunk)
                    if bytes_seen > effective_limit:
                        chunks.clear()
                        if not message.get("more_body", False):
                            fully_drained = True
                        elif bytes_seen > self.max_drain_bytes:
                            fully_drained = False
                        else:
                            fully_drained = await self._drain_request_bounded(
                                receive,
                                already_read_bytes=bytes_seen,
                            )
                        await self._send_payload_too_large(
                            send, request_id, limit_bytes=effective_limit, close_connection=not fully_drained
                        )
                        return
                    if chunk:
                        chunks.append(chunk)
                    if not message.get("more_body", False):
                        replay_messages.append(
                            {"type": "http.request", "body": b"".join(chunks), "more_body": False}
                        )
                        break
                else:
                    replay_messages.append(message)
                    break

        async def _replay_receive() -> Message:
            if replay_messages:
                return replay_messages.pop(0)
            return await receive()

        async def _wrapped_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                out_headers = list(message.get("headers") or [])
                existing_names = {k.lower() for k, _ in out_headers}
                if b"x-request-id" not in existing_names:
                    out_headers.append((b"x-request-id", request_id.encode("latin1")))
                if b"x-content-type-options" not in existing_names:
                    out_headers.append((b"x-content-type-options", b"nosniff"))
                if b"cache-control" not in existing_names:
                    out_headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": out_headers}
            await send(message)

        await self.app(scope, _replay_receive, _wrapped_send)

    async def _send_payload_too_large(
        self,
        send: Send,
        request_id: str,
        *,
        limit_bytes: int | None = None,
        close_connection: bool = False,
    ) -> None:
        cap = self.max_body_size_bytes if limit_bytes is None else limit_bytes
        payload = json.dumps(
            {
                "error": {
                    "code": "payload_too_large",
                    "message": f"Request body exceeds maximum allowed size of {cap} bytes.",
                    "retryable": False,
                    "request_id": request_id,
                }
            }
        ).encode("utf-8")
        await self._send_json(send, 422, payload, request_id, close_connection=close_connection)

    async def _send_bad_content_length(self, send: Send, request_id: str) -> None:
        payload = json.dumps(
            {
                "error": {
                    "code": "bad_request",
                    "message": "Invalid Content-Length header.",
                    "retryable": False,
                    "request_id": request_id,
                }
            }
        ).encode("utf-8")
        await self._send_json(send, 400, payload, request_id, close_connection=True)

    @staticmethod
    async def _send_json(
        send: Send,
        status: int,
        body: bytes,
        request_id: str,
        *,
        close_connection: bool = False,
    ) -> None:
        headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"x-request-id", request_id.encode("latin1")),
            (b"x-content-type-options", b"nosniff"),
            (b"cache-control", b"no-store"),
        ]
        if close_connection:
            headers.append((b"connection", b"close"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
