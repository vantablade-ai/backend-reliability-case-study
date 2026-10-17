from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock

from examples.durable_processing import TerminalFailure, recover, source_backoff

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.repo = Mock()
        self.repo.begin.return_value = {"attempts": 2, "attempt_at": NOW.isoformat()}

    def test_deferred_does_no_work(self):
        self.repo.begin.return_value = None
        process = Mock()
        self.assertEqual(recover(self.repo, "task", process), {"deferred": True})
        process.assert_not_called()
        self.repo.finish.assert_not_called()

    def test_success_uses_reserved_attempt_identity(self):
        recover(self.repo, "task", Mock())
        self.repo.finish.assert_called_once_with("task", 2, NOW.isoformat(), "succeeded", None)

    def test_recoverable_error_uses_safe_persisted_code(self):
        recover(self.repo, "task", Mock(side_effect=TimeoutError("synthetic sensitive detail")))
        self.repo.finish.assert_called_once_with(
            "task", 2, NOW.isoformat(), "failed", "storage_unavailable")

    def test_terminal_outcome_is_separate_from_retryable_failure(self):
        recover(self.repo, "task", Mock(side_effect=TerminalFailure()))
        self.assertEqual(self.repo.finish.call_args.args[-2:], ("terminal", "primary_signal_missing"))

    def test_storage_failure_during_settlement_propagates(self):
        self.repo.finish.side_effect = ConnectionError()
        with self.assertRaises(ConnectionError):
            recover(self.repo, "task", Mock())

    def test_crash_leaves_reserved_attempt_unsettled(self):
        # A process termination is not a recoverable Python Exception.
        with self.assertRaises(SystemExit):
            recover(self.repo, "task", Mock(side_effect=SystemExit()))
        self.repo.begin.assert_called_once_with("task")
        self.repo.finish.assert_not_called()

    def test_source_backoff_is_capped_and_honors_provider_deadline(self):
        for failures, seconds in ((1, 60), (2, 120), (6, 1920), (7, 3600), (100, 3600)):
            with self.subTest(failures=failures):
                self.assertEqual(source_backoff(failures, NOW), NOW + timedelta(seconds=seconds))
        deadline = NOW + timedelta(hours=4)
        self.assertEqual(source_backoff(1, NOW, deadline), deadline)
