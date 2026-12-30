"""Async Matrix Client-Server API v3 client for the VereinsDraht Application Service."""

from dataclasses import dataclass
from typing import Any, Self
from urllib.parse import quote

import httpx


@dataclass(frozen=True, slots=True)
class MatrixLoginResult:
    """Matrix Client-Server session credentials issued for a virtual user."""

    user_id: str
    access_token: str
    device_id: str


class MatrixClientError(Exception):
    """Raised when the Matrix homeserver returns a non-2xx response."""

    def __init__(
        self,
        status_code: int,
        errcode: str | None = None,
        message: str = "",
    ) -> None:
        self.status_code = status_code
        self.errcode = errcode
        self.message = message

        detail = f"Matrix API error {status_code}"
        if errcode:
            detail = f"{detail} ({errcode})"
        if message:
            detail = f"{detail}: {message}"
        super().__init__(detail)


class MatrixAppserviceClient:
    """Async Matrix Application Service client targeting Continuwuity / CS API v3."""

    def __init__(
        self,
        homeserver_url: str,
        as_token: str,
        server_name: str,
        sender_localpart: str = "vereinsdraht_bot",
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.homeserver_url = homeserver_url.rstrip("/")
        self._as_token = as_token
        self.server_name = server_name
        self.sender_localpart = sender_localpart
        self._client = httpx.AsyncClient(
            base_url=self.homeserver_url,
            transport=transport,
            timeout=timeout,
        )

    @property
    def bot_user_id(self) -> str:
        """Return the fully qualified Matrix user ID of the Application Service bot."""
        return f"@{self.sender_localpart}:{self.server_name}"

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    def _sanitize(self, text: str) -> str:
        if self._as_token and self._as_token in text:
            return text.replace(self._as_token, "[REDACTED]")
        return text

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        as_user_id: str | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._as_token}",
        }
        query_params = dict(params) if params is not None else {}
        query_params["user_id"] = as_user_id or self.bot_user_id

        response = await self._client.request(
            method=method,
            url=path,
            headers=headers,
            params=query_params,
            json=json_body,
        )

        if not response.is_success:
            errcode: str | None = None
            message = response.reason_phrase or "Request failed"
            try:
                payload = response.json()
            except ValueError:
                payload = None

            if isinstance(payload, dict):
                raw_errcode = payload.get("errcode")
                if isinstance(raw_errcode, str):
                    errcode = self._sanitize(raw_errcode)
                raw_message = payload.get("error") or payload.get("message")
                if isinstance(raw_message, str) and raw_message:
                    message = self._sanitize(raw_message)
            elif response.text:
                message = self._sanitize(response.text)

            raise MatrixClientError(
                status_code=response.status_code,
                errcode=errcode,
                message=self._sanitize(message),
            )

        if not response.content:
            return {}

        try:
            data = response.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    async def register_user(
        self,
        localpart: str,
        display_name: str | None = None,
    ) -> str:
        """Register an Application Service virtual user idempotently."""
        user_id = f"@{localpart}:{self.server_name}"
        try:
            data = await self._request(
                "POST",
                "/_matrix/client/v3/register",
                json_body={
                    "type": "m.login.application_service",
                    "username": localpart,
                },
            )
            if isinstance(data.get("user_id"), str):
                user_id = data["user_id"]
        except MatrixClientError as exc:
            if not (exc.status_code == 400 and exc.errcode == "M_USER_IN_USE"):
                raise

        if display_name is not None:
            encoded_user_id = quote(user_id, safe="")
            await self._request(
                "PUT",
                f"/_matrix/client/v3/profile/{encoded_user_id}/displayname",
                json_body={"displayname": display_name},
                as_user_id=user_id,
            )

        return user_id

    async def login_as_user(
        self,
        localpart: str,
        *,
        initial_device_display_name: str = "VereinsDraht App",
    ) -> MatrixLoginResult:
        """Issue a passwordless Matrix client session via m.login.application_service."""
        user_id = f"@{localpart}:{self.server_name}"
        data = await self._request(
            "POST",
            "/_matrix/client/v3/login",
            json_body={
                "type": "m.login.application_service",
                "identifier": {
                    "type": "m.id.user",
                    "user": localpart,
                },
                "initial_device_display_name": initial_device_display_name,
            },
            as_user_id=user_id,
        )
        access_token = data.get("access_token")
        device_id = data.get("device_id")
        returned_user_id = data.get("user_id") or user_id
        if (
            not isinstance(access_token, str)
            or not access_token
            or not isinstance(device_id, str)
            or not device_id
        ):
            raise MatrixClientError(
                status_code=502,
                errcode="M_INVALID_RESPONSE",
                message="Homeserver login response omitted access_token or device_id",
            )
        return MatrixLoginResult(
            user_id=str(returned_user_id),
            access_token=access_token,
            device_id=device_id,
        )

    async def logout_all_devices(self, user_id: str) -> None:
        """Invalidate all Matrix client sessions/devices for a virtual user."""
        await self._request(
            "POST",
            "/_matrix/client/v3/logout/all",
            json_body={},
            as_user_id=user_id,
        )

    async def resolve_room_alias(self, room_alias: str) -> str | None:
        """Resolve a room alias to a room ID, or return None if not found."""
        encoded_alias = quote(room_alias, safe="")
        try:
            data = await self._request(
                "GET",
                f"/_matrix/client/v3/directory/room/{encoded_alias}",
            )
        except MatrixClientError as exc:
            if exc.status_code == 404:
                return None
            raise

        room_id = data.get("room_id")
        return str(room_id) if room_id is not None else None

    async def create_room(
        self,
        *,
        name: str,
        room_alias_name: str | None = None,
        topic: str | None = None,
        preset: str = "private_chat",
        visibility: str = "private",
        creation_content: dict[str, Any] | None = None,
        initial_state: list[dict[str, Any]] | None = None,
        power_level_content_override: dict[str, Any] | None = None,
    ) -> str:
        """Create a Matrix room or space and return its room ID."""
        payload: dict[str, Any] = {
            "name": name,
            "preset": preset,
            "visibility": visibility,
        }
        if room_alias_name is not None:
            payload["room_alias_name"] = room_alias_name
        if topic is not None:
            payload["topic"] = topic
        if creation_content is not None:
            payload["creation_content"] = creation_content
        if initial_state is not None:
            payload["initial_state"] = initial_state
        if power_level_content_override is not None:
            payload["power_level_content_override"] = power_level_content_override

        data = await self._request(
            "POST",
            "/_matrix/client/v3/createRoom",
            json_body=payload,
        )
        return str(data["room_id"])

    async def send_state_event(
        self,
        room_id: str,
        event_type: str,
        state_key: str,
        content: dict[str, Any],
    ) -> str:
        """Send a state event to a room and return the resulting event ID."""
        encoded_room_id = quote(room_id, safe="")
        encoded_event_type = quote(event_type, safe="")
        encoded_state_key = quote(state_key, safe="")
        data = await self._request(
            "PUT",
            f"/_matrix/client/v3/rooms/{encoded_room_id}/state/{encoded_event_type}/{encoded_state_key}",
            json_body=content,
        )
        return str(data.get("event_id", ""))

    async def send_room_message(
        self,
        room_id: str,
        body: str,
        *,
        txn_id: str,
    ) -> str:
        """Send a plain-text m.room.message event to a room as the AS bot."""
        encoded_room_id = quote(room_id, safe="")
        encoded_txn_id = quote(txn_id, safe="")
        data = await self._request(
            "PUT",
            f"/_matrix/client/v3/rooms/{encoded_room_id}/send/m.room.message/{encoded_txn_id}",
            json_body={
                "msgtype": "m.text",
                "body": body,
            },
        )
        return str(data.get("event_id", ""))

    async def get_state_event(
        self,
        room_id: str,
        event_type: str,
        state_key: str = "",
    ) -> dict[str, Any] | None:
        """Fetch a state event from a room, or return None if not found."""
        encoded_room_id = quote(room_id, safe="")
        encoded_event_type = quote(event_type, safe="")
        encoded_state_key = quote(state_key, safe="")
        try:
            return await self._request(
                "GET",
                f"/_matrix/client/v3/rooms/{encoded_room_id}/state/{encoded_event_type}/{encoded_state_key}",
            )
        except MatrixClientError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def invite_user(self, room_id: str, user_id: str) -> None:
        """Invite a Matrix user to a room."""
        encoded_room_id = quote(room_id, safe="")
        await self._request(
            "POST",
            f"/_matrix/client/v3/rooms/{encoded_room_id}/invite",
            json_body={"user_id": user_id},
        )

    async def join_room(self, room_id: str, *, as_user_id: str) -> None:
        """Join a Matrix room impersonating the specified virtual user."""
        encoded_room_id = quote(room_id, safe="")
        await self._request(
            "POST",
            f"/_matrix/client/v3/rooms/{encoded_room_id}/join",
            json_body={},
            as_user_id=as_user_id,
        )

    async def kick_user(
        self,
        room_id: str,
        user_id: str,
        reason: str = "",
    ) -> None:
        """Kick a Matrix user from a room."""
        encoded_room_id = quote(room_id, safe="")
        payload: dict[str, Any] = {"user_id": user_id}
        if reason:
            payload["reason"] = reason
        await self._request(
            "POST",
            f"/_matrix/client/v3/rooms/{encoded_room_id}/kick",
            json_body=payload,
        )

    async def set_user_power_level(
        self,
        room_id: str,
        user_id: str,
        level: int,
    ) -> None:
        """Update a user's power level inside a room."""
        current = await self.get_state_event(room_id, "m.room.power_levels", "")
        content: dict[str, Any] = dict(current) if current is not None else {}
        users = dict(content.get("users", {}))
        users[user_id] = level
        content["users"] = users
        await self.send_state_event(room_id, "m.room.power_levels", "", content)
