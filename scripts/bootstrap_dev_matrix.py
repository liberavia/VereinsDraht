#!/usr/bin/env python3
"""Idempotent local dev bootstrap for Continuwuity admin + VereinsDraht Appservice registration.

Usage:
    python3 scripts/bootstrap_dev_matrix.py
    python3 scripts/bootstrap_dev_matrix.py --verify-only

Uses only the Python standard library so it works with or without activating backend/.venv.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRATION_YAML = (
    REPO_ROOT / "infra" / "continuwuity" / "appservice-registration.dev.yaml"
)


def _load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    token: str | None = None,
    params: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, Any]]:
    url = base_url.rstrip("/") + path
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    headers = {"Accept": "application/json"}
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"error": raw}
        return exc.code, parsed


def _check_appservice_registered(
    base_url: str,
    *,
    as_token: str,
    server_name: str,
    bot_localpart: str = "vereinsdraht_bot",
) -> bool:
    """Return True if Continuwuity recognizes the Application Service token."""
    status, _data = _http_json(
        base_url,
        "GET",
        "/_matrix/client/v3/account/whoami",
        token=as_token,
        params={"user_id": f"@{bot_localpart}:{server_name}"},
    )
    return status == 200


def _ensure_dev_admin_token(
    base_url: str,
    *,
    username: str,
    password: str,
    registration_token: str,
) -> str:
    """Log in as local dev admin, registering the account first if needed."""
    status, data = _http_json(
        base_url,
        "POST",
        "/_matrix/client/v3/login",
        body={
            "type": "m.login.password",
            "identifier": {"type": "m.id.user", "user": username},
            "password": password,
            "initial_device_display_name": "VereinsDraht Dev Bootstrap",
        },
    )
    if status == 200 and isinstance(data.get("access_token"), str):
        return data["access_token"]

    # Try UIAA registration with dev registration token
    reg_status, reg_data = _http_json(
        base_url,
        "POST",
        "/_matrix/client/v3/register",
        body={
            "username": username,
            "password": password,
            "initial_device_display_name": "VereinsDraht Dev Bootstrap",
        },
    )
    if reg_status == 200 and isinstance(reg_data.get("access_token"), str):
        return reg_data["access_token"]

    session_id = reg_data.get("session")
    if reg_status == 401 and isinstance(session_id, str):
        reg_status, reg_data = _http_json(
            base_url,
            "POST",
            "/_matrix/client/v3/register",
            body={
                "username": username,
                "password": password,
                "initial_device_display_name": "VereinsDraht Dev Bootstrap",
                "auth": {
                    "type": "m.login.registration_token",
                    "token": registration_token,
                    "session": session_id,
                },
            },
        )
        if reg_status == 401 and isinstance(reg_data.get("session"), str):
            # Complete dummy stage if required
            reg_status, reg_data = _http_json(
                base_url,
                "POST",
                "/_matrix/client/v3/register",
                body={
                    "username": username,
                    "password": password,
                    "initial_device_display_name": "VereinsDraht Dev Bootstrap",
                    "auth": {
                        "type": "m.login.dummy",
                        "session": reg_data["session"],
                    },
                },
            )
        if reg_status == 200 and isinstance(reg_data.get("access_token"), str):
            return reg_data["access_token"]

    raise RuntimeError(
        f"Could not log in or register dev admin '{username}' "
        f"(login={status}, register={reg_status}: {reg_data.get('error', reg_data)})"
    )


def _register_appservice_via_admin_room(
    base_url: str,
    *,
    admin_token: str,
    server_name: str,
    registration_yaml: str,
) -> None:
    """Resolve #admins:<server_name> and post '!admin appservices register' with YAML."""
    alias = urllib.parse.quote(f"#admins:{server_name}", safe="")
    status, data = _http_json(
        base_url,
        "GET",
        f"/_matrix/client/v3/directory/room/{alias}",
        token=admin_token,
    )
    if status != 200 or not isinstance(data.get("room_id"), str):
        raise RuntimeError(f"Could not resolve #admins:{server_name} (status={status})")
    room_id = data["room_id"]

    encoded_room = urllib.parse.quote(room_id, safe="")
    txn_id = f"vd_bootstrap_{int(time.time() * 1000)}"
    command_body = f"!admin appservices register\n```yaml\n{registration_yaml.strip()}\n```"
    send_status, send_data = _http_json(
        base_url,
        "PUT",
        f"/_matrix/client/v3/rooms/{encoded_room}/send/m.room.message/{txn_id}",
        token=admin_token,
        body={"msgtype": "m.text", "body": command_body},
    )
    if send_status != 200:
        raise RuntimeError(
            f"Failed to send appservice registration command (status={send_status}: {send_data})"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    dotenv = _load_dotenv(REPO_ROOT / ".env")

    def _env(key: str, default: str) -> str:
        return os.environ.get(key) or dotenv.get(key) or default

    parser = argparse.ArgumentParser(
        description="Idempotently bootstrap local Continuwuity dev admin & VereinsDraht Appservice.",
    )
    parser.add_argument(
        "--homeserver-url",
        default=_env("CONTINUWUITY_URL", "http://127.0.0.1:8008"),
        help="Continuwuity base URL (default: CONTINUWUITY_URL or http://127.0.0.1:8008).",
    )
    parser.add_argument(
        "--server-name",
        default=_env("CONTINUWUITY_SERVER_NAME", "verein.localhost"),
        help="Matrix server_name (default: verein.localhost).",
    )
    parser.add_argument(
        "--as-token",
        default=_env("APPSERVICE_AS_TOKEN", "change-me-dev-as-token"),
        help="Application Service as_token matching appservice-registration.dev.yaml.",
    )
    parser.add_argument(
        "--registration-file",
        type=Path,
        default=DEFAULT_REGISTRATION_YAML,
        help="Path to appservice registration YAML.",
    )
    parser.add_argument(
        "--admin-user",
        default=_env("DEV_MATRIX_ADMIN_USER", "devadmin"),
        help="Local dev admin username (default: devadmin).",
    )
    parser.add_argument(
        "--admin-password",
        default=_env("DEV_MATRIX_ADMIN_PASSWORD", "devadmin123"),
        help="Local dev admin password (default: devadmin123).",
    )
    parser.add_argument(
        "--registration-token",
        default=_env("DEV_MATRIX_REGISTRATION_TOKEN", "vereinsdraht-dev-reg-token"),
        help="Continuwuity dev registration_token from continuwuity.dev.toml.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Only verify reachability and appservice registration without making changes.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    # 1. Reachability check
    try:
        ver_status, ver_data = _http_json(args.homeserver_url, "GET", "/_matrix/client/versions")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(
            f"[FEHLER] Continuwuity unter {args.homeserver_url} nicht erreichbar: {exc}",
            file=sys.stderr,
        )
        return 1
    if ver_status != 200 or "versions" not in ver_data:
        print(
            f"[FEHLER] Unerwartete Antwort von {args.homeserver_url}/_matrix/client/versions "
            f"(HTTP {ver_status})",
            file=sys.stderr,
        )
        return 1
    print(f"[OK] Continuwuity erreichbar unter {args.homeserver_url}")

    # 2. Check if Appservice is already registered
    if _check_appservice_registered(
        args.homeserver_url,
        as_token=args.as_token,
        server_name=args.server_name,
    ):
        print(
            f"[OK] Appservice 'vereinsdraht' (@vereinsdraht_bot:{args.server_name}) "
            "ist bereits aktiv registriert."
        )
        return 0

    if args.verify_only:
        print(
            "[FEHLER] Appservice 'vereinsdraht' ist noch nicht in Continuwuity registriert.",
            file=sys.stderr,
        )
        return 2

    if not args.registration_file.is_file():
        print(
            f"[FEHLER] Appservice-Registrierungsdatei nicht gefunden: {args.registration_file}",
            file=sys.stderr,
        )
        return 1

    # 3. Ensure dev admin & register appservice in #admins:<server_name>
    admin_token = _ensure_dev_admin_token(
        args.homeserver_url,
        username=args.admin_user,
        password=args.admin_password,
        registration_token=args.registration_token,
    )
    print(f"[OK] Lokaler Dev-Admin @{args.admin_user}:{args.server_name} authentifiziert.")

    registration_yaml = args.registration_file.read_text(encoding="utf-8")
    _register_appservice_via_admin_room(
        args.homeserver_url,
        admin_token=admin_token,
        server_name=args.server_name,
        registration_yaml=registration_yaml,
    )
    print("[OK] Appservice-Registrierung im #admins-Raum angestoßen — verifiziere…")

    for _ in range(10):
        time.sleep(0.5)
        if _check_appservice_registered(
            args.homeserver_url,
            as_token=args.as_token,
            server_name=args.server_name,
        ):
            print(
                f"[OK] Appservice 'vereinsdraht' (@vereinsdraht_bot:{args.server_name}) "
                "erfolgreich registriert und bereit für passwortlosen Login."
            )
            return 0

    print(
        "[FEHLER] Appservice wurde gesendet, aber whoami-Verifikation schlug nach 5s fehl.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
