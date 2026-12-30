"""Tests for the Zero-Payload Mock Push Gateway (sim/mock-push-gateway/app.py)."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_PATH = REPO_ROOT / "sim" / "mock-push-gateway" / "app.py"

spec = importlib.util.spec_from_file_location("mock_push_gateway_app", GATEWAY_PATH)
assert spec is not None and spec.loader is not None
gateway_mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gateway_mod
spec.loader.exec_module(gateway_mod)


@pytest.fixture()
def mock_gateway_url(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MOCK_PUSH_QUIET", "1")
    server, state = gateway_mod.create_server("127.0.0.1", 0, strict_mode=True)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _post_json(url: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_accepts_strict_zero_payload_wakeup_and_renders_inspector(mock_gateway_url):
    base_url, _ = mock_gateway_url

    status, body = _post_json(
        f"{base_url}/_matrix/push/v1/notify",
        {
            "notification": {
                "event_id": "evt_9d3a1f72b0c4",
                "type": "training_reminder",
                "counts": {"unread": 1},
                "devices": [
                    {
                        "app_id": "org.vereinsdraht.app.android",
                        "pushkey": "pk_opaque_device_01",
                    }
                ],
            }
        },
    )
    assert status == 200
    assert body == {"rejected": []}

    with urllib.request.urlopen(f"{base_url}/api/events", timeout=5) as resp:
        events_data = json.loads(resp.read().decode("utf-8"))
    assert events_data["accepted_count"] == 1
    assert events_data["rejected_count"] == 0
    assert events_data["events"][0]["event_id"] == "evt_9d3a1f72b0c4"
    assert events_data["events"][0]["pushkeys"] == ["pk_opaque_device_01"]

    with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
        html_doc = resp.read().decode("utf-8")
    assert "ZERO-PAYLOAD OK" in html_doc
    assert "evt_9d3a1f72b0c4" in html_doc


@pytest.mark.parametrize(
    "bad_payload,expected_fragment",
    [
        (
            {
                "notification": {
                    "event_id": "evt_1",
                    "type": "training_reminder",
                    "content": {"body": "Training fällt aus in Sporthalle Nord"},
                    "devices": [{"app_id": "org.vereinsdraht.app", "pushkey": "pk_1"}],
                }
            },
            "content",
        ),
        (
            {
                "notification": {
                    "event_id": "evt_2",
                    "sender_display_name": "Max Mustermann",
                    "room_name": "Basketball Herren",
                    "devices": [{"app_id": "org.vereinsdraht.app", "pushkey": "pk_2"}],
                }
            },
            "sender_display_name",
        ),
        (
            {
                "notification": {
                    "event_id": "max.mustermann@verein.de",
                    "devices": [{"app_id": "org.vereinsdraht.app", "pushkey": "pk_3"}],
                }
            },
            "email",
        ),
        (
            {
                "notification": {
                    "event_id": "evt_4",
                    "devices": [
                        {
                            "app_id": "org.vereinsdraht.app",
                            "pushkey": "pk_4",
                            "data": {"title": "Halle gesperrt!"},
                        }
                    ],
                }
            },
            "title",
        ),
    ],
)
def test_rejects_plaintext_or_pii_payloads_in_strict_mode(
    mock_gateway_url,
    bad_payload: dict,
    expected_fragment: str,
):
    base_url, _ = mock_gateway_url

    status, body = _post_json(f"{base_url}/_matrix/push/v1/notify", bad_payload)
    assert status == 422
    assert body["error"] == "zero_payload_violation"
    assert any(expected_fragment in v.lower() for v in body["violations"])

    with urllib.request.urlopen(f"{base_url}/api/events", timeout=5) as resp:
        events_data = json.loads(resp.read().decode("utf-8"))
    assert events_data["rejected_count"] >= 1
    assert events_data["events"][0]["accepted"] is False


def test_clear_events_and_healthz(mock_gateway_url):
    base_url, _ = mock_gateway_url
    _post_json(
        f"{base_url}/_matrix/push/v1/notify",
        {
            "notification": {
                "event_id": "evt_clear_1",
                "type": "training_cancelled",
                "devices": [{"app_id": "org.vereinsdraht.app", "pushkey": "pk_clear"}],
            }
        },
    )

    req = urllib.request.Request(f"{base_url}/api/events", method="DELETE")
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200

    with urllib.request.urlopen(f"{base_url}/healthz", timeout=5) as resp:
        health = json.loads(resp.read().decode("utf-8"))
    assert health["status"] == "ok"
    assert health["received_count"] == 0
    assert health["strict_mode"] is True


def test_sygnal_example_template_exists_and_has_no_real_secrets():
    sygnal_example = REPO_ROOT / "infra" / "sygnal" / "sygnal.yaml.example"
    assert sygnal_example.is_file()
    content = sygnal_example.read_text(encoding="utf-8")
    assert "org.vereinsdraht.app.android" in content
    assert "org.vereinsdraht.app.ios" in content
    assert "BEGIN PRIVATE KEY" not in content
