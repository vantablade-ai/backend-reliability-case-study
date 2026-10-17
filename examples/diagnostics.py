"""Faithful adaptation of a production implementation: finite safe diagnostics.

Reduced code/field allowlists. Event names and allowed field values must be
controlled by the caller; an allowlist alone does not sanitize arbitrary values.
"""

import json

ERROR_CODES = frozenset({
    "primary_signal_missing", "candidate_revision_conflict", "storage_conflict",
    "storage_unavailable", "provider_timeout", "provider_rate_limited",
    "unknown_processing_error",
})
FIELDS = ("source_key", "run_id", "signal_id", "exception_class", "error_code",
          "attempt_count", "http_status", "elapsed_ms", "processing_skipped")


def classify_exception(exc):
    code = getattr(exc, "code", None)
    if code in ERROR_CODES:
        return code
    value = exc.args[0] if exc.args else None
    if isinstance(value, str) and value in ERROR_CODES:
        return value
    if code == "23505":
        return "storage_conflict"
    if code in ("40001", "40P01"):
        return "candidate_revision_conflict"
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return "storage_unavailable"
    return "unknown_processing_error"


def diagnostic(event, **fields):
    return json.dumps({"event": event, **{k: fields[k] for k in FIELDS if k in fields}})
