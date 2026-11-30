# Checkout and Payment

## Running both services

Python 3 only. No packages to install.

Terminal 1, payment (port 8081):

```bash
python3 payment_service.py
```

Terminal 2, checkout (port 8080):

```bash
python3 checkout_service.py
```

Checkout calls `http://127.0.0.1:8081/pay` and waits 1 second (`CHECKOUT_TIMEOUT_SECONDS`). Payment delay defaults to 0 (`PAYMENT_DELAY_SECONDS`). Leave checkout running. Stop payment and start it again to change the delay.

Delay longer than the checkout timeout:

```bash
PAYMENT_DELAY_SECONDS=3 python3 payment_service.py
```

Delay removed:

```bash
python3 payment_service.py
```

Each service prints request logs to its terminal. Counts and latency are at `http://127.0.0.1:8080/metrics` and `http://127.0.0.1:8081/metrics`. Send `X-Request-Id` on the checkout call. Checkout forwards that same id to payment.

## Architecture

```mermaid
flowchart LR
  Client -->|"POST /checkout\nX-Request-Id"| Checkout["Checkout :8080\nlogs, latency, success/failure"]
  Checkout -->|"POST /pay\nsame X-Request-Id"| Payment["Payment :8081\nlogs, latency, success/failure"]
```

## Successful request

Payment started with no delay. Checkout was running with a 1 second timeout.

```bash
curl -sS -D - -H 'Content-Type: application/json' -H 'X-Request-Id: trace-success-001' \
  -d '{"order_id":"order-1001","amount":42.50}' http://127.0.0.1:8080/checkout
```

```text
HTTP/1.0 200 OK
Server: BaseHTTP/0.6 Python/3.9.6
Date: Mon, 30 Nov 2026 23:25:45 GMT
Content-Type: application/json
Content-Length: 119
X-Request-Id: trace-success-001

{"status": "ok", "order_id": "order-1001", "amount": 42.5, "payment_status": "paid", "request_id": "trace-success-001"}
```

Checkout log:

```text
2026-11-30 15:25:45,132 INFO request_id=trace-success-001 event=request_start service=checkout path=/checkout order_id=order-1001 amount=42.5
2026-11-30 15:25:45,132 INFO request_id=trace-success-001 event=payment_call service=checkout url=http://127.0.0.1:8081/pay timeout_seconds=1.0
2026-11-30 15:25:45,135 INFO request_id=trace-success-001 event=request_finish service=checkout path=/checkout status=200 result=success latency_ms=3.0
```

Payment log:

```text
2026-11-30 15:25:45,135 INFO request_id=trace-success-001 event=request_start service=payment path=/pay order_id=order-1001 amount=42.5 delay_seconds=0.0
2026-11-30 15:25:45,135 INFO request_id=trace-success-001 event=request_finish service=payment path=/pay status=200 result=success latency_ms=0.0
```

Checkout metrics after this request:

```text
{"service": "checkout", "requests_total": 1, "success_total": 1, "failure_total": 0, "error_rate": 0.0, "latency_ms_avg": 3.0, "last_latency_ms": 3.0, "timeout_seconds": 1.0}
```

## Timeout failure

Payment was restarted with `PAYMENT_DELAY_SECONDS=3`. Checkout was not restarted. The same checkout process handled the timed-out call and the health check after it.

```bash
curl -sS -D - -H 'Content-Type: application/json' -H 'X-Request-Id: trace-timeout-001' \
  -d '{"order_id":"order-2002","amount":18.00}' http://127.0.0.1:8080/checkout
```

```text
HTTP/1.0 504 Gateway Timeout
Server: BaseHTTP/0.6 Python/3.9.6
Date: Mon, 30 Nov 2026 23:25:46 GMT
Content-Type: application/json
Content-Length: 74
X-Request-Id: trace-timeout-001

{"status": "error", "error": "timeout", "request_id": "trace-timeout-001"}
```

Health check immediately after the timeout:

```text
HTTP/1.0 200 OK
Server: BaseHTTP/0.6 Python/3.9.6
Date: Mon, 30 Nov 2026 23:25:46 GMT
Content-Type: application/json
Content-Length: 39
X-Request-Id: d18f31b185184f2a9ca9e01fd2cfc86d

{"status": "ok", "service": "checkout"}
```

## Failure logs and metrics

Checkout log (`trace-timeout-001`, stopped at the 1 second timeout):

```text
2026-11-30 15:25:45,842 INFO request_id=trace-timeout-001 event=request_start service=checkout path=/checkout order_id=order-2002 amount=18.0
2026-11-30 15:25:45,842 INFO request_id=trace-timeout-001 event=payment_call service=checkout url=http://127.0.0.1:8081/pay timeout_seconds=1.0
2026-11-30 15:25:46,843 INFO request_id=trace-timeout-001 event=request_finish service=checkout path=/checkout status=504 result=timeout latency_ms=1000.3 error=timed out
```

Payment log (same `trace-timeout-001`, finished about 3 seconds later):

