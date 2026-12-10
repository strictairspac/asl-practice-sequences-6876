"""交班簿命令行入口：

    python3 -m app.handover.cli demo [--db PATH]
    python3 -m app.handover.cli seed [--session S] [--db PATH]
    python3 -m app.handover.cli report [--session S] [--db PATH]
    python3 -m app.handover.cli receipt --room ROOM --sheet N --state STATE [--key K]
    python3 -m app.handover.cli serve [--host H] [--port P]
"""
import argparse
import json
import logging
import os
import signal
import sys
from pathlib import Path

from app.access import cli_actor, from_environment
from app.errors import BusinessError
from app.handover.http import create_handover_server
from app.handover.logic import COMPLETED, WITHDRAWN
from app.handover.service import HandoverService
from app.jsoncodec import dump, load, object_value

DEFAULT_SESSION = "evening-class"


def stop_server(_signum, _frame):
    raise KeyboardInterrupt


def build_parser():
    parser = argparse.ArgumentParser(prog="python3 -m app.handover.cli",
                                     description="晚课交班簿：退练比例与巡课安排")
    parser.add_argument("--db", default=os.environ.get("HANDOVER_DB", "data/handover.sqlite3"))
    parser.add_argument("--session", default=DEFAULT_SESSION)
    parser.add_argument("--actor", default="handover-aide")
    parser.add_argument("--role", choices=("editor", "publisher", "viewer"), default="publisher")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("seed", "report", "demo"):
        commands.add_parser(name)
    receipt = commands.add_parser("receipt", help="登记一张练习单的回执")
    receipt.add_argument("--room", required=True)
    receipt.add_argument("--sheet", required=True, type=int)
    receipt.add_argument("--state", required=True, choices=(COMPLETED, WITHDRAWN))
    receipt.add_argument("--key", required=True, help="幂等键，断线重试时保持不变")
    open_cmd = commands.add_parser("open", help="按 JSON 描述开班")
    open_cmd.add_argument("input")
    serve = commands.add_parser("serve", help="启动交班簿 HTTP 服务")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8010, type=int)
    return parser


def demo(database):
    """跑通题目完整时序，并断言老师核对的每一项。"""
    # demo 需要可重复的干净起点：把库放进独立临时目录，结束即清理。
    import tempfile
    from pathlib import Path as _Path
    workdir = tempfile.TemporaryDirectory(prefix="handover-demo-")
    database = str(_Path(workdir.name) / "handover.sqlite3")
    service = HandoverService(database)
    service.seed_evening(DEFAULT_SESSION)

    before = service.report(DEFAULT_SESSION)
    # 断线重试：同一张单的退练回执发两次，只能生效一次。
    retry_payload = {"session": DEFAULT_SESSION, "room": "新版教室",
                     "sheet_no": 2001, "state": WITHDRAWN}
    first = service.record_receipt("demo-aide", retry_payload, "retry-2001")
    second = service.record_receipt("demo-aide", retry_payload, "retry-2001")
    after = service.report(DEFAULT_SESSION)

    from fractions import Fraction
    exact_now = float((Fraction(1, 2001) - Fraction(1, 2000)) * 100)
    exact_withdrawal = float((Fraction(2, 2001) - Fraction(1, 2000)) * 100)
    try:
        checks = {
            "旧版退练单数为1": before["old_withdrawn_sheets"] == 1,
            "新版当前退练单数为1": before["new_withdrawn_sheets"] == 1,
            # 修复点：比例差不再显示为零，而是一个很小的负百分点。
            "当前比例差非零且为负": before["difference_pp"] < 0
            and abs(before["difference_pp"] - exact_now) < 1e-12,
            # 老师要求误差不超过 0.000001 个百分点。
            "比例差误差不超过0.000001个百分点": abs(
                before["difference_pp"] - exact_now) <= 1e-6,
            "入账后比例差精确": abs(after["difference_pp"] - exact_withdrawal) < 1e-12,
            "末单完成时较高班为旧版": before["completion_higher_room"] == "旧版教室",
            "末单退练时较高班为新版": before["withdrawal_higher_room"] == "新版教室",
            "当前差别会翻转": before["flips"] is True,
            "翻转前等齐再出发": before["departure"] == "wait" and before["target_room"] is None,
            # 断线重试：同一张单的退练只生效一次，第二次原样回放且不再落库。
            "重试只生效一次": (first["recorded"] is True and first["stored"] is True
                              and second["recorded"] is False and second["stored"] is False),
            "迟到入账后新版两张退练": after["new_withdrawn_sheets"] == 2,
            "旧版仍为一张": after["old_withdrawn_sheets"] == 1,
            "入账后较高班为新版": after["higher_room"] == "新版教室",
            "入账后立即派往新版": (after["departure"] == "now"
                              and after["target_room"] == "新版教室"),
        }
        return {"passed": all(checks.values()), "checks": checks,
                "before": before, "receipt_retry": second, "after": after}
    finally:
        workdir.cleanup()


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    try:
        if args.command == "demo":
            result = demo(args.db)
            print(dump(result))
            return 0 if result["passed"] else 2
        service = HandoverService(args.db)
        if args.command == "seed":
            result = service.seed_evening(args.session)
        elif args.command == "report":
            result = service.report(args.session)
        elif args.command == "receipt":
            actor = cli_actor(args.actor, args.role)
            payload = {"session": args.session, "room": args.room,
                       "sheet_no": args.sheet, "state": args.state}
            result = service.record_receipt(actor.name, payload, args.key)
        elif args.command == "open":
            raw = sys.stdin.buffer.read() if args.input == "-" else Path(args.input).read_bytes()
            body = object_value(load(raw))
            result = service.open_session(body.get("session", args.session), body.get("rooms"))
        elif args.command == "serve":
            tokens = from_environment()
            with create_handover_server((args.host, args.port), service, tokens) as server:
                print(dump({"status": "listening", "port": server.server_port}), flush=True)
                previous = signal.signal(signal.SIGTERM, stop_server)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    return None
                finally:
                    signal.signal(signal.SIGTERM, previous)
        else:  # pragma: no cover - argparse 已保证
            raise BusinessError("未知命令")
        print(dump(result))
    except BusinessError as error:
        print(dump(error.body()), file=sys.stderr)
        return 2
    except (ValueError, OSError) as error:
        print(dump({"error": "configuration", "message": str(error)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
