"""Faithful adaptation of a production implementation: owner-scoped RPC access.

Direct psycopg calls replace RAD's Supabase/PostgREST transport for local testing.
Each call must commit before Python starts provider work. Use autocommit=True.
"""

class Repository:
    def __init__(self, connection, owner):
        if not connection.autocommit:
            raise ValueError("Autocommit is required for durable attempt reservations")
        self.connection = connection
        self.owner = owner

    def upsert(self, observation, lease):
        from psycopg.types.json import Jsonb
        return self.connection.execute(
            "SELECT reliability_example.upsert_signal(%s,%s,%s,%s,%s)",
            (self.owner, lease["source_id"], lease["worker_id"],
             observation["external_id"], Jsonb(observation["material"])),
        ).fetchone()[0]

    def complete(self, row, lease):
        return self.connection.execute(
            "SELECT reliability_example.complete_signal(%s,%s,%s,%s,%s)",
            (self.owner, lease["source_id"], lease["worker_id"], row["id"], row["revision"]),
        ).fetchone()[0]

    def begin(self, task_id):
        return self.connection.execute(
            "SELECT reliability_example.begin_recovery(%s,%s)", (self.owner, task_id),
        ).fetchone()[0]

    def finish(self, task_id, attempt, at, outcome, error):
        return self.connection.execute(
            "SELECT reliability_example.finish_recovery(%s,%s,%s,%s,%s,%s)",
            (self.owner, task_id, attempt, at, outcome, error),
        ).fetchone()[0]

    def claim_notifications(self, worker):
        from psycopg.rows import dict_row
        with self.connection.cursor(row_factory=dict_row) as cursor:
            return cursor.execute(
                "SELECT * FROM reliability_example.claim_notifications(%s,%s)",
                (self.owner, worker),
            ).fetchall()

    def settle_notification(self, row, worker, update):
        # Matches RAD's conditional update. This does not check lease expiry or
        # attempt identity; do not describe it as full per-attempt fencing.
        return self.connection.execute(
            """UPDATE reliability_example.notifications
               SET status=%s,error_code=%s,next_at=%s,lease_owner=NULL,lease_until=NULL
               WHERE owner_id=%s AND id=%s AND lease_owner=%s AND status=%s
               RETURNING id""",
            (update["status"], update["error_code"], update["next_at"],
             self.owner, row["id"], worker, row["status"]),
        ).fetchone() is not None
