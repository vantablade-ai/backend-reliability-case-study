import unittest
from unittest.mock import Mock

from examples.idempotency import ingest


class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.row = {"id": 1, "revision": 0}
        self.repo = Mock()
        self.repo.upsert.return_value = {
            "signal": self.row, "created": False, "processing_required": False,
        }
        self.repo.complete.return_value = True
        self.process = Mock()
        self.lease = {"source_id": "feed", "worker_id": "worker-a"}

    def test_completed_duplicate_skips_work_and_notification_callback(self):
        result = ingest(self.repo, {}, self.lease, self.process)
        self.assertTrue(result["skipped"])
        self.process.assert_not_called()
        self.repo.complete.assert_not_called()

    def test_new_changed_and_incomplete_observations_process(self):
        for created, required in ((True, True), (False, True)):
            with self.subTest(created=created):
                self.repo.upsert.return_value.update(created=created, processing_required=required)
                result = ingest(self.repo, {}, self.lease, self.process)
                self.assertFalse(result["skipped"])
                self.assertTrue(result["completion_recorded"])
                self.repo.complete.assert_called_with(self.row, self.lease)

    def test_processing_failure_does_not_mark_complete(self):
        self.repo.upsert.return_value["processing_required"] = True
        self.process.side_effect = RuntimeError("synthetic failure")
        with self.assertRaises(RuntimeError):
            ingest(self.repo, {}, self.lease, self.process)
        self.repo.complete.assert_not_called()

    def test_explicit_ingestion_without_lease_keeps_strict_processing(self):
        self.assertFalse(ingest(self.repo, {}, None, self.process)["skipped"])
        self.process.assert_called_once_with(self.row)

    def test_stale_completion_is_not_reported_as_recorded(self):
        self.repo.upsert.return_value["processing_required"] = True
        self.repo.complete.return_value = False
        self.assertFalse(ingest(self.repo, {}, self.lease, self.process)["completion_recorded"])

    def test_work_finishes_before_completion_is_requested(self):
        events = []
        self.repo.upsert.return_value["processing_required"] = True
        self.repo.complete.side_effect = lambda *args: events.append("complete") or True
        ingest(self.repo, {}, self.lease, lambda row: events.append("process"))
        self.assertEqual(events, ["process", "complete"])
