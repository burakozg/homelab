#!/usr/bin/env python3
"""Tests for backup-alert's decision of when to mail."""
import importlib.machinery, importlib.util, unittest
from pathlib import Path

_loader = importlib.machinery.SourceFileLoader("backup_alert", str(Path(__file__).with_name("backup-alert")))
alert = importlib.util.module_from_spec(importlib.util.spec_from_loader("backup_alert", _loader))
_loader.exec_module(alert)

DAY = 24 * 3600


class TestDecide(unittest.TestCase):
    def test_one_bad_run_is_not_an_alert(self):
        mail, state = alert.decide({}, False, 1000)
        self.assertIsNone(mail)
        self.assertEqual(state["bad_runs"], 1)

    def test_second_bad_run_mails_once_then_daily(self):
        _, state = alert.decide({}, False, 1000)
        mail, state = alert.decide(state, False, 2800)
        self.assertEqual(mail, "problem")
        mail, state = alert.decide(state, False, 4600)
        self.assertIsNone(mail)
        mail, _ = alert.decide(state, False, 2800 + DAY)
        self.assertEqual(mail, "problem")

    def test_recovery_is_mailed_only_after_an_alert(self):
        self.assertEqual(alert.decide({"bad_runs": 3, "last_mail": 5}, True, 9), ("recovered", {}))
        self.assertEqual(alert.decide({"bad_runs": 1, "last_mail": None}, True, 9), (None, {}))

    def test_subject_names_what_failed(self):
        results = [{"name": "A", "ok": True, "detail": ""}, {"name": "B", "ok": False, "detail": "old"}]
        subject, body = alert.compose("problem", results)
        self.assertTrue(subject.endswith(": B"))
        self.assertIn("FAILED  B: old", body)


if __name__ == "__main__":
    unittest.main()
