#!/usr/bin/env python3
"""Checkout service. Calls the payment service and records the outcome.

CHECKOUT_TIMEOUT_SECONDS must be shorter than PAYMENT_DELAY_SECONDS to
demonstrate a timeout. The X-Request-Id header is forwarded unchanged.
"""

import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("CHECKOUT_PORT", "8080"))
TIMEOUT_SECONDS = float(os.environ.get("CHECKOUT_TIMEOUT_SECONDS", "1"))
PAYMENT_URL = os.environ.get("PAYMENT_URL", "http://127.0.0.1:8081/pay")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("checkout")

metrics_lock = threading.Lock()
metrics = {
    "requests_total": 0,
    "success_total": 0,
    "failure_total": 0,
    "latency_ms_sum": 0.0,
    "last_latency_ms": 0.0,
}


def record(success, latency_ms):
    with metrics_lock:
        metrics["requests_total"] += 1
        metrics["success_total"] += int(success)
        metrics["failure_total"] += int(not success)
        metrics["latency_ms_sum"] += latency_ms
        metrics["last_latency_ms"] = latency_ms


def snapshot():
    with metrics_lock:
        total = metrics["requests_total"]
        avg = (metrics["latency_ms_sum"] / total) if total else 0.0
        error_rate = (metrics["failure_total"] / total) if total else 0.0
        return {
            "service": "checkout",
            "requests_total": total,
            "success_total": metrics["success_total"],
            "failure_total": metrics["failure_total"],
            "error_rate": round(error_rate, 3),
            "latency_ms_avg": round(avg, 1),
            "last_latency_ms": round(metrics["last_latency_ms"], 1),
            "timeout_seconds": TIMEOUT_SECONDS,
        }


def call_payment(request_id, order):
    payload = json.dumps(order).encode()
    req = urllib.request.Request(
        PAYMENT_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-Request-Id": request_id,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
        raw = resp.read()
        return resp.status, json.loads(raw.decode() or "{}")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def request_id(self):
        incoming = self.headers.get("X-Request-Id")
        return incoming.strip() if incoming and incoming.strip() else uuid.uuid4().hex

    def send_json(self, status, body, request_id):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Request-Id", request_id)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        request_id = self.request_id()
        if self.path == "/health":
            self.send_json(200, {"status": "ok", "service": "checkout"}, request_id)
            return
        if self.path == "/metrics":
            self.send_json(200, snapshot(), request_id)
            return
        self.send_json(404, {"error": "not found"}, request_id)

    def do_POST(self):
        request_id = self.request_id()
        if self.path != "/checkout":
            self.send_json(404, {"error": "not found"}, request_id)
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            record(False, 0.0)
            log.info(
                "request_id=%s event=request_finish service=checkout path=/checkout "
                "status=400 result=failure latency_ms=0.0",
                request_id,
            )
            self.send_json(400, {"error": "invalid json", "request_id": request_id}, request_id)
            return

        order = {"order_id": body.get("order_id"), "amount": body.get("amount")}
        log.info(
            "request_id=%s event=request_start service=checkout path=/checkout "
            "order_id=%s amount=%s",
            request_id,
            order["order_id"],
            order["amount"],
        )
        log.info(
            "request_id=%s event=payment_call service=checkout url=%s timeout_seconds=%s",
            request_id,
            PAYMENT_URL,
            TIMEOUT_SECONDS,
        )

        started = time.perf_counter()
        try:
            status, payment = call_payment(request_id, order)
        except (TimeoutError, socket.timeout, urllib.error.URLError) as exc:
            latency_ms = (time.perf_counter() - started) * 1000
            reason_exc = getattr(exc, "reason", exc)
            timed_out = isinstance(reason_exc, (TimeoutError, socket.timeout))
            reason = "timeout" if timed_out else "payment_unreachable"
            http_status = 504 if timed_out else 502
            record(False, latency_ms)
            log.info(
                "request_id=%s event=request_finish service=checkout path=/checkout "
                "status=%s result=%s latency_ms=%.1f error=%s",
                request_id,
                http_status,
                reason,
                latency_ms,
                exc,
            )
            self.send_json(
                http_status,
                {"status": "error", "error": reason, "request_id": request_id},
                request_id,
            )
            return

        latency_ms = (time.perf_counter() - started) * 1000
        ok = 200 <= status < 300
        record(ok, latency_ms)
        log.info(
            "request_id=%s event=request_finish service=checkout path=/checkout "
            "status=%s result=%s latency_ms=%.1f",
            request_id,
            200 if ok else 502,
            "success" if ok else "failure",
            latency_ms,
        )
        if not ok:
            self.send_json(
                502,
                {"status": "error", "error": "payment failed", "request_id": request_id},
                request_id,
            )
            return
        self.send_json(
            200,
            {
                "status": "ok",
                "order_id": order["order_id"],
                "amount": order["amount"],
                "payment_status": payment.get("status"),
                "request_id": request_id,
            },
            request_id,
        )

    def log_message(self, fmt, *args):
        return


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    log.info(
        "event=listen service=checkout addr=127.0.0.1:%s timeout_seconds=%s payment_url=%s",
        PORT,
        TIMEOUT_SECONDS,
        PAYMENT_URL,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
