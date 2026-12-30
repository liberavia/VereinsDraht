"""Image EXIF stripping, Matrix bridge notifications, and Sportamt export helpers."""

from __future__ import annotations

import base64
import binascii
import csv
import io
import logging
import struct
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

import httpx
from fastapi import Depends

from app.matrix.client import MatrixAppserviceClient, MatrixClientError
from app.matrix.membership_sync import get_matrix_client
from app.matrix.provisioning import facility_room_alias
from app.models.facility_issue import FacilityIssue, FacilityIssueCategory, FacilityIssueStatus
from app.schemas.facility_issue import FacilityIssueRead

logger = logging.getLogger(__name__)

ALLOWED_PHOTO_MIME_TYPES: frozenset[str] = frozenset({"image/jpeg", "image/png"})
MAX_PHOTO_BYTES = 2 * 1024 * 1024  # 2 MiB decoded ceiling

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_METADATA_CHUNKS: frozenset[bytes] = frozenset({b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"tIME"})
_JPEG_STRIP_MARKERS: frozenset[int] = frozenset(
    {0xE1, 0xE2, 0xED, 0xFE}  # APP1 (EXIF/XMP), APP2 (ICC), APP13 (IPTC), COM
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

CATEGORY_LABELS_DE: dict[FacilityIssueCategory, str] = {
    FacilityIssueCategory.EQUIPMENT: "Geräte / Ausstattung",
    FacilityIssueCategory.CLEANLINESS: "Sauberkeit",
    FacilityIssueCategory.SAFETY: "Sicherheit",
    FacilityIssueCategory.LIGHTING_HEATING: "Licht / Heizung",
    FacilityIssueCategory.ACCESS: "Zugang / Schlüssel",
    FacilityIssueCategory.OTHER: "Sonstiges",
}

STATUS_LABELS_DE: dict[FacilityIssueStatus, str] = {
    FacilityIssueStatus.OPEN: "Offen",
    FacilityIssueStatus.REPORTED_TO_MUNICIPALITY: "An Sportamt gemeldet",
    FacilityIssueStatus.RESOLVED: "Behoben",
}

FacilityIssueNotifyHook = Callable[[FacilityIssue], Awaitable[str | None]]


class ImageValidationError(ValueError):
    """Raised when an uploaded defect photo violates type, size, or format constraints."""


def strip_jpeg_metadata(raw: bytes) -> bytes:
    """Strip EXIF/XMP/IPTC/comment segments from a JPEG image in pure Python."""
    if len(raw) < 4 or raw[:2] != b"\xff\xd8":
        raise ImageValidationError("Invalid JPEG header")

    out = bytearray(b"\xff\xd8")
    pos = 2
    length = len(raw)

    while pos < length:
        if raw[pos] != 0xFF:
            raise ImageValidationError("Malformed JPEG marker structure")
        while pos < length and raw[pos] == 0xFF:
            pos += 1
        if pos >= length:
            break
        marker = raw[pos]
        pos += 1

        if marker == 0xD9:  # EOI
            out.extend(b"\xff\xd9")
            break
        if marker == 0xDA:  # SOS -> rest is entropy-coded scan data until EOI
            out.extend(b"\xff\xda")
            out.extend(raw[pos:])
            break
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            out.extend(bytes([0xFF, marker]))
            continue

        if pos + 2 > length:
            raise ImageValidationError("Truncated JPEG segment length")
        seg_len = struct.unpack(">H", raw[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > length:
            raise ImageValidationError("Invalid JPEG segment length")

        if marker not in _JPEG_STRIP_MARKERS:
            out.extend(bytes([0xFF, marker]))
            out.extend(raw[pos : pos + seg_len])
        pos += seg_len

    return bytes(out)


def strip_png_metadata(raw: bytes) -> bytes:
    """Strip EXIF/text/time metadata chunks from a PNG image in pure Python."""
    if len(raw) < 24 or raw[:8] != _PNG_SIGNATURE:
        raise ImageValidationError("Invalid PNG signature")

    out = bytearray(_PNG_SIGNATURE)
    pos = 8
    length = len(raw)

    while pos + 12 <= length:
        chunk_len = struct.unpack(">I", raw[pos : pos + 4])[0]
        chunk_type = raw[pos + 4 : pos + 8]
        chunk_end = pos + 12 + chunk_len
        if chunk_end > length:
            raise ImageValidationError("Truncated PNG chunk")
        if chunk_type not in _PNG_METADATA_CHUNKS:
            out.extend(raw[pos:chunk_end])
        pos = chunk_end
        if chunk_type == b"IEND":
            break

    return bytes(out)


def sanitize_photo_attachment(photo_mime_type: str, photo_base64: str) -> tuple[str, str]:
    """Validate MIME type & size and strip EXIF/metadata before storing a defect photo."""
    normalized_mime = photo_mime_type.strip().lower()
    if normalized_mime not in ALLOWED_PHOTO_MIME_TYPES:
        raise ImageValidationError(
            "Unsupported photo_mime_type; only image/jpeg and image/png are allowed"
        )

    cleaned_b64 = photo_base64.strip()
    if "," in cleaned_b64 and cleaned_b64.startswith("data:"):
        cleaned_b64 = cleaned_b64.split(",", 1)[1].strip()

    try:
        raw_bytes = base64.b64decode(cleaned_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageValidationError("Invalid base64 image payload") from exc

    if not raw_bytes:
        raise ImageValidationError("Image payload is empty")
    if len(raw_bytes) > MAX_PHOTO_BYTES:
        raise ImageValidationError("Image exceeds maximum allowed size of 2 MiB")

    if normalized_mime == "image/jpeg":
        stripped = strip_jpeg_metadata(raw_bytes)
    else:
        stripped = strip_png_metadata(raw_bytes)

    return normalized_mime, base64.b64encode(stripped).decode("ascii")


def issue_to_read(issue: FacilityIssue, *, include_photo: bool = True) -> FacilityIssueRead:
    """Serialize a FacilityIssue ORM record with facility and reporter labels."""
    return FacilityIssueRead(
        id=issue.id,
        facility_id=issue.facility_id,
        facility_name=issue.facility.name if issue.facility is not None else "",
        facility_hall_section=issue.facility.hall_section if issue.facility is not None else None,
        reported_by_member_id=issue.reported_by_member_id,
        reported_by_name=issue.reported_by.display_name if issue.reported_by is not None else None,
        category=issue.category,
        title=issue.title,
        description=issue.description,
        status=issue.status,
        municipality_reference=issue.municipality_reference,
        resolution_note=issue.resolution_note,
        has_photo=bool(issue.photo_base64),
        photo_mime_type=issue.photo_mime_type if include_photo else None,
        photo_base64=issue.photo_base64 if include_photo else None,
        matrix_event_id=issue.matrix_event_id,
        created_at=issue.created_at,
        updated_at=issue.updated_at,
        resolved_at=issue.resolved_at,
    )


def _csv_safe(value: str | None) -> str:
    if value is None:
        return ""
    if value.startswith(_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def export_issues_csv(issues: list[FacilityIssue]) -> str:
    """Export facility defect reports as Sportamt-ready UTF-8 CSV with formula protection."""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(
        [
            "Mängel-ID",
            "Erstellt am",
            "Status",
            "Sportstätte",
            "Bereich / Hallenteil",
            "Kategorie",
            "Titel",
            "Beschreibung",
            "Sportamt-Aktenzeichen",
            "Lösungshinweis",
            "Behoben am",
        ]
    )
    for item in issues:
        writer.writerow(
            [
                str(item.id),
                item.created_at.isoformat(),
                STATUS_LABELS_DE.get(item.status, item.status.value),
                _csv_safe(item.facility.name if item.facility is not None else ""),
                _csv_safe(item.facility.hall_section if item.facility is not None else ""),
                CATEGORY_LABELS_DE.get(item.category, item.category.value),
                _csv_safe(item.title),
                _csv_safe(item.description),
                _csv_safe(item.municipality_reference),
                _csv_safe(item.resolution_note),
                item.resolved_at.isoformat() if item.resolved_at is not None else "",
            ]
        )
    return buf.getvalue()


def get_facility_issue_notify_hook(
    matrix_client: Annotated[MatrixAppserviceClient, Depends(get_matrix_client)],
) -> FacilityIssueNotifyHook:
    """FastAPI dependency returning a best-effort Matrix bridge to #vd_hallenwart-meldungen."""

    async def _notify(issue: FacilityIssue) -> str | None:
        room_alias = facility_room_alias(matrix_client.server_name)
        room_id = await matrix_client.resolve_room_alias(room_alias)
        if not room_id:
            return None

        facility_label = (
            issue.facility.name if issue.facility is not None else str(issue.facility_id)
        )
        if issue.facility is not None and issue.facility.hall_section:
            facility_label = f"{facility_label} ({issue.facility.hall_section})"
        category_label = CATEGORY_LABELS_DE.get(issue.category, issue.category.value)
        body = (
            f"[Mängelmelder] {facility_label} · {category_label}\n"
            f"Titel: {issue.title}\n"
            f"Beschreibung: {issue.description}\n"
            f"Ticket-ID: {issue.id}"
        )
        return await matrix_client.send_room_message(
            room_id,
            body,
            txn_id=f"issue_{issue.id}_{uuid.uuid4().hex[:8]}",
        )

    return _notify


async def notify_matrix_best_effort(
    hook: FacilityIssueNotifyHook,
    issue: FacilityIssue,
) -> str | None:
    """Invoke the Matrix notification hook without failing DB writes if Matrix is down."""
    try:
        return await hook(issue)
    except (MatrixClientError, httpx.HTTPError) as exc:
        logger.warning("Matrix notification failed for facility issue %s: %s", issue.id, exc)
        return None
