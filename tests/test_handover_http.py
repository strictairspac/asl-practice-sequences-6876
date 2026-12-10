import http.client
import json
import tempfile
import unittest
from pathlib import Path
from threading import Thread

from app.access import Actor
from app.handover.http import create_handover_server

VIEW_TOKEN = "handover-viewer-token-local-0001"
EDIT_TOKEN = "handover-editor-token-local-0002"
PUBLISH_TOKEN = "handover-publisher-token-local-003"

VIEWER = Actor("handover-viewer", "viewer")
EDITOR = Actor("handover-editor", "editor")
PUBLISHER = Actor("handover-publisher", "publisher")


class HandoverHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="handover-http-")
        self.addCleanup(self.tmp.cleanup)
        # 延迟导入，避免在模块顶部固化服务构造。
        from app.handover.service import HandoverService
        self.service = HandoverService(Path(self.tmp.name) / "handover.sqlite3")
        self.service.seed_evening()
        tokens = {VIEW_TOKEN: VIEWER, EDIT_TOKEN: EDITOR, PUBLISH_TOKEN: PUBLISHER}
        self.server = create_handover_server(("127.0.0.1", 0), self.service, tokens)
        self.thread = Thread(target=self.server.serve_forever,
                             kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, verb, path, token=None, body=None, key=None):
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        if key:
            headers["Idempotency-Key"] = key
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request(verb, path, json.dumps(body) if body is not None else None, headers)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def test_health_is_public(self):
        status, body = self.request("GET", "/handover/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")

    def test_report_requires_authentication(self):
        status, body = self.request("GET", "/handover/report")
        self.assertEqual(status, 401)
        self.assertIn("error", body)

    def test_viewer_can_read_report(self):
        status, report = self.request("GET", "/handover/report", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(report["old_withdrawn_sheets"], 1)
        self.assertEqual(report["new_withdrawn_sheets"], 1)
        self.assertTrue(report["flips"])
        self.assertEqual(report["completion_higher_room"], "旧版教室")
        self.assertEqual(report["withdrawal_higher_room"], "新版教室")

    def test_receipt_flow_and_retry_over_http(self):
        payload = {"session": "evening-class", "room": "新版教室",
                   "sheet_no": 2001, "state": "withdrawn"}
        status, first = self.request("POST", "/handover/receipt", EDIT_TOKEN, payload,
                                     key="retry-http")
        self.assertEqual(status, 200)
        self.assertTrue(first["recorded"])
        status, second = self.request("POST", "/handover/receipt", EDIT_TOKEN, payload,
                                      key="retry-http")
        self.assertEqual(status, 200)
        self.assertFalse(second["recorded"])
        _, report = self.request("GET", "/handover/report", VIEW_TOKEN)
        self.assertEqual(report["new_withdrawn_sheets"], 2)
        self.assertEqual(report["higher_room"], "新版教室")

    def test_viewer_cannot_post_receipt(self):
        payload = {"session": "evening-class", "room": "新版教室",
                   "sheet_no": 2001, "state": "completed"}
        status, body = self.request("POST", "/handover/receipt", VIEW_TOKEN, payload,
                                    key="denied")
        self.assertEqual(status, 403)
        self.assertIn("error", body)

    def test_receipt_without_idempotency_key_is_rejected(self):
        payload = {"session": "evening-class", "room": "新版教室",
                   "sheet_no": 2001, "state": "completed"}
        status, body = self.request("POST", "/handover/receipt", EDIT_TOKEN, payload)
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
