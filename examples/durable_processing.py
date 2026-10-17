"""Faithful adaptation of a production implementation: maintenance orchestration.

begin() durably reserves an attempt before work; finish() checks both the attempt
number and timestamp. A process crash leaves the reservation due after 5 minutes.
Private qualification, lifecycle rules, and notification suppression are omitted.
"""

from datetime import timedelta

from examples.diagnostics import classify_exception


class TerminalFailure(Exception):
    """Synthetic stand-in for RAD's explicit missing-evidence/policy outcomes."""


def recover(repository, task_id, process):
    attempt = repository.begin(task_id)
    if attempt is None:
        return {"deferred": True}
    outcome, code = "succeeded", None
    try:
        process(attempt)
    except TerminalFailure:
        outcome, code = "terminal", "primary_signal_missing"
    except Exception as exc:
        outcome, code = "failed", classify_exception(exc)
    # A failure in finish is allowed to escape: storage has not confirmed settlement.
    return repository.finish(task_id, attempt["attempts"], attempt["attempt_at"], outcome, code)


def source_backoff(failures, now, retry_at=None):
    """RAD's capped scheduler delay; a longer provider deadline takes precedence."""
    delay = min(60 * 2 ** min(max(failures - 1, 0), 6), 3600)
    return max(now + timedelta(seconds=delay), retry_at or now)
