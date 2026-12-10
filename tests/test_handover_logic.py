import unittest
from fractions import Fraction

from app.errors import BusinessError
from app.handover.logic import (
    COMPLETED,
    DEPART_NOW,
    DEPART_WAIT,
    NEW_VERSION,
    OLD_VERSION,
    WITHDRAWN,
    Room,
    build_report,
    difference_pp,
    pick_higher,
)


def make_rooms(old_receipts=None, new_receipts=None, old_issued=2000, new_issued=2001):
    old = Room("旧版教室", OLD_VERSION, old_issued, dict(old_receipts or {}))
    new = Room("新版教室", NEW_VERSION, new_issued, dict(new_receipts or {}))
    return old, new


class RateTests(unittest.TestCase):
    def test_rates_are_exact_fractions(self):
        old, new = make_rooms({1: WITHDRAWN}, {1: WITHDRAWN})
        self.assertEqual(old.rate(), Fraction(1, 2000))
        self.assertEqual(new.rate(), Fraction(1, 2001))

    def test_difference_is_not_zero_despite_equal_counts(self):
        # 退练单数相同（各 1 张），但领单量不同，比例差绝不能显示为零。
        old, new = make_rooms({1: WITHDRAWN}, {1: WITHDRAWN})
        exact = float((Fraction(1, 2001) - Fraction(1, 2000)) * 100)
        self.assertNotEqual(difference_pp(new.rate(), old.rate()), 0.0)
        self.assertLess(abs(difference_pp(new.rate(), old.rate()) - exact), 1e-12)

    def test_withdrawn_counted_once_per_sheet_even_with_many_actions(self):
        # 一张单上几个动作都退练，回执仍只有一条，只算一张退练单。
        receipts = {7: WITHDRAWN}  # 单号 7 的练习单，内含多个动作，状态只存一次
        old, new = make_rooms(receipts, receipts)
        self.assertEqual(old.withdrawn_count(), 1)
        self.assertEqual(new.withdrawn_count(), 1)

    def test_completed_sheets_are_not_withdrawals(self):
        old, new = make_rooms(
            {1: WITHDRAWN, 2: COMPLETED, 3: COMPLETED},
            {1: WITHDRAWN, 2: COMPLETED})
        self.assertEqual(old.withdrawn_count(), 1)
        self.assertEqual(new.withdrawn_count(), 1)
        self.assertEqual(old.returned_count(), 3)


class PendingFinalTests(unittest.TestCase):
    def seed_pending(self):
        # 旧版交齐（1 退 + 1999 完成）；新版差末单（1 退 + 1999 完成）。
        old_receipts = {1: WITHDRAWN, **{n: COMPLETED for n in range(2, 2001)}}
        new_receipts = {1: WITHDRAWN, **{n: COMPLETED for n in range(2, 2001)}}
        return make_rooms(old_receipts, new_receipts)

    def test_pending_final_flips_the_higher_room(self):
        old, new = self.seed_pending()
        report = build_report("s", old, new, 4001, NEW_VERSION)
        # 末单报完成：退练分子不变，较高班仍是旧版。
        self.assertEqual(report["completion_higher_room"], "旧版教室")
        # 末单报退练：新版分子 +1，较高班翻成新版。
        self.assertEqual(report["withdrawal_higher_room"], "新版教室")
        self.assertTrue(report["flips"])

    def test_flip_means_wait_without_target(self):
        old, new = self.seed_pending()
        report = build_report("s", old, new, 4001, NEW_VERSION)
        self.assertEqual(report["departure"], DEPART_WAIT)
        self.assertIsNone(report["target_room"])
        self.assertTrue(report["pending"])

    def test_no_pending_final_means_depart_now_to_current_higher(self):
        # 末单已收齐（报退练）：新版 2 张退练，比例更高且不会再翻转。
        old_receipts = {1: WITHDRAWN, **{n: COMPLETED for n in range(2, 2001)}}
        new_receipts = {1: WITHDRAWN, 2001: WITHDRAWN,
                        **{n: COMPLETED for n in range(2, 2001)}}
        old, new = make_rooms(old_receipts, new_receipts)
        report = build_report("s", old, new, 4002, None)
        self.assertEqual(report["higher_room"], "新版教室")
        self.assertFalse(report["flips"])
        self.assertEqual(report["departure"], DEPART_NOW)
        self.assertEqual(report["target_room"], "新版教室")
        self.assertFalse(report["pending"])

    def test_completion_scenario_keeps_old_room_higher(self):
        old, new = self.seed_pending()
        report = build_report("s", old, new, 4001, NEW_VERSION)
        self.assertEqual(report["completion_higher_room"], report["higher_room"])
        self.assertEqual(report["higher_room"], "旧版教室")

    def test_withdrawal_difference_matches_exact_value(self):
        old_receipts = {1: WITHDRAWN, **{n: COMPLETED for n in range(2, 2001)}}
        new_receipts = {1: WITHDRAWN, 2001: WITHDRAWN,
                        **{n: COMPLETED for n in range(2, 2001)}}
        old, new = make_rooms(old_receipts, new_receipts)
        report = build_report("s", old, new, 4002, None)
        exact = float((Fraction(2, 2001) - Fraction(1, 2000)) * 100)
        self.assertLess(abs(report["difference_pp"] - exact), 1e-12)
        self.assertLess(abs(report["difference_pp"] - exact), 1e-6)

    def test_pending_on_old_room_uses_old_room_hypothesis(self):
        # 旧版持有待收末单：退练情景只让旧版分子 +1，新版已交齐保持不变。
        old = Room("旧版教室", OLD_VERSION, 5, {1: WITHDRAWN})
        new = Room("新版教室", NEW_VERSION, 5, {1: WITHDRAWN, 2: COMPLETED,
                                                3: COMPLETED, 4: COMPLETED, 5: COMPLETED})
        report = build_report("s", old, new, 1, OLD_VERSION)
        self.assertEqual(report["withdrawal_higher_room"], "旧版教室")
        self.assertTrue(report["flips"])

    def test_equal_rates_have_no_higher_room(self):
        old = Room("a", OLD_VERSION, 10, {1: WITHDRAWN})
        new = Room("b", NEW_VERSION, 10, {1: WITHDRAWN})
        self.assertIsNone(pick_higher(old, new, old.rate(), new.rate()))
        report = build_report("s", old, new, 1, None)
        self.assertIsNone(report["higher_room"])
        self.assertEqual(report["departure"], DEPART_NOW)

    def test_invalid_version_layout_rejected(self):
        old = Room("a", NEW_VERSION, 10, {})
        new = Room("b", NEW_VERSION, 10, {})
        with self.assertRaises(BusinessError):
            build_report("s", old, new, 1)

    def test_invalid_pending_room_version_rejected(self):
        old, new = make_rooms({1: WITHDRAWN}, {1: WITHDRAWN})
        with self.assertRaises(BusinessError):
            build_report("s", old, new, 1, "sideways")


if __name__ == "__main__":
    unittest.main()
