"""交班簿服务：开班登记、回执收取与交班结果读取。"""
from app.errors import BusinessError, Conflict
from app.handover import logic
from app.handover.logic import (
    COMPLETED,
    NEW_VERSION,
    OLD_VERSION,
    PENDING,
    RECEIPT_STATES,
    WITHDRAWN,
    Room,
)
from app.handover.store import HandoverStore, idempotent
from app.jsoncodec import integer, text


class HandoverService:
    def __init__(self, database):
        self.store = HandoverStore(database)
        self.store.initialize()

    # ---- 开班与预置回执 -------------------------------------------------

    def open_session(self, session, rooms):
        """登记一次交班的两间教室及领单量，可顺带登记已交回的回执。

        每个教室描述支持 ``pending_final``：为 True 表示该教室还有一张待收的
        末单（不在 receipts 里）。同一交班至多一间教室有待收末单。
        """
        session = text(session, "session", 80)
        if not isinstance(rooms, list) or len(rooms) != 2:
            raise BusinessError("交班簿必须登记两间教室")
        versions = sorted(item.get("version") for item in rooms)
        if versions != [NEW_VERSION, OLD_VERSION]:
            raise BusinessError("两间教室必须分别为 old 与 new 版本")
        pending_versions = [item["version"] for item in rooms if item.get("pending_final")]
        if len(pending_versions) > 1:
            raise BusinessError("同一交班至多一间教室持有待收末单")

        normalized = []
        for item in rooms:
            room = text(item.get("room"), "room", 80)
            version = item["version"]
            issued = integer(item.get("issued"), "issued", 1, 2_000_000)
            receipts = {}
            for raw_no, state in (item.get("receipts") or {}).items():
                try:
                    sheet_no = integer(int(raw_no), "sheet_no", 1, issued)
                except (TypeError, ValueError) as error:
                    raise BusinessError("receipts 的单号必须是正整数") from error
                if state == PENDING:
                    continue  # 未交回的单不落记录
                if state not in RECEIPT_STATES:
                    raise BusinessError("state 只能是 completed 或 withdrawn")
                receipts[sheet_no] = state
            if len(receipts) + (1 if item.get("pending_final") else 0) > issued:
                raise BusinessError(f"{room} 的回执数超过领单量")
            normalized.append((room, version, issued,
                               1 if item.get("pending_final") else 0, receipts))

        with self.store.transaction(write=True) as db:
            existing = db.execute(
                "SELECT room,version,issued,pending_final FROM handover_sessions "
                "WHERE session=? ORDER BY room", (session,)).fetchall()
            if existing:
                current = sorted((row["room"], row["version"], row["issued"],
                                  row["pending_final"]) for row in existing)
                asked = sorted((r, v, i, p) for (r, v, i, p, _) in normalized)
                if current != asked:
                    raise Conflict("该交班场次已按不同教室或领单量开班")
                return {"session": session, "opened": len(existing), "idempotent": True}
            for room, version, issued, pending_final, receipts in normalized:
                db.execute(
                    "INSERT INTO handover_sessions"
                    "(session,room,version,issued,pending_final) VALUES (?,?,?,?,?)",
                    (session, room, version, issued, pending_final))
                for sheet_no, state in receipts.items():
                    self._insert_receipt(db, session, room, issued, sheet_no, state)
        return {"session": session, "opened": len(normalized), "idempotent": False}

    def seed_evening(self, session="evening-class"):
        """题目场景。

        旧版教室：2000 张全部交回，其中 1 张退练、1999 张完成。
        新版教室：领 2001 张，已交回 2000 张（1 张退练、1999 张完成），
        第 2001 张是待收末单，可能报完成也可能报退练。
        """
        old_receipts = {1: WITHDRAWN, **{no: COMPLETED for no in range(2, 2001)}}
        new_receipts = {1: WITHDRAWN, **{no: COMPLETED for no in range(2, 2001)}}
        rooms = [
            {"room": "旧版教室", "version": OLD_VERSION, "issued": 2000,
             "pending_final": False, "receipts": old_receipts},
            {"room": "新版教室", "version": NEW_VERSION, "issued": 2001,
             "pending_final": True, "receipts": new_receipts},
        ]
        return self.open_session(session, rooms)

    # ---- 收取回执 -------------------------------------------------------

    def record_receipt(self, actor, payload, key):
        session = text(payload.get("session"), "session", 80)
        room = text(payload.get("room"), "room", 80)
        sheet_no = integer(payload.get("sheet_no"), "sheet_no", 1, 2_000_000)
        state = text(payload.get("state"), "state", 20)
        if state not in RECEIPT_STATES:
            raise BusinessError("state 只能是 completed 或 withdrawn")

        with self.store.transaction(write=True) as db:
            row = self._room_row(db, session, room)
            issued, pending_final = row["issued"], row["pending_final"]

            def apply():
                # 主键冲突 = 同一张单重复回执（断线重试）。同状态重放幂等，
                # 不同状态（例如先完成后退练）明确冲突，绝不重复计数。
                existing = db.execute(
                    "SELECT state FROM handover_receipts WHERE session=? AND room=? AND sheet_no=?",
                    (session, room, sheet_no)).fetchone()
                if existing is not None:
                    if existing["state"] != state:
                        raise Conflict("该练习单已登记不同状态的回执")
                    return {"session": session, "room": room, "sheet_no": sheet_no,
                            "state": existing["state"], "recorded": False}
                self._insert_receipt(db, session, room, issued, sheet_no, state)
                # 待收末单一旦交回，该教室不再有未收单。
                if pending_final:
                    db.execute(
                        "UPDATE handover_sessions SET pending_final=0 "
                        "WHERE session=? AND room=?", (session, room))
                return {"session": session, "room": room, "sheet_no": sheet_no,
                        "state": state, "recorded": True}

            result, stored = idempotent(db, actor, key, "handover-receipt",
                                        {k: payload[k] for k in ("session", "room",
                                                                 "sheet_no", "state")},
                                        apply)
            # 版本号是读取时的派生信息，不进幂等缓存，保证断线重试也对齐当前结果。
            result["report_version"] = self._report_version(db, session)
            result["stored"] = stored
            return result

    # ---- 读取交班结果 ---------------------------------------------------

    def report(self, session="evening-class"):
        session = text(session, "session", 80)
        # 单个只读事务 = 一份 WAL 快照；并发老师看到的退练单数与比例差必然一致。
        with self.store.transaction() as db:
            rows = db.execute(
                "SELECT room,version,issued,pending_final FROM handover_sessions "
                "WHERE session=?", (session,)).fetchall()
            if len(rows) != 2:
                raise BusinessError("交班场次不存在或教室不完整")
            rooms = {}
            pending_room_version = None
            for row in rows:
                receipts = {
                    item["sheet_no"]: item["state"]
                    for item in db.execute(
                        "SELECT sheet_no,state FROM handover_receipts WHERE session=? AND room=?",
                        (session, row["room"]))}
                rooms[row["version"]] = Room(row["room"], row["version"],
                                             row["issued"], receipts)
                if row["pending_final"]:
                    pending_room_version = row["version"]
            version = self._report_version(db, session)
            return logic.build_report(session, rooms[OLD_VERSION], rooms[NEW_VERSION],
                                      version, pending_room_version)

    # ---- 内部辅助 -------------------------------------------------------

    @staticmethod
    def _room_row(db, session, room):
        row = db.execute(
            "SELECT issued,pending_final FROM handover_sessions WHERE session=? AND room=?",
            (session, room)).fetchone()
        if row is None:
            raise BusinessError("交班场次或教室不存在")
        return row

    @staticmethod
    def _insert_receipt(db, session, room, issued, sheet_no, state):
        if state == PENDING:
            return
        if state not in RECEIPT_STATES:
            raise BusinessError("state 只能是 completed 或 withdrawn")
        if not 1 <= sheet_no <= issued:
            raise BusinessError("单号超出该教室领单量")
        db.execute(
            "INSERT INTO handover_receipts(session,room,sheet_no,state) VALUES (?,?,?,?)",
            (session, room, sheet_no, state))

    @staticmethod
    def _report_version(db, session):
        # 每落一张回执版本号 +1，让老师能分辨自己看到的是哪一次交班结果。
        return 1 + db.execute(
            "SELECT COUNT(*) FROM handover_receipts WHERE session=?", (session,)).fetchone()[0]
