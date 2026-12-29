"""Only the local denial event. No owner UI or active Codex input."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import windows_review
import withdraw


class LocalReviewTime(unittest.TestCase):
    def test_missing_origin_never_loads_a_native_window(self):
        with patch.object(windows_review, "_entry", side_effect=AssertionError("unexpected module load")):
            for field in ("cancelled", "until", "process", "pipe"):
                request = dict(cancelled=1, until=1, process=1, pipe=1)
                for missing in (None, False, -1, 0, "1", 2**64):
                    with self.subTest(field=field, value=missing):
                        request[field] = missing
                        self.assertFalse(windows_review.request_review("x", "y", **request))

    @unittest.skipUnless(os.name == "nt", "Windows request lifetime")
    def test_deadline_does_not_restart_at_the_window(self):
        with patch.object(withdraw, "EVENT", "Local\\ReviewTest-" + uuid.uuid4().hex):
            api = withdraw.kernel()
            before = api.GetTickCount64()
            with withdraw.watching() as check:
                event, until = check()
                self.assertTrue(event)
                self.assertLessEqual(before + 120000, until)
                self.assertLessEqual(until, api.GetTickCount64() + 120000)
                self.assertEqual((event, until), check())
                with patch.object(withdraw.time, "monotonic", return_value=withdraw.time.monotonic() + 121):
                    with self.assertRaises(withdraw.Unavailable):
                        check()
                withdraw.interrupt()
                with self.assertRaises(withdraw.Unavailable):
                    check()


if __name__ == "__main__":
    unittest.main()
