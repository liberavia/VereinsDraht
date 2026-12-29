"""CSV bulk-import service for club members with dry-run preview and audit logging."""

from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.division import Division, DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.audit import append_audit_log
from app.security.rbac import AuthenticatedMember
from app.services.onboarding import actor_type_for_authenticated

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
REQUIRED_COLUMNS: tuple[str, ...] = ("display_name", "email", "divisions", "role")


class CsvFormatError(ValueError):
    """Raised when a CSV payload is empty or missing required header columns."""


class CsvRowError(BaseModel):
    """Validation or processing error for a specific line in an imported CSV."""

    row_number: int
    field: str | None = None
    message: str


class CsvImportSummary(BaseModel):
    """Result summary for a member CSV dry-run preview or committed import."""

    dry_run: bool
    delimiter: str
    total_rows: int
    created_count: int
    updated_count: int
    skipped_count: int
    errors: list[CsvRowError]


def detect_csv_delimiter(csv_text: str) -> str:
    """Detect whether a CSV header uses ';' (German Excel) or ',' as delimiter."""
    cleaned = csv_text.lstrip("\ufeff")
    for line in cleaned.splitlines():
        if line.strip():
            semicolons = line.count(";")
            commas = line.count(",")
            if semicolons > commas:
                return ";"
            return ","
    return ","


def _parse_divisions_cell(
    raw_divisions: str,
    *,
    row_number: int,
    divisions_by_slug: dict[str, Division],
    divisions_by_slug_lower: dict[str, Division],
    errors: list[CsvRowError],
) -> list[Division]:
    """Parse and validate division slugs in a CSV cell against existing DB divisions."""
    if not raw_divisions:
        return []

    parts = [part.strip() for part in re.split(r"[|,]", raw_divisions)]
    slugs = list(dict.fromkeys(part for part in parts if part))
    if not slugs:
        errors.append(
            CsvRowError(
                row_number=row_number,
                field="divisions",
                message="Divisions cell contains no valid division slugs",
            )
        )
        return []

    resolved: list[Division] = []
    seen_ids: set[uuid.UUID] = set()
    for slug in slugs:
        division = divisions_by_slug.get(slug) or divisions_by_slug_lower.get(slug.lower())
        if division is None:
            errors.append(
                CsvRowError(
                    row_number=row_number,
                    field="divisions",
                    message=f"Unknown division slug: {slug}",
                )
            )
            continue
        if division.id not in seen_ids:
            seen_ids.add(division.id)
            resolved.append(division)
    return resolved


def _apply_member_update(
    *,
    existing: Member,
    display_name: str,
    target_divisions: list[Division],
    role: DivisionRole,
    has_external_id_col: bool,
    target_external_id: str | None,
    has_status_col: bool,
    target_status: MemberStatus | None,
    existing_external_ids: dict[str, uuid.UUID],
    dry_run: bool,
) -> tuple[bool, bool]:
    """Check if an existing member changed and optionally stage updates in-session.

    Returns ``(changed, divisions_changed)``.
    """
    name_changed = existing.display_name != display_name
    target_roles_by_div_id = {div.id: role for div in target_divisions}
    current_roles_by_div_id = {m.division_id: m.role for m in existing.division_memberships}
    divisions_changed = current_roles_by_div_id != target_roles_by_div_id
    ext_changed = has_external_id_col and existing.external_id != target_external_id
    status_changed = (
        has_status_col and target_status is not None and existing.status != target_status
    )

    changed = name_changed or divisions_changed or ext_changed or status_changed
    if not changed or dry_run:
        return changed, divisions_changed

    if name_changed:
        existing.display_name = display_name

    if ext_changed:
        if existing.external_id is not None:
            existing_external_ids.pop(existing.external_id, None)
        existing.external_id = target_external_id
        if target_external_id is not None:
            existing_external_ids[target_external_id] = existing.id

    if status_changed and target_status is not None:
        existing.status = target_status

    existing.updated_at = datetime.now(UTC)
    return True, divisions_changed


