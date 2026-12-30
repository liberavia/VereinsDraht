"""Zero-Payload Mock Push Gateway & Web-Inspector for VereinsDraht local development.

Implements a Sygnal-compatible ``POST /_matrix/push/v1/notify`` endpoint that enforces
VereinsDraht's privacy-by-design wake-up push contract: push gateways (FCM/APNs/UnifiedPush)
MUST NEVER receive cleartext names, emails, chat messages, training titles, or locations —
only opaque ``pushkey`` + ``event_id`` (+ abstract ``type`` / unread counts).
"""

from __future__ import annotations

import html
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

ALLOWED_NOTIFICATION_KEYS = frozenset(
    {"event_id", "type", "devices", "counts", "prio", "room_id", "event_type"}
)
ALLOWED_DEVICE_KEYS = frozenset({"app_id", "pushkey", "pushkey_ts", "data", "tweaks"})
ALLOWED_DEVICE_DATA_KEYS = frozenset({"event_type", "format", "default_payload"})
ALLOWED_COUNTS_KEYS = frozenset({"unread", "missed_calls"})

FORBIDDEN_KEYS = frozenset(
    {
        "content",
        "body",
        "sender",
        "sender_display_name",
        "room_name",
        "room_alias",
        "title",
        "message",
        "text",
        "email",
        "display_name",
        "facility",
        "facility_name",
        "location",
        "address",
        "name",
        "description",
        "alert",
        "aps",
        "member_name",
    }
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
OPAQUE_ID_RE = re.compile(r"^[A-Za-z0-9_.:!$@-]{1,128}$")
MATRIX_ROOM_ID_RE = re.compile(r"^![A-Za-z0-9._=-]+:[A-Za-z0-9.-]+$")


@dataclass
class CapturedPushEvent:
    """Single push notification attempt inspected by the Mock Push Gateway."""

    id: int
    received_at: str
    accepted: bool
    event_id: str | None
    event_type: str | None
    pushkeys: list[str]
    violations: list[str] = field(default_factory=list)
    raw_payload: dict[str, Any] = field(default_factory=dict)


def _scan_forbidden_keys(obj: Any, path: str, violations: list[str]) -> None:
    """Recursively reject any cleartext/PII field names anywhere in the payload."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_lower = str(key).lower()
            child_path = f"{path}.{key}" if path else str(key)
            if key_lower in FORBIDDEN_KEYS:
                violations.append(f"Forbidden plaintext/PII key '{child_path}'")
            _scan_forbidden_keys(value, child_path, violations)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_forbidden_keys(item, f"{path}[{idx}]", violations)


def _validate_opaque_string(value: Any, field_name: str, violations: list[str]) -> None:
    """Ensure identifier strings are short, opaque, and free of email addresses or prose."""
    if not isinstance(value, str) or not value.strip():
        violations.append(f"Field '{field_name}' must be a non-empty string")
        return
    if EMAIL_RE.search(value):
        violations.append(f"Field '{field_name}' must not contain an email address")
    if " " in value or "\n" in value or "\r" in value:
        violations.append(f"Field '{field_name}' must be opaque (no whitespace/prose)")
    if len(value) > 128 or not OPAQUE_ID_RE.match(value):
        violations.append(f"Field '{field_name}' exceeds opaque identifier format")


def validate_push_payload(payload: Any) -> list[str]:
    """Validate a Sygnal push request against VereinsDraht's Zero-Payload contract.

    Returns a list of human-readable violation strings (empty means compliant).
    """
    violations: list[str] = []
    if not isinstance(payload, dict):
        return ["Request body must be a JSON object"]

    extra_top = set(payload.keys()) - {"notification"}
    if extra_top:
        violations.append(
            f"Unexpected top-level keys: {', '.join(sorted(str(k) for k in extra_top))}"
        )

    notification = payload.get("notification")
    if not isinstance(notification, dict):
        violations.append("Missing or invalid 'notification' object")
        return violations

    _scan_forbidden_keys(payload, "", violations)

    unknown_notif_keys = set(notification.keys()) - ALLOWED_NOTIFICATION_KEYS
    for key in sorted(unknown_notif_keys):
        if str(key).lower() not in FORBIDDEN_KEYS:
            violations.append(f"Non-whitelisted notification key 'notification.{key}'")

    event_id = notification.get("event_id")
    if event_id is not None:
        _validate_opaque_string(event_id, "notification.event_id", violations)
    else:
        violations.append("Missing required 'notification.event_id'")

    event_type = notification.get("type") or notification.get("event_type")
    if event_type is not None:
        _validate_opaque_string(event_type, "notification.type", violations)

    room_id = notification.get("room_id")
    if room_id is not None and (
        not isinstance(room_id, str) or not MATRIX_ROOM_ID_RE.match(room_id)
    ):
        violations.append("Field 'notification.room_id' must be an opaque Matrix room ID")

    counts = notification.get("counts")
    if counts is not None:
        if not isinstance(counts, dict):
            violations.append("Field 'notification.counts' must be an object")
        else:
            extra_counts = set(counts.keys()) - ALLOWED_COUNTS_KEYS
            if extra_counts:
                violations.append(
                    f"Unexpected keys in notification.counts: {', '.join(sorted(extra_counts))}"
                )
            for ckey, cval in counts.items():
                if not isinstance(cval, int) or isinstance(cval, bool) or cval < 0:
                    violations.append(f"Field 'notification.counts.{ckey}' must be a non-negative int")

    devices = notification.get("devices")
    if not isinstance(devices, list) or not devices:
        violations.append("Field 'notification.devices' must be a non-empty list")
        return violations

    for idx, device in enumerate(devices):
        if not isinstance(device, dict):
            violations.append(f"Device entry at index {idx} must be an object")
            continue
        unknown_dev_keys = set(device.keys()) - ALLOWED_DEVICE_KEYS
        for key in sorted(unknown_dev_keys):
            if str(key).lower() not in FORBIDDEN_KEYS:
                violations.append(f"Non-whitelisted device key 'notification.devices[{idx}].{key}'")

        _validate_opaque_string(
            device.get("app_id"), f"notification.devices[{idx}].app_id", violations
        )
        _validate_opaque_string(
            device.get("pushkey"), f"notification.devices[{idx}].pushkey", violations
        )

        data = device.get("data")
        if data is not None:
            if not isinstance(data, dict):
                violations.append(f"Field 'notification.devices[{idx}].data' must be an object")
            else:
                unknown_data = set(data.keys()) - ALLOWED_DEVICE_DATA_KEYS
                for key in sorted(unknown_data):
                    if str(key).lower() not in FORBIDDEN_KEYS:
                        violations.append(
                            f"Non-whitelisted key 'notification.devices[{idx}].data.{key}'"
                        )
                if "event_type" in data:
                    _validate_opaque_string(
                        data["event_type"],
                        f"notification.devices[{idx}].data.event_type",
                        violations,
                    )

    return violations


class MockPushGatewayState:
    """Thread-safe in-memory store for inspected push events."""

    def __init__(self, *, strict_mode: bool = True, max_events: int = 200) -> None:
        self.strict_mode = strict_mode
        self.max_events = max_events
        self._lock = threading.Lock()
        self._counter = 0
        self._events: list[CapturedPushEvent] = []

    def record(self, payload: dict[str, Any]) -> tuple[CapturedPushEvent, int, dict[str, Any]]:
        """Inspect and record an incoming push notification."""
        violations = validate_push_payload(payload)
        notification = payload.get("notification") if isinstance(payload, dict) else None
        notif_dict = notification if isinstance(notification, dict) else {}
        devices = notif_dict.get("devices") if isinstance(notif_dict.get("devices"), list) else []
        pushkeys = [
            str(d.get("pushkey"))
            for d in devices
            if isinstance(d, dict) and d.get("pushkey") is not None
        ]

        accepted = len(violations) == 0 or not self.strict_mode
        with self._lock:
            self._counter += 1
            event = CapturedPushEvent(
                id=self._counter,
                received_at=datetime.now(UTC).isoformat(),
                accepted=accepted,
                event_id=(
                    str(notif_dict.get("event_id"))
                    if notif_dict.get("event_id") is not None
                    else None
                ),
                event_type=(
                    str(notif_dict.get("type") or notif_dict.get("event_type"))
                    if (notif_dict.get("type") or notif_dict.get("event_type")) is not None
                    else None
                ),
                pushkeys=pushkeys,
                violations=violations,
                raw_payload=payload if isinstance(payload, dict) else {},
            )
            self._events.insert(0, event)
            if len(self._events) > self.max_events:
                self._events = self._events[: self.max_events]

        if violations and self.strict_mode:
            return (
                event,
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {
                    "error": "zero_payload_violation",
                    "rejected": pushkeys,
                    "violations": violations,
                },
            )
        return event, HTTPStatus.OK, {"rejected": []}

    def list_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(ev) for ev in self._events]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            accepted_count = sum(1 for ev in self._events if ev.accepted)
            rejected_count = len(self._events) - accepted_count
            return {
                "status": "ok",
                "strict_mode": self.strict_mode,
                "received_count": len(self._events),
                "accepted_count": accepted_count,
                "rejected_count": rejected_count,
            }

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


def render_inspector_html(state: MockPushGatewayState) -> str:
    """Render a self-contained HTML Zero-Payload Inspector page (zero external CDN)."""
    stats = state.stats()
    events = state.list_events()
    mode_badge = "STRICT MODE AKTIV" if stats["strict_mode"] else "PERMISSIVE MODE"

    rows: list[str] = []
    for ev in events:
        status_html = (
            '<span class="badge ok">ZERO-PAYLOAD OK</span>'
            if ev["accepted"]
            else '<span class="badge err">VIOLATION BLOCKED</span>'
        )
        violations_html = (
            "<br>".join(html.escape(v) for v in ev["violations"])
            if ev["violations"]
            else "—"
        )
        pushkeys_html = ", ".join(html.escape(pk) for pk in ev["pushkeys"]) or "—"
        rows.append(
            "<tr>"
            f"<td>#{ev['id']}</td>"
            f"<td>{status_html}</td>"
            f"<td><code>{html.escape(ev['event_id'] or '—')}</code></td>"
            f"<td><code>{html.escape(ev['event_type'] or '—')}</code></td>"
            f"<td><code>{pushkeys_html}</code></td>"
            f"<td>{violations_html}</td>"
            f"<td>{html.escape(ev['received_at'])}</td>"
            "</tr>"
        )

    table_body = (
        "".join(rows)
        if rows
        else '<tr><td colspan="7" class="empty">Noch keine Wake-Up-Pushes empfangen.</td></tr>'
    )

    return f"""<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="utf-8">
  <title>VereinsDraht Mock-Push-Gateway – Zero-Payload Inspector</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 2rem; background: #f8fafc; color: #0f172a; }}
    header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 1.5rem; }}
    .meta {{ display: flex; gap: 1rem; flex-wrap: wrap; margin-bottom: 1rem; }}
    .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 0.75rem 1rem; }}
    .badge {{ display: inline-block; padding: 0.2rem 0.55rem; border-radius: 999px; font-size: 0.75rem; font-weight: 700; }}
    .badge.ok {{ background: #dcfce7; color: #166534; }}
    .badge.err {{ background: #fee2e2; color: #991b1b; }}
    .badge.mode {{ background: #dbeafe; color: #1e40af; }}
    table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; }}
    th, td {{ text-align: left; padding: 0.65rem 0.85rem; border-bottom: 1px solid #e2e8f0; font-size: 0.9rem; }}
    th {{ background: #f1f5f9; font-weight: 600; }}
    .empty {{ text-align: center; color: #64748b; padding: 2rem; }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>VereinsDraht Mock-Push-Gateway</h1>
      <p>Zero-Payload-Inspector für <code>POST /_matrix/push/v1/notify</code></p>
    </div>
    <span class="badge mode">{mode_badge}</span>
  </header>
  <section class="meta">
    <div class="card"><strong>Gesamt:</strong> {stats['received_count']}</div>
    <div class="card"><strong>Akzeptiert (Zero-Payload):</strong> {stats['accepted_count']}</div>
    <div class="card"><strong>Blockiert (PII/Klartext):</strong> {stats['rejected_count']}</div>
  </section>
  <table>
    <thead>
      <tr>
        <th>ID</th>
        <th>Status</th>
        <th>event_id</th>
        <th>event_type</th>
        <th>pushkey(s)</th>
        <th>Prüfbefund</th>
        <th>Zeitstempel (UTC)</th>
      </tr>
    </thead>
    <tbody>
      {table_body}
    </tbody>
  </table>
</body>
</html>
"""


def make_handler(state: MockPushGatewayState) -> type[BaseHTTPRequestHandler]:
    """Build an HTTP handler bound to a MockPushGatewayState instance."""

    class MockPushGatewayHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            if os.environ.get("MOCK_PUSH_QUIET") == "1":
                return
            super().log_message(format, *args)

        def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, status_code: int, body: str) -> None:
            raw = body.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/healthz":
                self._send_json(HTTPStatus.OK, state.stats())
                return
            if path == "/api/events":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        **state.stats(),
                        "events": state.list_events(),
                    },
                )
                return
            if path in {"/", "/inspector"}:
                self._send_html(HTTPStatus.OK, render_inspector_html(state))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def do_DELETE(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/events":
                state.clear()
                self._send_json(HTTPStatus.OK, {"status": "cleared"})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path != "/_matrix/push/v1/notify":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return

            content_length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_length) if content_length > 0 else b""
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "invalid_json", "rejected": []},
                )
                return

            _, status_code, response_body = state.record(payload)
            self._send_json(status_code, response_body)

    return MockPushGatewayHandler


def create_server(
    host: str = "0.0.0.0",
    port: int = 5000,
    *,
    strict_mode: bool = True,
) -> tuple[ThreadingHTTPServer, MockPushGatewayState]:
    """Create a configured ThreadingHTTPServer + MockPushGatewayState."""
    state = MockPushGatewayState(strict_mode=strict_mode)
    server = ThreadingHTTPServer((host, port), make_handler(state))
    return server, state


def main() -> None:
    host = os.environ.get("MOCK_PUSH_HOST", "0.0.0.0")
    port = int(os.environ.get("MOCK_PUSH_PORT", "5000"))
    strict_mode = os.environ.get("STRICT_ZERO_PAYLOAD", "true").lower() not in {
        "0",
        "false",
        "no",
    }
    server, _ = create_server(host, port, strict_mode=strict_mode)
    print(f"VereinsDraht Mock-Push-Gateway listening on http://{host}:{port} (strict={strict_mode})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
