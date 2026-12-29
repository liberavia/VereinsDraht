"""FastAPI authentication and role-based access control (RBAC) dependencies."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import get_db_session
from app.models.auth_token import AuthToken, TokenType
from app.models.division import DivisionRole
from app.models.member import Member, MemberDivision, MemberStatus
from app.security.tokens import lookup_valid_token

http_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedMember:
    """Authenticated club member context with eagerly loaded division roles."""

    member: Member
    session_token: AuthToken
    division_roles: dict[uuid.UUID, DivisionRole]
    division_slug_roles: dict[str, DivisionRole]

    @classmethod
    def from_member(
        cls,
        *,
        member: Member,
        session_token: AuthToken,
    ) -> AuthenticatedMember:
        """Build an AuthenticatedMember context from an eagerly loaded Member ORM instance."""
        division_roles: dict[uuid.UUID, DivisionRole] = {}
        division_slug_roles: dict[str, DivisionRole] = {}

        for membership in member.division_memberships:
            division_roles[membership.division_id] = membership.role
            if membership.division is not None:
                division_slug_roles[membership.division.slug] = membership.role

        return cls(
            member=member,
            session_token=session_token,
            division_roles=division_roles,
            division_slug_roles=division_slug_roles,
        )

    def is_board_anywhere(self) -> bool:
        """Return True if the member holds the BOARD role in at least one division."""
        return any(role == DivisionRole.BOARD for role in self.division_roles.values())

    def is_division_head_anywhere(self) -> bool:
        """Return True if the member holds the DIVISION_HEAD role in at least one division."""
        return any(role == DivisionRole.DIVISION_HEAD for role in self.division_roles.values())

    def division_ids_with_roles(
        self,
        roles: set[DivisionRole] | frozenset[DivisionRole],
    ) -> set[uuid.UUID]:
        """Return the set of division IDs where the member holds one of the given roles."""
        return {
            division_id
            for division_id, role in self.division_roles.items()
            if role in roles
        }

    def has_division_role(
        self,
        division_id: uuid.UUID,
        roles: set[DivisionRole] | frozenset[DivisionRole],
    ) -> bool:
        """Return True if the member holds one of the allowed roles in the given division."""
        role = self.division_roles.get(division_id)
        return role is not None and role in roles


DIVISION_MANAGEMENT_ROLES: frozenset[DivisionRole] = frozenset(
    {DivisionRole.DIVISION_HEAD, DivisionRole.COACH}
)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_member(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(http_bearer)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthenticatedMember:
    """Authenticate a Bearer session token and verify the member account is ACTIVE."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials.strip()
    ):
        raise _unauthorized("Missing or invalid bearer token")

    token_record = await lookup_valid_token(
        session,
        raw_token=credentials.credentials,
        expected_type=TokenType.SESSION,
        consume=False,
    )
    if token_record is None or token_record.member_id is None:
        raise _unauthorized("Invalid, expired, or revoked session token")

    stmt = (
        select(Member)
        .options(selectinload(Member.division_memberships).selectinload(MemberDivision.division))
        .where(Member.id == token_record.member_id)
    )
    result = await session.execute(stmt)
    member = result.scalar_one_or_none()

    if member is None or member.status != MemberStatus.ACTIVE:
        raise _unauthorized("Member account is not active")

    return AuthenticatedMember.from_member(member=member, session_token=token_record)


async def require_system_admin(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
) -> AuthenticatedMember:
    """Require the authenticated member to be a system administrator."""
    if not current.member.is_system_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System administrator privileges required",
        )
    return current


async def require_board_or_admin(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
) -> AuthenticatedMember:
    """Require the authenticated member to be a system admin or hold a BOARD role."""
    if not (current.member.is_system_admin or current.is_board_anywhere()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Board or system administrator privileges required",
        )
    return current


def require_division_role(
    allowed_roles: set[DivisionRole],
    *,
    allow_global_board: bool = True,
) -> Callable[..., Awaitable[AuthenticatedMember]]:
    """Build a FastAPI dependency enforcing division-scoped roles on ``division_id``."""
    allowed = frozenset(allowed_roles)

    async def _require_division_role(
        division_id: uuid.UUID,
        current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    ) -> AuthenticatedMember:
        if current.member.is_system_admin:
            return current
        if allow_global_board and current.is_board_anywhere():
            return current
        if current.has_division_role(division_id, allowed):
            return current
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient role permissions for this division",
        )

    return _require_division_role
