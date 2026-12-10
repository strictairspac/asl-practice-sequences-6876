"""交班簿的 SQLite 存储。

沿用主库的 WAL + 显式事务风格，但使用独立的表名，避免与文档检索库耦合。
``handover_receipts`` 的主键是 (session, room, sheet_no)，同一张单的退练回执
无论重试多少次都只落一条，从存储层保证「一张单只算一张退练单」。
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.errors import BusinessError, Unavailable
from app.jsoncodec import digest, dump, load

HANDOVER_SCHEMA = """
CREATE TABLE IF NOT EXISTS handover_sessions (
    session TEXT NOT NULL,
    room TEXT NOT NULL,
    version TEXT NOT NULL CHECK(version IN ('old','new')),
    issued INTEGER NOT NULL CHECK(issued > 0),
    pending_final INTEGER NOT NULL DEFAULT 0 CHECK(pending_final IN (0,1)),
    PRIMARY KEY (session, room),
    UNIQUE (session, version)
);
CREATE TABLE IF NOT EXISTS handover_receipts (
    session TEXT NOT NULL,
    room TEXT NOT NULL,
    sheet_no INTEGER NOT NULL CHECK(sheet_no > 0),
    state TEXT NOT NULL CHECK(state IN ('completed','withdrawn')),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (session, room, sheet_no)
);
CREATE TABLE IF NOT EXISTS handover_requests (
    actor TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    response TEXT NOT NULL,
    PRIMARY KEY (actor, key)
);
CREATE INDEX IF NOT EXISTS handover_receipt_room
    ON handover_receipts(session, room, sheet_no);
"""


class HandoverStore:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=4)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=4000")
        return db

    def initialize(self):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with self.transaction(write=True, prepare=True) as db:
            for statement in HANDOVER_SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)

    @contextmanager
    def transaction(self, write=False, prepare=False):
        try:
            db = self.connect()
        except sqlite3.Error as error:
            raise Unavailable("交班簿数据库无法打开") from error
        try:
            if prepare:
                db.execute("PRAGMA journal_mode=WAL")
            # 读事务用 BEGIN 取得快照；写事务用 BEGIN IMMEDIATE 串行化并发回执。
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except sqlite3.OperationalError as error:
            db.rollback()
            raise Unavailable("交班簿数据库繁忙或不可用") from error
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()


def idempotent(db, actor, key, action, payload, operation):
    """与 journal.once 同语义：同 actor+key 重放返回同一结果，换内容则冲突。

    返回 ``(result, stored)``，``stored=False`` 表示命中了早先的回执，
    本次重试没有再产生任何业务变化。
    """
    if not key or not isinstance(key, str) or not key.strip() or len(key) > 96:
        raise BusinessError("回执必须携带 1–96 字符的幂等键")
    identity = digest([action, payload])
    saved = db.execute(
        "SELECT fingerprint,response FROM handover_requests WHERE actor=? AND key=?",
        (actor, key)).fetchone()
    if saved is not None:
        if saved["fingerprint"] != identity:
            raise BusinessError("幂等键已用于不同内容的回执")
        # 重放早先响应：本次重试没有产生任何业务变化。
        cached = load(saved["response"])
        cached["recorded"] = False
        return cached, False
    result = operation()
    db.execute("INSERT INTO handover_requests VALUES (?,?,?,?)",
               (actor, key, identity, dump(result)))
    return result, True
