#!/usr/bin/env python3
"""Payment service called by checkout.

Set PAYMENT_DELAY_SECONDS longer than the checkout timeout to force a timeout.
Set it back to 0 and restart this process to recover.
"""

import json
import logging
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PAYMENT_PORT", "8081"))
DELAY_SECONDS = float(os.environ.get("PAYMENT_DELAY_SECONDS", "0"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("payment")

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
            "service": "payment",
            "requests_total": total,
            "success_total": metrics["success_total"],
            "failure_total": metrics["failure_total"],
            "error_rate": round(error_rate, 3),
            "latency_ms_avg": round(avg, 1),
            "last_latency_ms": round(metrics["last_latency_ms"], 1),
            "delay_seconds": DELAY_SECONDS,
        }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def request_id(self):
        return self.headers.get("X-Request-Id", "unknown")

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
            self.send_json(200, {"status": "ok", "service": "payment"}, request_id)
            return
        if self.path == "/metrics":
            self.send_json(200, snapshot(), request_id)
            return
        self.send_json(404, {"error": "not found"}, request_id)

    def do_POST(self):
        request_id = self.request_id()
        if self.path != "/pay":
            self.send_json(404, {"error": "not found"}, request_id)
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            record(False, 0.0)
            log.info(
                "request_id=%s event=request_finish service=payment path=/pay "
                "status=400 result=failure latency_ms=0.0",
                request_id,
            )
            self.send_json(400, {"error": "invalid json", "request_id": request_id}, request_id)
            return

        log.info(
            "request_id=%s event=request_start service=payment path=/pay "
            "order_id=%s amount=%s delay_seconds=%s",
            request_id,
            body.get("order_id"),
            body.get("amount"),
            DELAY_SECONDS,
        )
        started = time.perf_counter()
        if DELAY_SECONDS > 0:
            time.sleep(DELAY_SECONDS)
        latency_ms = (time.perf_counter() - started) * 1000
        record(True, latency_ms)
        log.info(
            "request_id=%s event=request_finish service=payment path=/pay "
            "status=200 result=success latency_ms=%.1f",
            request_id,
            latency_ms,
        )
        try:
            self.send_json(
                200,
                {
                    "status": "paid",
                    "order_id": body.get("order_id"),
                    "amount": body.get("amount"),
                    "request_id": request_id,
                },
                request_id,
            )
        except (BrokenPipeError, ConnectionResetError):
            log.info(
                "request_id=%s event=client_disconnected service=payment "
                "path=/pay latency_ms=%.1f",
                request_id,
                latency_ms,
            )

    def log_message(self, fmt, *args):
        return


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    log.info(
        "event=listen service=payment addr=127.0.0.1:%s delay_seconds=%s",
        PORT,
        DELAY_SECONDS,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
