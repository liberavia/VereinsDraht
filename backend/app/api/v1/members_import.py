"""Version 1 API endpoint for bulk CSV member import with dry-run preview."""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.security.rbac import AuthenticatedMember, require_board_or_admin
from app.services.csv_import import CsvFormatError, CsvImportSummary, import_members_csv

router = APIRouter(prefix="/members", tags=["members"])

MAX_CSV_IMPORT_BYTES = 5 * 1024 * 1024  # 5 MiB


def _extract_csv_text(raw_body: bytes, content_type: str) -> str:
    """Extract and UTF-8-decode CSV text from either a JSON wrapper or raw CSV bytes."""
    if "application/json" in content_type.lower():
        try:
            decoded_json = raw_body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="JSON request body must be valid UTF-8",
            ) from exc

        try:
            payload = json.loads(decoded_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid JSON payload",
            ) from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("csv_text"), str):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="JSON body must include a string 'csv_text' field",
            )
        return payload["csv_text"].lstrip("\ufeff")

    try:
        return raw_body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CSV body must be valid UTF-8",
        ) from exc


@router.post(
    "/import-csv",
    status_code=status.HTTP_200_OK,
    response_model=CsvImportSummary,
)
async def import_members_csv_endpoint(
    request: Request,
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    dry_run: bool = False,
) -> CsvImportSummary:
    """Bulk-import club members from CSV (raw text/csv or JSON csv_text) with optional dry-run."""
    content_length_header = request.headers.get("content-length")
    if content_length_header is not None:
        try:
            if int(content_length_header) > MAX_CSV_IMPORT_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="CSV payload exceeds maximum allowed size of 5 MiB",
                )
        except ValueError:
            pass

    raw_body = await request.body()
    if len(raw_body) > MAX_CSV_IMPORT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="CSV payload exceeds maximum allowed size of 5 MiB",
        )

    csv_text = _extract_csv_text(raw_body, request.headers.get("content-type", ""))
    if not csv_text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CSV payload must not be empty",
        )

    try:
        return await import_members_csv(
            session,
            csv_text=csv_text,
            dry_run=dry_run,
            actor=current,
        )
    except CsvFormatError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
