"""Faithful adaptation of a production implementation: revision-aware ingestion.

The repository's upsert and completion operations are atomic PostgreSQL calls.
See reliability.sql. The callback stands in for private assessment + notification
creation; persisting an observation alone does not certify successful processing.
"""


def ingest(repository, observation, lease, process):
    stored = repository.upsert(observation, lease)
    row = stored["signal"]
    if lease and not stored["created"] and stored["processing_required"] is False:
        return {"skipped": True, "completion_recorded": False}

    # Exceptions deliberately leave this revision incomplete and retryable.
    process(row)
    completed = repository.complete(row, lease)
    # RAD calls completion but does not surface its boolean; this example does.
    return {"skipped": False, "completion_recorded": completed}
