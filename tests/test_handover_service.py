import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from app.errors import BusinessError, Conflict
from app.handover.logic import COMPLETED, WITHDRAWN
from app.handover.service import HandoverService

SESSION = "evening-class"
NEW_ROOM = "新版教室"
OLD_ROOM = "旧版教室"


class HandoverCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="handover-tests-")
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "handover.sqlite3"
        self.service = HandoverService(self.db)
        self.service.seed_evening(SESSION)

    def report(self):
        return self.service.report(SESSION)

    def receipt(self, room, sheet, state, key, actor="aide-1"):
        return self.service.record_receipt(
            actor, {"session": SESSION, "room": room, "sheet_no": sheet, "state": state}, key)


class SeedAndReportTests(HandoverCase):
    def test_seed_counts_and_pending_layout(self):
        report = self.report()
        self.assertEqual(report["old_withdrawn_sheets"], 1)
        self.assertEqual(report["new_withdrawn_sheets"], 1)
        by_room = {row["room"]: row for row in report["rooms"]}
        self.assertEqual(by_room[OLD_ROOM]["pending_sheets"], 0)
        self.assertEqual(by_room[NEW_ROOM]["pending_sheets"], 1)
        self.assertTrue(report["pending"])
        self.assertEqual(report["pending_room_version"], "new")

    def test_difference_is_nonzero_within_tolerance(self):
        from fractions import Fraction
        exact = float((Fraction(1, 2001) - Fraction(1, 2000)) * 100)
        report = self.report()
        self.assertNotEqual(report["difference_pp"], 0.0)
        self.assertLess(abs(report["difference_pp"] - exact), 1e-6)

    def test_flip_and_wait_before_final_sheet(self):
        report = self.report()
        self.assertTrue(report["flips"])
        self.assertEqual(report["completion_higher_room"], OLD_ROOM)
        self.assertEqual(report["withdrawal_higher_room"], NEW_ROOM)
        self.assertEqual(report["departure"], "wait")
        self.assertIsNone(report["target_room"])


class ReceiptTests(HandoverCase):
    def test_completed_final_sheet_keeps_old_room_higher(self):
        result = self.receipt(NEW_ROOM, 2001, COMPLETED, "final-2001")
        self.assertTrue(result["recorded"])
        report = self.report()
        self.assertEqual(report["new_withdrawn_sheets"], 1)
        self.assertEqual(report["old_withdrawn_sheets"], 1)
        self.assertEqual(report["higher_room"], OLD_ROOM)
        self.assertFalse(report["pending"])
        self.assertEqual(report["departure"], "now")
        self.assertEqual(report["target_room"], OLD_ROOM)

    def test_withdrawn_final_sheet_makes_new_room_higher(self):
        self.receipt(NEW_ROOM, 2001, WITHDRAWN, "final-2001")
        report = self.report()
        self.assertEqual(report["new_withdrawn_sheets"], 2)
        self.assertEqual(report["old_withdrawn_sheets"], 1)
        self.assertEqual(report["higher_room"], NEW_ROOM)
        self.assertEqual(report["departure"], "now")
        self.assertEqual(report["target_room"], NEW_ROOM)
        self.assertFalse(report["flips"])

    def test_retry_same_withdrawal_applies_once(self):
        payload = {"session": SESSION, "room": NEW_ROOM, "sheet_no": 2001,
                   "state": WITHDRAWN}
        first = self.service.record_receipt("aide-1", payload, "retry-key")
        second = self.service.record_receipt("aide-1", payload, "retry-key")
        self.assertTrue(first["recorded"])
        self.assertFalse(second["recorded"])
        self.assertFalse(second["stored"])
        report = self.report()
        self.assertEqual(report["new_withdrawn_sheets"], 2)  # 不是 3

    def test_same_key_different_content_conflicts(self):
        self.receipt(NEW_ROOM, 2001, WITHDRAWN, "same-key")
        with self.assertRaises(BusinessError):
            self.receipt(NEW_ROOM, 2001, COMPLETED, "same-key")

    def test_same_sheet_conflicting_state_conflicts(self):
        self.receipt(NEW_ROOM, 2001, COMPLETED, "k1")
        with self.assertRaises(Conflict):
            self.receipt(NEW_ROOM, 2001, WITHDRAWN, "k2")

    def test_sheet_out_of_issued_range_rejected(self):
        with self.assertRaises(BusinessError):
            self.receipt(NEW_ROOM, 2002, WITHDRAWN, "bad")
        with self.assertRaises(BusinessError):
            self.receipt(OLD_ROOM, 0, WITHDRAWN, "bad2")

    def test_invalid_state_rejected(self):
        with self.assertRaises(BusinessError):
            self.receipt(NEW_ROOM, 2001, "abandoned", "bad3")

    def test_unknown_room_rejected(self):
        with self.assertRaises(BusinessError):
            self.receipt("不存在的教室", 1, WITHDRAWN, "bad4")

    def test_report_version_advances_per_receipt(self):
        before = self.report()["report_version"]
        self.receipt(NEW_ROOM, 2001, WITHDRAWN, "v")
        after = self.report()["report_version"]
        self.assertEqual(after, before + 1)


