"""ASGI streaming body-size cap, X-Request-Id correlation, and security response headers."""
from __future__ import annotations

import json
import secrets
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send


def generate_request_id() -> str:
    return f"req_{secrets.token_hex(16)}"


class RequestIdAndBodyLimitMiddleware:
    """Enforces `max_body_size` at the ASGI stream level before JSON buffering (`OWASP API4:2023`)."""

    def __init__(self, app: ASGIApp, *, max_body_size_bytes: int = 65536) -> None:
        self.app = app
        self.max_body_size_bytes = max_body_size_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_raw = dict(scope.get("headers") or [])
        incoming_req_id = headers_raw.get(b"x-request-id", b"").decode("latin1", errors="ignore").strip()
        request_id = incoming_req_id if (1 <= len(incoming_req_id) <= 128) else generate_request_id()
        scope.setdefault("state", {})["request_id"] = request_id

        # Fast-reject declared Content-Length exceeding max_body_size_bytes
        content_len_raw = headers_raw.get(b"content-length")
        if content_len_raw is not None:
            try:
                if int(content_len_raw.decode("ascii")) > self.max_body_size_bytes:
                    await self._send_payload_too_large(send, request_id)
                    return
            except ValueError:
                await self._send_bad_content_length(send, request_id)
                return

        bytes_seen = 0
        limit_exceeded = False

        async def _limited_receive() -> Message:
            nonlocal bytes_seen, limit_exceeded
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                bytes_seen += len(chunk)
                if bytes_seen > self.max_body_size_bytes:
                    limit_exceeded = True
                    raise _BodyLimitExceededError()
            return message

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

        try:
            await self.app(scope, _limited_receive, _wrapped_send)
        except _BodyLimitExceededError:
            if limit_exceeded:
                await self._send_payload_too_large(send, request_id)

    async def _send_payload_too_large(self, send: Send, request_id: str) -> None:
        payload = json.dumps(
            {
                "error": {
                    "code": "payload_too_large",
                    "message": f"Request body exceeds maximum allowed size of {self.max_body_size_bytes} bytes.",
                    "retryable": False,
                    "request_id": request_id,
                }
            }
        ).encode("utf-8")
        await self._send_json(send, 422, payload, request_id)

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
        await self._send_json(send, 400, payload, request_id)

    @staticmethod
    async def _send_json(send: Send, status: int, body: bytes, request_id: str) -> None:
        headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"x-request-id", request_id.encode("latin1")),
            (b"x-content-type-options", b"nosniff"),
            (b"cache-control", b"no-store"),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


class _BodyLimitExceededError(Exception):
    pass
