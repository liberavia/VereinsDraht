"""Security utilities and tamper-evident audit logging."""

from app.security.audit import (
    AUDIT_CSV_COLUMNS,
    GENESIS_HASH,
    AuditVerificationResult,
    append_audit_log,
    compute_entry_hash,
    query_audit_logs,
    serialize_audit_logs_csv,
    verify_audit_chain,
    verify_audit_entries,
)

__all__ = [
    "AUDIT_CSV_COLUMNS",
    "GENESIS_HASH",
    "AuditVerificationResult",
    "append_audit_log",
    "compute_entry_hash",
    "query_audit_logs",
    "serialize_audit_logs_csv",
    "verify_audit_chain",
    "verify_audit_entries",
]
