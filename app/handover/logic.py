"""交班簿的纯业务计算。

所有比例都用 :class:`fractions.Fraction` 精确推导，避免整数相除被截断成零，
也避免浮点比较导致「哪一班退练比例较高」判错。对外展示时才转成浮点百分点，
转换误差远小于题目要求的 0.000001 个百分点。
"""
from dataclasses import dataclass, field
from fractions import Fraction

from app.errors import BusinessError

# 一张练习单的回执状态。PENDING 只用于开班描述，不入库、不进 receipts。
PENDING = "pending"
COMPLETED = "completed"
WITHDRAWN = "withdrawn"
RECEIPT_STATES = frozenset({COMPLETED, WITHDRAWN})

# 巡课助教的出发时点。
DEPART_NOW = "now"          # 立即出发，赶开场手形指导
DEPART_WAIT = "wait"        # 等末单收齐（约五分钟），串联动作时进班

OLD_VERSION = "old"
NEW_VERSION = "new"

# 老师核对用的中文列名。
LABELS = {
    "session": "交班场次",
    "rooms": "两间教室",
    "room": "教室",
    "version": "教材版本",
    "issued_sheets": "领单量",
    "withdrawn_sheets": "退练单数",
    "withdrawal_rate_pct": "退练比例(%)",
    "difference_pp": "相差百分点",
    "higher_room": "较高班",
    "departure": "出发时点",
    "target_room": "目的班",
    "completion_higher_room": "末单报完成时较高班",
    "withdrawal_higher_room": "末单报退练时较高班",
    "flips": "末单退练是否翻转较高班",
    "pending_sheets": "尚未收齐的单",
    "report_version": "交班结果版本",
}


@dataclass(frozen=True)
class Room:
    """一间教室的领单与已交回回执。

    ``receipts`` 只保存已交回的单（sheet_no -> state）；未交回的单不落任何
    记录，由 ``issued - len(receipts)`` 推导，因此绝不会被误算成退练。
    """

    room: str
    version: str
    issued: int
    receipts: dict = field(default_factory=dict)

    def withdrawn_count(self):
        # 同一张单上即便多个动作退练也只有一条回执，天然按单去重。
        return sum(1 for state in self.receipts.values() if state == WITHDRAWN)

    def returned_count(self):
        return len(self.receipts)

    def pending_count(self):
        return self.issued - len(self.receipts)

    def rate(self):
        """当前退练比例（精确分数，0–1）。"""
        if self.issued <= 0:
            raise BusinessError("领单量必须为正")
        return Fraction(self.withdrawn_count(), self.issued)

    def rate_if(self, state):
        """假设下一张未交回的单按 ``state`` 交回时的退练比例。"""
        count = self.withdrawn_count() + (1 if state == WITHDRAWN else 0)
        return Fraction(count, self.issued)


def rate_pct(rate):
    """分数比例转百分数（浮点，仅用于展示）。"""
    return float(rate * 100)


def difference_pp(new_rate, old_rate):
    """新版相对旧版的退练比例差，单位：百分点。"""
    return float((new_rate - old_rate) * 100)


def pick_higher(old_room, new_room, old_rate, new_rate):
    """返回退练比例较高的教室代号；相等时返回 None。"""
    if new_rate > old_rate:
        return new_room.room
    if old_rate > new_rate:
        return old_room.room
    return None


def _room_view(room):
    return {
        "room": room.room,
        "version": room.version,
        "issued_sheets": room.issued,
        "withdrawn_sheets": room.withdrawn_count(),
        "pending_sheets": room.pending_count(),
        "withdrawal_rate_pct": rate_pct(room.rate()),
    }


def build_report(session, old_room, new_room, report_version, pending_room_version=None):
    """生成一份自洽的交班结果快照。

    读路径在同一个事务里调用本函数，因此同一次交班结果内的退练单数、
    比例差和巡课安排永远互相对得上。

    ``pending_room_version`` 指明哪一间教室还持有「待收的末单」；只有这间教室
    会参与末单完成/退练的情景分析，另一间已交齐的教室在两种情景里都不变。
    """
    if old_room.version != OLD_VERSION or new_room.version != NEW_VERSION:
        raise BusinessError("交班簿需要一间旧版教室和一间新版教室")
    for room in (old_room, new_room):
        if room.returned_count() > room.issued:
            raise BusinessError(f"{room.room} 的回执数超过领单量")
    if pending_room_version not in (None, OLD_VERSION, NEW_VERSION):
        raise BusinessError("待收末单只能属于 old 或 new 教室")

    old_rate = old_room.rate()
    new_rate = new_room.rate()
    current_higher = pick_higher(old_room, new_room, old_rate, new_rate)

    # 末单报完成：任何班的退练分子都不变，因此完成情景的较高班就是当前较高班。
    completion_higher = current_higher
    withdrawal_higher = current_higher

    if pending_room_version == NEW_VERSION:
        # 新版末单若报退练，新版分子 +1，旧版已交齐保持不变。
        withdrawal_higher = pick_higher(
            old_room, new_room, old_rate, new_room.rate_if(WITHDRAWN))
    elif pending_room_version == OLD_VERSION:
        withdrawal_higher = pick_higher(
            old_room, new_room, old_room.rate_if(WITHDRAWN), new_rate)
    flips = completion_higher != withdrawal_higher

    if not flips:
        # 差别不会翻转：立即出发到当前较高班，赶得上开场手形指导。
        departure = DEPART_NOW
        target_room = current_higher
    else:
        # 差别会翻转：现在派谁都可能派错，等末单收齐再出发。
        departure = DEPART_WAIT
        target_room = None

    return {
        "session": session,
        "report_version": report_version,
        "labels": LABELS,
        "rooms": [_room_view(old_room), _room_view(new_room)],
        "old_withdrawn_sheets": old_room.withdrawn_count(),
        "new_withdrawn_sheets": new_room.withdrawn_count(),
        "difference_pp": difference_pp(new_rate, old_rate),
        "higher_room": current_higher,
        "departure": departure,
        "target_room": target_room,
        "completion_higher_room": completion_higher,
        "withdrawal_higher_room": withdrawal_higher,
        "flips": flips,
        "pending": pending_room_version is not None,
        "pending_room_version": pending_room_version,
    }
