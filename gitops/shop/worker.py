"""checkout-worker: processes payment batches.

Settings are read from the mounted configuration on every cycle, so a change applies without a restart. A missing
required setting is fatal: the worker logs it and exits non-zero.
"""
import json
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CONFIG_DIR = Path("/etc/checkout")
REQUIRED = "PAYMENT_API_URL"
SETTINGS = (REQUIRED, "PAYMENTS_ENDPOINT", "BATCH_SIZE", "WORK_UNITS")
CYCLE_SECONDS = 10
RECORD_BYTES = 4096  # memory held per record of a batch
DEPENDENCY_TIMEOUT = 3  # seconds to wait for the payments service
DEPENDENCY_FAILURES = 3  # consecutive failed checks before the worker exits
SLOW_MS = 2000  # a batch slower than this is logged as slow


def log(level, message, **fields):
    print(json.dumps({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level,
                      "msg": message, **fields}), flush=True)


def setting(key, default=None):
    path = CONFIG_DIR / key
    return path.read_text().strip() if path.is_file() else default


def configuration():
    """The settings in effect, by name."""
    return {key: setting(key) for key in SETTINGS if setting(key) is not None}


def check_payments(endpoint):
    """None when the payments service answers, otherwise the class of the failure."""
    try:
        with urllib.request.urlopen(endpoint.rstrip("/") + "/healthz", timeout=DEPENDENCY_TIMEOUT) as response:
            response.read(16)
        return None
    except urllib.error.URLError as error:
        reason = error.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "timed out"
        if isinstance(reason, ConnectionRefusedError):
            return "connection refused"
        return "name resolution failed" if isinstance(reason, socket.gaierror) else "unreachable"
    except (TimeoutError, socket.timeout):
        return "timed out"
    except OSError:
        return "unreachable"


def main():
    log("info", "checkout-worker starting")
    failures = 0
    loaded = None
    while True:
        current = configuration()
        if current != loaded:
            log("info", "configuration loaded", **current)
            loaded = current
        if not setting(REQUIRED):
            log("error", f"configuration key {REQUIRED} missing")
            sys.exit(1)
        endpoint = setting("PAYMENTS_ENDPOINT")
        if endpoint:
            error = check_payments(endpoint)
            if error:
                failures += 1
                log("error", "dependency payments-api unreachable", attempt=failures, error=error)
                if failures >= DEPENDENCY_FAILURES:
                    sys.exit(1)
                time.sleep(CYCLE_SECONDS)
                continue
            failures = 0
        note = setting("ORDER_NOTE")
        if note:
            log("info", "order note received", note=note)
        batch_size = int(setting("BATCH_SIZE", "100"))
        log("info", "processing batch", batch_size=batch_size)
        # The timed section is the batch computation only.
        started = time.monotonic()
        batch = b"x" * (batch_size * RECORD_BYTES)
        sum(i * i for i in range(int(setting("WORK_UNITS", "0"))))
        elapsed = round(1000 * (time.monotonic() - started))
        if elapsed > SLOW_MS:
            log("warning", "slow batch", duration_ms=elapsed, threshold_ms=SLOW_MS)
        time.sleep(CYCLE_SECONDS)
        log("info", "batch processed", batch_size=len(batch) // RECORD_BYTES, duration_ms=elapsed)
        del batch


if __name__ == "__main__":
    main()
