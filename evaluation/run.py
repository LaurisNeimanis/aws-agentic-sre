#!/usr/bin/env python3
"""Run evaluation cases against the deployed HolmesGPT API and keep what it returns. The runner does not grade.

A case is a directory with `test_case.yaml` in HolmesGPT's own eval fixture format (`user_prompt`, `expected_output`,
`before_test`, `after_test`), so upstream's fixtures (tests/llm/fixtures/test_ask_holmes) run unchanged too. `{since}`
in a prompt becomes the UTC time that `before_test` reported in a line `since=<time>`, or its start. Cases run one at a time.

  HOLMES_API_KEY=... run.py --out DIR [--url http://127.0.0.1:8080] [--model haiku-5-5] [--max-usd 1.0] CASE_DIR...

Per case, under DIR/<case>: the raw API response (written before it is read), receipt.json (usage, for
scripts/reconcile_bedrock_usage.py) and answer.md (question, expected output, answer, tool calls) for grading.
The run stops before the next case when DIR/STOP exists, when the reported model cost reaches --max-usd, or after a
request that failed, whose cost is unknown. Needs `yq` v4."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.request

REQUEST_SECONDS = 900
HOOK_SECONDS = 1800


def now():
    return datetime.now(timezone.utc)


def say(case, text):
    print(f"{now():%H:%M:%S}Z {case}: {text}", flush=True)


def load_case(directory):
    text = subprocess.run(["yq", "-o=json", ".", str(directory / "test_case.yaml")], check=True, capture_output=True,
                          text=True).stdout
    case = json.loads(text)
    if not isinstance(case.get("user_prompt"), str):
        raise ValueError(f"{directory.name}: user_prompt must be one string")
    return case


def hook(script, directory, log):
    """True when the case's shell hook succeeded (or there is none)."""
    if not script:
        return True
    with log.open("w") as out:
        try:
            return subprocess.run(["bash", "-euo", "pipefail", "-c", script], cwd=directory, stdout=out,
                                  stderr=subprocess.STDOUT, timeout=HOOK_SECONDS).returncode == 0
        except subprocess.TimeoutExpired:
            return False


def since_of(log, started):
    """When the fault reached the cluster, as the hook reported it; the case's start when it reported nothing."""
    found = re.findall(r"^since=(\S+)$", log.read_text(), re.M) if log.is_file() else []
    return datetime.strptime(found[-1], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) if found else started


def post(url, key, body):
    """(status, raw bytes). An HTTP error keeps its body; a transport failure has status 0."""
    request = urllib.request.Request(url.rstrip("/") + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-API-Key": key})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_SECONDS) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (OSError, TimeoutError) as error:
        return 0, str(error).encode()


def receipt_of(result, model, started, finished):
    """The usage record of one request. Model calls are the assistant turns of its conversation."""
    costs = (result.get("metadata") or {}).get("costs") or {}
    usage = {"num_llm_calls": sum(1 for m in result.get("conversation_history") or [] if m.get("role") == "assistant"),
             "cost_usd": costs.get("total_cost")}
    for key in ("prompt_tokens", "completion_tokens", "cached_tokens", "cache_creation_tokens",
                "max_prompt_tokens_per_call", "num_compactions"):
        usage[key] = costs.get(key) or 0
    return {"provider": "bedrock", "model": "bedrock/converse/eu.anthropic.claude-" + model,
            "started_utc": f"{started:%Y-%m-%dT%H:%M:%SZ}", "finished_utc": f"{finished:%Y-%m-%dT%H:%M:%SZ}",
            "seconds": round((finished - started).total_seconds(), 1), "usage": usage}


def report(question, expected, result):
    lines = ["## Question", "", question, "", "## Expected", ""]
    lines += [f"- {item}" for item in (expected if isinstance(expected, list) else [expected])]
    lines += ["", "## Answer", "", result.get("analysis") or "(none)", "", "## Tool calls", ""]
    for call in result.get("tool_calls") or []:
        outcome = call.get("result") or {}
        lines.append(f"- `{call.get('tool_name')}` {outcome.get('status')}: {str(call.get('description'))[:200]}"
                     + (f" — {str(outcome.get('error'))[:200]}" if outcome.get("error") else ""))
    return "\n".join(lines) + "\n"


def run_case(directory, args, key):
    """The case's cost in USD, or None when the run must stop."""
    name, case = directory.name, load_case(directory)
    out = args.out / name
    out.mkdir(parents=True)  # an existing result is never overwritten
    if not hook(args.before_each, directory, out / "reset.log"):
        say(name, f"--before-each FAILED, see {out / 'reset.log'}")
        return None
    started = now()
    try:
        say(name, "before_test")
        if not hook(case.get("before_test"), directory, out / "before.log"):
            say(name, f"before_test FAILED, see {out / 'before.log'}")
            return None
        since = since_of(out / "before.log", started)
        question = case["user_prompt"].replace("{since}", f"{since:%H:%M} UTC on {since:%Y-%m-%d}")
        body = {"ask": question, **({"model": args.model} if args.model else {})}
        (out / "request.json").write_text(json.dumps(body, indent=1))
        say(name, "asking")
        asked = now()
        status, raw = post(args.url, key, body)
        finished = now()
        (out / "response.json").write_bytes(raw)
    finally:
        say(name, "after_test")
        recovered = hook(case.get("after_test"), directory, out / "after.log")
    try:
        result = json.loads(raw) if status == 200 else None
    except ValueError:
        result = None
    if not isinstance(result, dict):
        say(name, f"request FAILED with HTTP {status}, see {out / 'response.json'}; its cost is unknown")
        return None
    receipt = receipt_of(result, args.model or "haiku-5-5", asked, finished)
    (out / "receipt.json").write_text(json.dumps(receipt, indent=1))
    (out / "answer.md").write_text(report(question, case.get("expected_output") or [], result))
    usage = receipt["usage"]
    say(name, f"{receipt['seconds']} s, {usage['num_llm_calls']} model calls, "
              f"{len(result.get('tool_calls') or [])} tool calls, USD {usage['cost_usd']}; grade {out / 'answer.md'}")
    if not recovered:
        say(name, f"after_test FAILED, see {out / 'after.log'}")
        return None
    return usage["cost_usd"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cases", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8080", help="the port-forwarded Service")
    parser.add_argument("--model", help="a key of the model list; the deployment's default when absent")
    parser.add_argument("--max-usd", type=float, default=1.0, help="model cost at which no further case starts")
    parser.add_argument("--before-each", metavar="COMMAND", help="shell command run before every case, such as a reset")
    args = parser.parse_args(argv)
    key = os.environ.get("HOLMES_API_KEY")
    if not key:
        parser.error("HOLMES_API_KEY is not set")
    spent = 0.0
    for directory in [c.resolve() for c in args.cases]:
        if (args.out / "STOP").exists() or spent >= args.max_usd:
            say(directory.name, f"not started (STOP file, or USD {spent:.3f} of {args.max_usd})")
            return 1
        cost = run_case(directory, args, key)
        if not isinstance(cost, (int, float)):
            return 1
        spent += cost
    print(f"model cost as reported: USD {spent:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
