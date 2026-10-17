from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock

from examples.notifications import deliver

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.repo = Mock()
        self.repo.claim_notifications.return_value = [{"id": 7, "attempts": 1, "status": "pending"}]
        self.repo.settle_notification.return_value = True

    def test_success_is_settled(self):
        sender = Mock(return_value={"sent": True})
        self.assertEqual(deliver(self.repo, "a", sender, NOW), [True])
        sender.assert_called_once_with(idempotency_key="notification-7")
        self.assertEqual(self.repo.settle_notification.call_args.args[-1]["status"], "sent")

    def test_retry_reuses_identity_after_ambiguous_provider_acceptance(self):
        sender = Mock(side_effect=[TimeoutError(), {"sent": True}])
        deliver(self.repo, "a", sender, NOW)
        self.repo.claim_notifications.return_value[0].update(attempts=2, status="failed")
        deliver(self.repo, "b", sender, NOW + timedelta(minutes=2))
        self.assertEqual(sender.call_args_list[0], sender.call_args_list[1])

    def test_transport_failure_and_negative_result_schedule_retry(self):
        for sender in (Mock(side_effect=TimeoutError()), Mock(return_value={"sent": False})):
            deliver(self.repo, "a", sender, NOW)
            update = self.repo.settle_notification.call_args.args[-1]
            self.assertEqual(update["status"], "failed")
            self.assertEqual(update["error_code"], "email_delivery_failed")
            self.assertEqual(update["next_at"], NOW + timedelta(seconds=120))

    def test_no_claims_means_no_send(self):
        self.repo.claim_notifications.return_value = []
        sender = Mock()
        self.assertEqual(deliver(self.repo, "a", sender, NOW), [])
        sender.assert_not_called()

    def test_failed_conditional_update_is_visible(self):
        self.repo.settle_notification.return_value = False
        self.assertEqual(deliver(self.repo, "a", Mock(return_value={"sent": True}), NOW), [False])