```text
2026-11-30 15:25:45,843 INFO request_id=trace-timeout-001 event=request_start service=payment path=/pay order_id=order-2002 amount=18.0 delay_seconds=3.0
2026-11-30 15:25:48,848 INFO request_id=trace-timeout-001 event=request_finish service=payment path=/pay status=200 result=success latency_ms=3005.0
```

Checkout metrics after the failure:

```text
{"service": "checkout", "requests_total": 2, "success_total": 1, "failure_total": 1, "error_rate": 0.5, "latency_ms_avg": 501.7, "last_latency_ms": 1000.3, "timeout_seconds": 1.0}
```

Payment metrics while the delay was still set:

```text
{"service": "payment", "requests_total": 1, "success_total": 1, "failure_total": 0, "error_rate": 0.0, "latency_ms_avg": 3005.0, "last_latency_ms": 3005.0, "delay_seconds": 3.0}
```

## Recovery

Payment was stopped and started again with no delay. Checkout was still the same process, so its counters kept the earlier failure.

```bash
curl -sS -D - -H 'Content-Type: application/json' -H 'X-Request-Id: trace-recover-001' \
  -d '{"order_id":"order-3003","amount":10.00}' http://127.0.0.1:8080/checkout
```

```text
HTTP/1.0 200 OK
Server: BaseHTTP/0.6 Python/3.9.6
Date: Mon, 30 Nov 2026 23:25:50 GMT
Content-Type: application/json
Content-Length: 119
X-Request-Id: trace-recover-001

{"status": "ok", "order_id": "order-3003", "amount": 10.0, "payment_status": "paid", "request_id": "trace-recover-001"}
```

```bash
curl -sS -D - -H 'Content-Type: application/json' -H 'X-Request-Id: trace-recover-002' \
  -d '{"order_id":"order-3004","amount":11.00}' http://127.0.0.1:8080/checkout
```

```text
HTTP/1.0 200 OK
Server: BaseHTTP/0.6 Python/3.9.6
Date: Mon, 30 Nov 2026 23:25:50 GMT
Content-Type: application/json
Content-Length: 119
X-Request-Id: trace-recover-002

{"status": "ok", "order_id": "order-3004", "amount": 11.0, "payment_status": "paid", "request_id": "trace-recover-002"}
```

Checkout log:

```text
2026-11-30 15:25:50,591 INFO request_id=trace-recover-001 event=request_start service=checkout path=/checkout order_id=order-3003 amount=10.0
2026-11-30 15:25:50,591 INFO request_id=trace-recover-001 event=payment_call service=checkout url=http://127.0.0.1:8081/pay timeout_seconds=1.0
2026-11-30 15:25:50,592 INFO request_id=trace-recover-001 event=request_finish service=checkout path=/checkout status=200 result=success latency_ms=1.0
2026-11-30 15:25:50,601 INFO request_id=trace-recover-002 event=request_start service=checkout path=/checkout order_id=order-3004 amount=11.0
2026-11-30 15:25:50,601 INFO request_id=trace-recover-002 event=payment_call service=checkout url=http://127.0.0.1:8081/pay timeout_seconds=1.0
2026-11-30 15:25:50,601 INFO request_id=trace-recover-002 event=request_finish service=checkout path=/checkout status=200 result=success latency_ms=0.5
```

Payment log (`delay_seconds=0.0`):

```text
2026-11-30 15:25:50,592 INFO request_id=trace-recover-001 event=request_start service=payment path=/pay order_id=order-3003 amount=10.0 delay_seconds=0.0
2026-11-30 15:25:50,592 INFO request_id=trace-recover-001 event=request_finish service=payment path=/pay status=200 result=success latency_ms=0.0
2026-11-30 15:25:50,601 INFO request_id=trace-recover-002 event=request_start service=payment path=/pay order_id=order-3004 amount=11.0 delay_seconds=0.0
2026-11-30 15:25:50,601 INFO request_id=trace-recover-002 event=request_finish service=payment path=/pay status=200 result=success latency_ms=0.0
```

Checkout metrics after recovery. Error rate fell from 0.5 to 0.25. Last latency fell from 1000.3 ms to 0.5 ms. Average latency fell from 501.7 ms to 251.2 ms.

```text
{"service": "checkout", "requests_total": 4, "success_total": 3, "failure_total": 1, "error_rate": 0.25, "latency_ms_avg": 251.2, "last_latency_ms": 0.5, "timeout_seconds": 1.0}
```

Payment metrics after the delay was removed:

```text
{"service": "payment", "requests_total": 2, "success_total": 2, "failure_total": 0, "error_rate": 0.0, "latency_ms_avg": 0.0, "last_latency_ms": 0.0, "delay_seconds": 0.0}
```

## Reflection

Logs record what each service did for a request, including status and latency, so the checkout timeout appears as a 504 that finished in about 1000 ms. The shared request id links that checkout line to the payment line for the same call, which shows payment accepted `trace-timeout-001` and did not finish until about 3005 ms. Metrics roll those events into success and failure counts plus latency, so the failure is also visible as an error rate of 0.5 and a last latency of 1000.3 ms. After the payment delay is removed, later successful checkouts pull the error rate down to 0.25 and bring the last latency back to 0.5 ms. Together, logs describe a single request, the trace id follows it from checkout to payment, and metrics show the failure start and then ease off.
