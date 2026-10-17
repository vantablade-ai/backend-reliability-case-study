"""Faithful adaptation of a production implementation: stable delivery identity.

The SQL creates unique notification rows and claims due deliveries. This function
mirrors the Python send/update boundary, including its limitations: a provider
can accept a request before a crash, and the update checks worker + prior status,
not a per-attempt fencing token. Provider dedupe behavior must be verified apart.
"""

from datetime import timedelta


def deliver(repository, worker_id, sender, now):
    results = []
    for row in repository.claim_notifications(worker_id):
        try:
            result = sender(idempotency_key="notification-" + str(row["id"]))
            sent = result["sent"]
        except Exception:
            sent = False
        update = {
            "status": "sent" if sent else "failed",
            "error_code": None if sent else "email_delivery_failed",
            "next_at": now + timedelta(seconds=min(60 * 2 ** row["attempts"], 3600)),
        }
        results.append(repository.settle_notification(row, worker_id, update))
    return results
