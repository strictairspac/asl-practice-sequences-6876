"""交班簿的 HTTP 路由与 ThreadingHTTPServer 接入。"""
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import socket
from threading import BoundedSemaphore

from app.access import authenticate
from app.errors import BusinessError, Unauthenticated
from app.jsoncodec import dump
from app.protocol import read_body, target

LOG = logging.getLogger("handover.http")


def dispatch_get(service, actor, path, query):
    if path == "/handover/healthz":
        return {"status": "ok"}
    if path == "/handover/report":
        # 查阅只需 viewer 权限；session 缺省为晚课场次。
        actor.require("search")
        return service.report(query.get("session", "evening-class"))
    raise BusinessError("交班簿没有该查询接口", )


def dispatch_post(service, actor, path, payload, key):
    # 收单/开班属于写入，只有 editor 与 publisher 可做；viewer 只能查阅。
    actor.require("edit")
    if path == "/handover/open":
        return service.open_session(payload.get("session"), payload.get("rooms"))
    if path == "/handover/receipt":
        return service.record_receipt(actor.name, payload, key)
    raise BusinessError("交班簿没有该写入接口")


class HandoverHandler(BaseHTTPRequestHandler):
    server_version = "HandoverHTTP"
    sys_version = ""

    def __init__(self, *args, service, tokens, **kwargs):
        self.service, self.tokens = service, tokens
        super().__init__(*args, **kwargs)

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, format, *args):
        LOG.debug("%s %s", self.command, args[1] if len(args) > 1 else "")

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def handle_request(self):
        status = 200
        try:
            path, query = target(self.path)
            if self.command == "GET" and path == "/handover/healthz":
                result = self.service_status()
            else:
                actor = authenticate(self.headers.get("Authorization"), self.tokens)
                key = self.headers.get("Idempotency-Key", "")
                if self.command == "GET":
                    result = dispatch_get(self.service, actor, path, query)
                else:
                    result = dispatch_post(self.service, actor, path,
                                           read_body(self), key)
        except BusinessError as error:
            status = error.status
            result = error.body()
        except socket.timeout:
            status = 408
            result = {"error": "timeout", "message": "Request timed out"}
        except Exception:
            LOG.exception("交班簿请求处理失败")
            status = 500
            result = {"error": "internal_error", "message": "Request failed"}
        body = dump(result).encode("utf-8") + b"\n"
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == Unauthenticated.status:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        self.wfile.write(body)

    def service_status(self):
        return {"status": "ok"}


class HandoverServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, handler):
        # 两位老师/教室同时查阅，4 个名额足以覆盖两班各两位并发读者。
        self.slots = BoundedSemaphore(24)
        super().__init__(address, handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


def create_handover_server(address, service, tokens):
    return HandoverServer(address, partial(HandoverHandler, service=service, tokens=tokens))