class ConcurrencyTests(HandoverCase):
    def test_concurrent_identical_retries_share_one_effect(self):
        workers = 8
        gate = Barrier(workers)
        payload = {"session": SESSION, "room": NEW_ROOM, "sheet_no": 2001,
                   "state": WITHDRAWN}

        def send(_):
            gate.wait(timeout=5)
            return self.service.record_receipt("aide-1", payload, "shared-retry")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(send, range(workers)))
        recorded = sum(1 for r in results if r["recorded"])
        self.assertEqual(recorded, 1)
        self.assertEqual(self.report()["new_withdrawn_sheets"], 2)

    def test_concurrent_readers_see_consistent_snapshot(self):
        # 两位老师同时反复查阅；每次读到的报告内部计数与比例差必须自洽。
        errors = []

        def reader(_):
            for _ in range(50):
                report = self.report()
                counts = {row["room"]: row["withdrawn_sheets"]
                          for row in report["rooms"]}
                if counts[OLD_ROOM] != report["old_withdrawn_sheets"]:
                    errors.append("旧版计数不一致")
                if counts[NEW_ROOM] != report["new_withdrawn_sheets"]:
                    errors.append("新版计数不一致")

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(reader, range(4)))
        self.assertEqual(errors, [])

    def test_readers_aligned_before_and_after_receipt(self):
        before = self.report()
        self.assertEqual(before["new_withdrawn_sheets"], 1)
        self.receipt(NEW_ROOM, 2001, WITHDRAWN, "flip")
        after = self.report()
        # 任何老师在回执后的同一交班结果里，都看到 2 张退练与正向比例差。
        self.assertEqual(after["new_withdrawn_sheets"], 2)
        self.assertGreater(after["difference_pp"], 0)


class OpenSessionTests(HandoverCase):
    def test_reopen_with_same_definition_is_idempotent(self):
        again = self.service.seed_evening(SESSION)
        self.assertTrue(again["idempotent"])
        self.assertEqual(self.report()["new_withdrawn_sheets"], 1)

    def test_reopen_with_different_issued_conflicts(self):
        rooms = [
            {"room": OLD_ROOM, "version": "old", "issued": 10, "receipts": {}},
            {"room": NEW_ROOM, "version": "new", "issued": 11,
             "pending_final": True, "receipts": {}},
        ]
        with self.assertRaises(Conflict):
            self.service.open_session(SESSION, rooms)

    def test_two_pending_finals_rejected(self):
        rooms = [
            {"room": OLD_ROOM, "version": "old", "issued": 10,
             "pending_final": True, "receipts": {}},
            {"room": NEW_ROOM, "version": "new", "issued": 11,
             "pending_final": True, "receipts": {}},
        ]
        with self.assertRaises(BusinessError):
            self.service.open_session("other-session", rooms)

    def test_missing_room_layout_rejected(self):
        rooms = [{"room": "a", "version": "old", "issued": 10, "receipts": {}}]
        with self.assertRaises(BusinessError):
            self.service.open_session("lonely", rooms)


if __name__ == "__main__":
    unittest.main()