async def _sync_member_divisions(
    session: AsyncSession,
    *,
    member: Member,
    target_divisions: list[Division],
    role: DivisionRole,
) -> None:
    """Synchronize an existing member's division memberships without unique-key conflicts."""
    target_roles_by_div_id = {div.id: role for div in target_divisions}
    retained_by_div: dict[uuid.UUID, MemberDivision] = {}

    for membership in list(member.division_memberships):
        if membership.division_id in target_roles_by_div_id:
            membership.role = target_roles_by_div_id[membership.division_id]
            retained_by_div[membership.division_id] = membership
        else:
            member.division_memberships.remove(membership)

    await session.flush()

    for division in target_divisions:
        if division.id not in retained_by_div:
            member.division_memberships.append(
                MemberDivision(
                    member_id=member.id,
                    division_id=division.id,
                    role=role,
                    division=division,
                )
            )


async def import_members_csv(
    session: AsyncSession,
    *,
    csv_text: str,
    dry_run: bool,
    actor: AuthenticatedMember,
) -> CsvImportSummary:
    """Validate and optionally commit a bulk member CSV import with audit logging."""
    cleaned_text = csv_text.lstrip("\ufeff")
    if not cleaned_text.strip():
        raise CsvFormatError("CSV payload is empty")

    delimiter = detect_csv_delimiter(cleaned_text)
    reader = csv.reader(io.StringIO(cleaned_text), delimiter=delimiter)

    header_row: list[str] | None = None
    for row in reader:
        if row and any(cell.strip() for cell in row):
            header_row = row
            break

    if header_row is None:
        raise CsvFormatError("CSV payload is empty")

    headers = [cell.strip().lower() for cell in header_row]
    missing_columns = [col for col in REQUIRED_COLUMNS if col not in headers]
    if missing_columns:
        raise CsvFormatError(f"Missing required CSV columns: {', '.join(missing_columns)}")

    non_empty_headers = [h for h in headers if h]
    if len(non_empty_headers) != len(set(non_empty_headers)):
        raise CsvFormatError("CSV header contains duplicate column names")

    col_idx = {name: idx for idx, name in enumerate(headers) if name}
    has_external_id_col = "external_id" in col_idx
    has_status_col = "status" in col_idx

    divisions_result = await session.execute(select(Division))
    all_divisions = list(divisions_result.scalars().all())
    divisions_by_slug = {div.slug: div for div in all_divisions}
    divisions_by_slug_lower = {div.slug.lower(): div for div in all_divisions}

    members_result = await session.execute(
        select(Member).options(selectinload(Member.division_memberships))
    )
    members_by_email: dict[str, Member] = {}
    existing_external_ids: dict[str, uuid.UUID] = {}
    for member in members_result.scalars().all():
        normalized_email = member.email.strip().lower()
        members_by_email[normalized_email] = member
        if member.external_id:
            existing_external_ids[member.external_id] = member.id

    total_rows = 0
    created_count = 0
    updated_count = 0
    skipped_count = 0
    errors: list[CsvRowError] = []
    seen_emails: set[str] = set()

    for row in reader:
        row_number = reader.line_num
        if not row or not any(cell.strip() for cell in row):
            continue

        total_rows += 1

        def _cell(name: str, current_row: list[str] = row) -> str:
            idx = col_idx.get(name)
            if idx is None or idx >= len(current_row):
                return ""
            return current_row[idx].strip()

        raw_email = _cell("email")
        email = raw_email.lower()
        row_errors_start = len(errors)

        if not email or not EMAIL_REGEX.match(email):
            errors.append(
                CsvRowError(
                    row_number=row_number,
                    field="email",
                    message=f"Invalid email address: '{raw_email}'",
                )
            )
        elif email in seen_emails:
            errors.append(
                CsvRowError(
                    row_number=row_number,
                    field="email",
                    message=f"Duplicate email in CSV: {email}",
                )
            )
            skipped_count += 1
            continue
        else:
            seen_emails.add(email)

        display_name = _cell("display_name")
        if not display_name:
            errors.append(
                CsvRowError(
                    row_number=row_number,
                    field="display_name",
                    message="display_name must not be blank",
                )
            )
        elif len(display_name) > 200:
            errors.append(
                CsvRowError(
                    row_number=row_number,
                    field="display_name",
                    message="display_name exceeds 200 characters",
                )
            )

        raw_role = _cell("role")
        role = DivisionRole.MEMBER
        if raw_role:
            try:
                role = DivisionRole(raw_role.lower())
            except ValueError:
                errors.append(
                    CsvRowError(
                        row_number=row_number,
                        field="role",
                        message=(
                            f"Invalid role '{raw_role}'; "
                            "expected board, division_head, coach, or member"
                        ),
                    )
                )

        target_divisions = _parse_divisions_cell(
            _cell("divisions"),
            row_number=row_number,
            divisions_by_slug=divisions_by_slug,
            divisions_by_slug_lower=divisions_by_slug_lower,
            errors=errors,
        )

        raw_status = _cell("status") if has_status_col else ""
        target_status: MemberStatus | None = None
        if has_status_col and raw_status:
            try:
                target_status = MemberStatus(raw_status.upper())
            except ValueError:
                errors.append(
                    CsvRowError(
                        row_number=row_number,
                        field="status",
                        message=f"Invalid member status: '{raw_status}'",
                    )
                )

        raw_external_id = _cell("external_id") if has_external_id_col else ""
        target_external_id = raw_external_id or None
        if has_external_id_col and target_external_id is not None:
            if len(target_external_id) > 128:
                errors.append(
                    CsvRowError(
                        row_number=row_number,
                        field="external_id",
                        message="external_id exceeds 128 characters",
                    )
                )
            else:
                owner_id = existing_external_ids.get(target_external_id)
                existing_for_email = members_by_email.get(email)
                if owner_id is not None and (
                    existing_for_email is None or owner_id != existing_for_email.id
                ):
                    errors.append(
                        CsvRowError(
                            row_number=row_number,
                            field="external_id",
                            message=f"external_id '{target_external_id}' is already in use",
                        )
                    )

        if len(errors) > row_errors_start:
            continue

        existing_member = members_by_email.get(email)
        if existing_member is None:
            created_count += 1
            if not dry_run:
                new_member = Member(
                    display_name=display_name,
                    email=email,
                    external_id=target_external_id if has_external_id_col else None,
                    is_system_admin=False,
                    status=target_status if target_status is not None else MemberStatus.ACTIVE,
                )
                new_member.division_memberships = [
                    MemberDivision(
                        division_id=division.id,
                        role=role,
                        division=division,
                    )
                    for division in target_divisions
                ]
                session.add(new_member)
                members_by_email[email] = new_member
                if new_member.external_id is not None:
                    existing_external_ids[new_member.external_id] = new_member.id
        else:
            changed, divisions_changed = _apply_member_update(
                existing=existing_member,
                display_name=display_name,
                target_divisions=target_divisions,
                role=role,
                has_external_id_col=has_external_id_col,
                target_external_id=target_external_id,
                has_status_col=has_status_col,
                target_status=target_status,
                existing_external_ids=existing_external_ids,
                dry_run=dry_run,
            )
            if not changed:
                skipped_count += 1
            else:
                updated_count += 1
                if not dry_run and divisions_changed:
                    await _sync_member_divisions(
                        session,
                        member=existing_member,
                        target_divisions=target_divisions,
                        role=role,
                    )

    if not dry_run:
        await session.flush()
        await append_audit_log(
            session,
            actor_id=str(actor.member.id),
            actor_type=actor_type_for_authenticated(actor),
            action="members.csv_imported",
            target_resource="members:bulk",
            metadata_diff={
                "total_rows": total_rows,
                "created_count": created_count,
                "updated_count": updated_count,
                "skipped_count": skipped_count,
                "error_count": len(errors),
            },
        )
        await session.commit()

    return CsvImportSummary(
        dry_run=dry_run,
        delimiter=delimiter,
        total_rows=total_rows,
        created_count=created_count,
        updated_count=updated_count,
        skipped_count=skipped_count,
        errors=errors,
    )
