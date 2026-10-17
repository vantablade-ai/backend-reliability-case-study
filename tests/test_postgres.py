"""Real PostgreSQL tests; opt in with an isolated local Unix-socket database.

Never consumes DATABASE_URL or private backend configuration. Refuses remote
hosts, service files, unexpected connection options, and an existing schema.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
from threading import Barrier
import unittest

from examples.durable_processing import recover
from examples.idempotency import ingest
from examples.notifications import deliver
from examples.postgres import Repository

DSN = os.environ.get("CASE_STUDY_TEST_DSN")
SQL = Path(__file__).resolve().parents[1] / "examples" / "reliability.sql"


@unittest.skipUnless(DSN, "CASE_STUDY_TEST_DSN not set; real PostgreSQL not verified")
class PostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        params = conninfo_to_dict(DSN)
        allowed = {"host", "port", "dbname", "user", "connect_timeout"}
        if set(params) - allowed:
            raise ValueError("Only explicit local socket connection options are accepted")
        host = params.get("host", "")
        if not host.startswith("/tmp/") or not Path(host).resolve().is_relative_to("/tmp"):
            raise ValueError("Use a disposable Unix socket directory beneath /tmp")
        if params.get("dbname") != "reliability_case_study_test":
            raise ValueError("Use only the isolated reliability_case_study_test database")
        # libpq accepts ambient service/hostaddr options beyond the explicit DSN.
        # Refuse those defaults rather than risk overriding the local-only gate.
        if any(key.startswith("PG") for key in os.environ):
            raise ValueError("Unset PG* environment variables for the isolated test harness")
        cls.params = dict(params, connect_timeout="5")
        cls.db = psycopg.connect(**cls.params, autocommit=True)
        try:
            if cls.db.execute("SELECT to_regnamespace('reliability_example')").fetchone()[0]:
                raise ValueError("Existing example schema refused; use a fresh test database")
            with cls.db.transaction():
                cls.db.execute(SQL.read_text())
        except BaseException:
            cls.db.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA reliability_example CASCADE")
        cls.db.close()

    def setUp(self):
        self.db.execute("""TRUNCATE reliability_example.signals,reliability_example.sources,
            reliability_example.recovery_tasks,reliability_example.notifications RESTART IDENTITY CASCADE""")
        self.db.execute("INSERT INTO reliability_example.sources(owner_id,id) VALUES ('owner-a','feed')")
        self.repo = Repository(self.db, "owner-a")
        self.lease = {"source_id": "feed", "worker_id": "a"}
        self.observation = {"external_id": "event-1", "material": {"title": "Synthetic update", "state": "current"}}

    def claim(self, worker="a"):
        return self.db.execute(
            "SELECT * FROM reliability_example.claim_sources('owner-a',%s)", (worker,),
        ).fetchall()

    def task(self, pending=True):
        self.db.execute(
            "INSERT INTO reliability_example.recovery_tasks(owner_id,id,pending) VALUES ('owner-a','task',%s)",
            (pending,),
        )

    def enqueue(self, priority="high", policy="v1"):
        return self.db.execute(
            "SELECT reliability_example.enqueue_notification('owner-a','task',%s,%s)", (priority, policy),
        ).fetchone()[0]

    def test_duplicate_skip_and_changed_material_reprocessing(self):
        self.claim()
        calls = []
        self.assertFalse(ingest(self.repo, self.observation, self.lease, calls.append)["skipped"])
        self.assertTrue(ingest(self.repo, self.observation, self.lease, calls.append)["skipped"])
        self.observation["material"]["state"] = "closed"
        self.assertFalse(ingest(self.repo, self.observation, self.lease, calls.append)["skipped"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.db.execute("SELECT count(*),max(revision),max(completed_revision) FROM reliability_example.signals").fetchone(), (1, 1, 1))

    def test_failure_after_persistence_is_retryable(self):
        self.claim()
        def fail(row):
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            ingest(self.repo, self.observation, self.lease, fail)
        self.assertIsNone(self.db.execute("SELECT completed_revision FROM reliability_example.signals").fetchone()[0])
        self.assertTrue(ingest(self.repo, self.observation, self.lease, lambda row: None)["completion_recorded"])

    def test_stale_revision_cannot_certify_new_material(self):
        self.claim()
        old = self.repo.upsert(self.observation, self.lease)["signal"]
        self.observation["material"]["title"] = "Changed synthetic update"
        new = self.repo.upsert(self.observation, self.lease)["signal"]
        self.assertFalse(self.repo.complete(old, self.lease))
        self.assertTrue(self.repo.complete(new, self.lease))

    def test_concurrent_duplicate_upserts_create_one_row(self):
        import psycopg
        self.claim()
        barrier = Barrier(2)
        def upsert(_):
            with psycopg.connect(**self.params, autocommit=True) as connection:
                connection.execute("SET lock_timeout='5s'")
                barrier.wait(timeout=5)
                return Repository(connection, "owner-a").upsert(self.observation, self.lease)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(upsert, range(2)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        self.assertEqual(len({r["signal"]["id"] for r in results}), 1)

    def test_skip_locked_does_not_wait_for_competing_claim(self):
        import psycopg
        with self.db.transaction():
            self.assertEqual(len(self.claim()), 1)
            with psycopg.connect(**self.params, autocommit=True) as other:
                other.execute("SET statement_timeout='2s'")
                self.assertEqual(other.execute(
                    "SELECT * FROM reliability_example.claim_sources('owner-a','b')").fetchall(), [])

    def test_expired_lease_reclaimed_and_old_worker_cannot_write(self):
        self.claim()
        self.db.execute("UPDATE reliability_example.sources SET lease_until=now()-interval '1 second'")
        self.assertEqual(len(self.claim("b")), 1)
        with self.assertRaisesRegex(Exception, "lease_lost"):
            self.repo.upsert(self.observation, self.lease)
        self.assertEqual(self.db.execute("SELECT count(*) FROM reliability_example.signals").fetchone()[0], 0)

    def test_claim_filters_and_owner_isolation(self):
        for field, value in (("enabled", "false"), ("next_at", "now()+interval '1 hour'"),
                             ("backoff_until", "now()+interval '1 hour'")):
            # Field/value strings are fixed test literals, never user input.
            with self.db.transaction(force_rollback=True):
                self.db.execute(f"UPDATE reliability_example.sources SET {field}={value}")
                self.assertEqual(self.claim(), [])
        self.assertEqual(self.db.execute("SELECT * FROM reliability_example.claim_sources('owner-b','b')").fetchall(), [])

    def test_atomic_rollback_covers_signal_and_completion(self):
        self.claim()
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            with self.db.transaction():
                row = self.repo.upsert(self.observation, self.lease)["signal"]
                self.repo.complete(row, self.lease)
                raise RuntimeError("rollback")
        self.assertEqual(self.db.execute("SELECT count(*) FROM reliability_example.signals").fetchone()[0], 0)

    def test_crashed_recovery_is_reserved_then_reclaimable(self):
        self.task()
        first = self.repo.begin("task")
        self.assertIsNone(self.repo.begin("task"))
        self.db.execute("UPDATE reliability_example.recovery_tasks SET next_at=now()-interval '1 second'")
        second = self.repo.begin("task")
        self.assertEqual(second["attempts"], first["attempts"] + 1)
        with self.assertRaisesRegex(Exception, "state_changed"):
            self.repo.finish("task", first["attempts"], first["attempt_at"], "succeeded", None)

    def test_retry_schedule_exhaustion_and_terminal_state(self):
        self.task()
        for attempt, delay in ((1, 300), (2, 900), (3, 3600), (4, 21600), (5, None)):
            before = datetime.now(timezone.utc)
            reserved = self.repo.begin("task")
            result = self.repo.finish("task", reserved["attempts"], reserved["attempt_at"], "failed", "storage_unavailable")
            self.assertEqual(result["attempts"], attempt)
            if delay:
                seconds = (datetime.fromisoformat(result["next_at"]) - before).total_seconds()
                self.assertGreaterEqual(seconds, delay - 1)
                self.assertLess(seconds, delay + 5)
                self.assertIsNone(self.repo.begin("task"))
                self.db.execute("UPDATE reliability_example.recovery_tasks SET next_at=now()-interval '1 second'")
            else:
                self.assertTrue(result["terminal"])
                self.assertFalse(result["pending"])
                self.assertIsNone(result["next_at"])
                self.assertIsNone(self.repo.begin("task"))
        self.assertEqual(self.enqueue(), 0)

    def test_repeated_crashes_exhaust_attempt_budget(self):
        self.task()
        for attempt in range(1, 6):
            self.assertEqual(self.repo.begin("task")["attempts"], attempt)
            self.db.execute("UPDATE reliability_example.recovery_tasks SET next_at=now()-interval '1 second'")
        self.assertIsNone(self.repo.begin("task"))
        self.assertEqual(self.db.execute("SELECT terminal,pending FROM reliability_example.recovery_tasks").fetchone(), (True, False))

    def test_success_resets_retry_budget(self):
        self.task()
        result = recover(self.repo, "task", lambda task: None)
        self.assertEqual(result["attempts"], 0)
        self.assertFalse(result["pending"])
        self.assertIsNone(result["error_code"])
        self.assertIsNotNone(result["attempt_at"])

    def test_wrong_owner_and_stale_attempt_timestamp_are_rejected(self):
        self.task()
        with self.assertRaisesRegex(Exception, "task_missing"):
            Repository(self.db, "owner-b").begin("task")
        row = self.repo.begin("task")
        with self.assertRaisesRegex(Exception, "state_changed"):
            self.repo.finish("task", row["attempts"], "2000-01-01T00:00:00Z", "succeeded", None)

    def test_concurrent_enqueue_deduplicates_across_priority_and_policy(self):
        import psycopg
        self.task(pending=False)
        barrier = Barrier(2)
        def enqueue(index):
            with psycopg.connect(**self.params, autocommit=True) as connection:
                barrier.wait(timeout=5)
                return connection.execute(
                    "SELECT reliability_example.enqueue_notification('owner-a','task',%s,%s)",
                    (f"priority-{index}", f"policy-{index}"),
                ).fetchone()[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(enqueue, range(2))), [0, 2])
        self.assertEqual(self.enqueue(), 0)

    def test_delivery_claim_success_and_no_resend(self):
        self.task(pending=False)
        self.enqueue()
        self.assertEqual(deliver(self.repo, "mail-a", lambda **kw: {"sent": True}, datetime.now(timezone.utc)), [True])
        self.assertEqual(self.repo.claim_notifications("mail-b"), [])
        self.assertEqual(self.db.execute("SELECT status FROM reliability_example.notifications WHERE channel='email'").fetchone()[0], "sent")

    def test_delivery_lease_recovery_and_stale_owner_update(self):
        self.task(pending=False)
        self.enqueue()
        old = self.repo.claim_notifications("mail-a")[0]
        self.assertEqual(self.repo.claim_notifications("mail-b"), [])
        self.db.execute("UPDATE reliability_example.notifications SET lease_until=now()-interval '1 second'")
        self.assertEqual(len(self.repo.claim_notifications("mail-b")), 1)
        self.assertFalse(self.repo.settle_notification(old, "mail-a", {
            "status": "sent", "error_code": None, "next_at": datetime.now(timezone.utc)}))

    def test_expired_notification_and_inactive_subject_are_suppressed(self):
        for mutation in ("UPDATE reliability_example.notifications SET created_at=now()-interval '24 hours'",
                         "UPDATE reliability_example.recovery_tasks SET pending=true"):
            with self.db.transaction(force_rollback=True):
                self.task(pending=False)
                self.enqueue()
                self.db.execute(mutation)
                self.assertEqual(self.repo.claim_notifications("mail-a"), [])
                self.assertEqual(self.db.execute("SELECT status FROM reliability_example.notifications WHERE channel='email'").fetchone()[0], "suppressed")

    def test_delivery_attempt_budget_stops_claims(self):
        self.task(pending=False)
        self.enqueue()
        self.db.execute("UPDATE reliability_example.notifications SET attempts=max_attempts")
        self.assertEqual(self.repo.claim_notifications("mail-a"), [])
