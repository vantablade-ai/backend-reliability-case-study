import json
import unittest

from examples.diagnostics import classify_exception, diagnostic


class DiagnosticsTests(unittest.TestCase):
    def test_unknown_exception_text_never_becomes_error_code(self):
        self.assertEqual(classify_exception(RuntimeError("synthetic-private-body")), "unknown_processing_error")

    def test_sqlstates_are_classified(self):
        for code, expected in (("23505", "storage_conflict"), ("40001", "candidate_revision_conflict"),
                               ("40P01", "candidate_revision_conflict")):
            exc = RuntimeError()
            exc.code = code
            self.assertEqual(classify_exception(exc), expected)

    def test_known_provider_error_retains_its_code(self):
        self.assertEqual(classify_exception(RuntimeError("provider_timeout")), "provider_timeout")

    def test_only_allowed_fields_are_serialized(self):
        value = diagnostic("processing_failed", signal_id="synthetic-1", error_code="unknown_processing_error",
                           body="synthetic-private-body", authorization="synthetic-credential")
        self.assertNotIn("synthetic-private", value)
        self.assertNotIn("synthetic-credential", value)
        self.assertEqual(json.loads(value), {"event": "processing_failed", "signal_id": "synthetic-1",
                                            "error_code": "unknown_processing_error"})
