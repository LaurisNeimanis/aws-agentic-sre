#!/usr/bin/env python3
"""Independent Bedrock usage record for one investigation: compare its receipt (evaluation/run.py) with the AWS/Bedrock CloudWatch metrics.

READ-ONLY and FAIL-CLOSED. It calls only `aws cloudwatch get-metric-data` (the AWS CLI, with the credentials of the shell) and never
invokes a model. It never retries inference. Only an exact, complete, attributable match exits 0; everything else exits non-zero.

  reconcile_bedrock_usage.py --receipt receipt.json --start 2026-12-22T10:00:00Z --end 2026-12-22T10:12:00Z
        [--model-id eu.anthropic.claude-haiku-5-5] [--region eu-north-1] [--wait 60,120,240,480] [--other-models a,b]

The window is the request's start and finish (UTC, in the receipt), padded by one minute on each side. Metrics are one-minute sums
by `ModelId` (the inference profile ID): no per-principal or per-request dimension exists and model invocation logging is off, so
attribution rests on the single investigation in the window (the receipt's usage is Holmes's own statistics, not a per-call ledger), no other Bedrock caller in the account, and zero invocations of the other approved profiles.

Outcome (exit code):
  match 0             the receipt is usable, every metric series is complete, and invocations and every token count are equal
  error 2             bad arguments or window, the AWS CLI failed, or the other-profile check could not be completed
  pending 3           fewer invocations or fewer tokens in the metrics than in the receipt (publication delay is unknown): wait and re-poll
  over 4              more invocations than the receipt, or another approved profile was invoked in the window: unattributable, unresolved
  mismatch 5          a token count in the metrics exceeds the receipt's, or a sum is not a whole number: unresolved
  receipt_unusable 6  the receipt cannot support a pass (not the bedrock provider, a missing or non-integer Holmes statistic, a zero call or
                      token count, cache counts above the prompt count). Zero usage is never a pass
  incomplete 7        a CloudWatch result is not Complete (PartialData, Forbidden, InternalError), carries messages or is missing
  anomaly 8           the metrics report any client error, server error or throttle for the profile in the window (a clean receipt of HTTP 200
                      responses expects none): unexpected, unresolved, decisive. Another approved profile showing any invocation, error or
                      throttle is `over`
Only `pending` and `incomplete` are re-polled (an error or throttle metric is decisive the moment it appears). None of them, however long it lasts, is a reason to run the investigation again.
"""
import argparse, json, math, subprocess, sys, time
from datetime import datetime, timedelta, timezone

# The EU profiles the role can be allowed to invoke: activity on another one makes the window unattributable.
PROFILES = ("eu.anthropic.claude-haiku-5-5", "eu.anthropic.claude-sonnet-5-5", "eu.anthropic.claude-opus-5-5")

NAMES = ("Invocations", "InputTokenCount", "OutputTokenCount", "CacheReadInputTokenCount", "CacheWriteInputTokenCount",
         "InvocationClientErrors", "InvocationServerErrors", "InvocationThrottles", "InvocationLatency")
TOKENS = ("InputTokenCount", "OutputTokenCount", "CacheReadInputTokenCount", "CacheWriteInputTokenCount")
ERRORS = ("InvocationClientErrors", "InvocationServerErrors", "InvocationThrottles")
CODES = {"match": 0, "error": 2, "pending": 3, "over": 4, "mismatch": 5, "receipt_unusable": 6, "incomplete": 7, "anomaly": 8}
MAX_WINDOW_MINUTES = 30
MAX_WAIT_SECONDS = 1800


def utc(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def receipt_totals(receipt):
    """(totals, problems). Any problem makes the receipt unusable for a pass; zero usage is never a pass.

    The receipt carries Holmes's own request statistics (written by evaluation/run.py). LiteLLM reports the Bedrock Converse
    input as inputTokens + cacheRead + cacheWrite (checked in the pinned image), so the metric InputTokenCount, which
    excludes both cache counts, is prompt_tokens - cached_tokens - cache_creation_tokens."""
    problems = []
    if not isinstance(receipt, dict):
        return None, ["the receipt is not a JSON object"]
    if receipt.get("provider") != "bedrock":
        problems.append(f"provider is {receipt.get('provider')!r}, not 'bedrock'")
    usage = receipt.get("usage")
    if not isinstance(usage, dict):
        return None, problems + ["usage is missing or not an object"]
    values = {}
    for key in ("num_llm_calls", "prompt_tokens", "completion_tokens", "cached_tokens", "cache_creation_tokens"):
        if not is_count(usage.get(key)):
            problems.append(f"usage.{key} is {usage.get(key)!r}, not a non-negative integer")
        else:
            values[key] = usage[key]
    if problems:
        return None, problems
    for key in ("num_llm_calls", "prompt_tokens", "completion_tokens"):
        if values[key] < 1:
            problems.append(f"usage.{key} is {values[key]}: there is nothing to reconcile, and zero usage is never a pass")
    cached, written = values["cached_tokens"], values["cache_creation_tokens"]
    fresh = values["prompt_tokens"] - cached - written
    if fresh < 0:
        problems.append("the cache counts exceed prompt_tokens")
    return {"Invocations": values["num_llm_calls"], "InputTokenCount": fresh,
            "OutputTokenCount": values["completion_tokens"], "CacheReadInputTokenCount": cached,
            "CacheWriteInputTokenCount": written, "model": receipt.get("model")}, problems


def query_for(model):
    out = []
    for i, name in enumerate(NAMES):
        out.append({"Id": f"m{i}", "Label": name, "MetricStat": {"Metric": {"Namespace": "AWS/Bedrock", "MetricName": name,
                    "Dimensions": [{"Name": "ModelId", "Value": model}]}, "Period": 60, "Stat": "Average" if name == "InvocationLatency" else "Sum"}})
    return out


def aws_fetch(region, model, start, end):
    """The raw get-metric-data response. The only AWS call this tool makes."""
    done = subprocess.run(["aws", "cloudwatch", "get-metric-data", "--region", region, "--start-time", start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "--end-time", end.strftime("%Y-%m-%dT%H:%M:%SZ"), "--metric-data-queries", json.dumps(query_for(model)), "--output", "json"],
                          capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(done.stderr.strip()[:300] or "aws exited non-zero")
    return json.loads(done.stdout)


def parse_metrics(response):
    """(series, problems). A series is usable only when its result is Complete; a missing label is a problem, never zero."""
    problems, series = [], {}
    results = response.get("MetricDataResults") if isinstance(response, dict) else None
    if not isinstance(results, list):
        return {}, ["the response has no MetricDataResults"]
    for r in results:
        label = r.get("Label")
        if r.get("StatusCode") != "Complete":
            problems.append(f"{label}: StatusCode {r.get('StatusCode')!r}, not Complete")
        if r.get("Messages"):
            problems.append(f"{label}: CloudWatch returned messages {json.dumps(r['Messages'])[:120]}")
        values, stamps = r.get("Values", []), r.get("Timestamps", [])
        if not isinstance(values, list) or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values):
            problems.append(f"{label}: non-numeric or non-finite values")
            continue
        series[label] = {"sum": sum(values), "points": len(values), "by_minute": dict(zip(stamps, values))}
    for name in NAMES:
        if name not in series:
            problems.append(f"{name}: no result in the response")
    return series, problems


def judge(want, got):
    """pending | over | mismatch | match, for complete metric series and a usable receipt."""
    inv = got["Invocations"]["sum"]
    if inv != int(inv):
        return "mismatch"
    if inv > want["Invocations"]:
        return "over"
    if inv < want["Invocations"]:
        return "pending"
    verdict = "match"
    for name in TOKENS:
        have = got[name]["sum"]
        if have != int(have) or have > want[name]:
            return "mismatch"
        if have < want[name]:
            verdict = "pending"      # invocations are visible but token counts are not published yet
    return verdict


def run(args, fetch=aws_fetch, sleep=time.sleep, out=sys.stdout):
    try:
        start, end = utc(args.start), utc(args.end)
        waits = [int(x) for x in args.wait.split(",") if x]
    except ValueError as e:
        return finish(out, "error", reasons=[f"bad argument: {e}"])
    if not start < end or end - start > timedelta(minutes=MAX_WINDOW_MINUTES):
        return finish(out, "error", reasons=[f"the window must be positive and at most {MAX_WINDOW_MINUTES} minutes (a longer window cannot be attributed to one Job)"])
    if any(w < 0 for w in waits) or sum(waits) > MAX_WAIT_SECONDS:
        return finish(out, "error", reasons=[f"waits must be non-negative and total at most {MAX_WAIT_SECONDS} s"])
    try:
        want, problems = receipt_totals(json.load(args.receipt))
    except ValueError as e:
        return finish(out, "error", reasons=[f"the receipt is not valid JSON: {e}"])
    if problems:
        return finish(out, "receipt_unusable", receipt=want, reasons=problems)
    pstart, pend = start - timedelta(minutes=1), end + timedelta(minutes=1)
    args.model_id = args.model_id or str(want["model"]).removeprefix("bedrock/converse/")
    approved = list(PROFILES)
    others_models = [m for m in (args.other_models.split(",") if args.other_models is not None else approved)
                     if m and m != args.model_id]
    polls = []
    while True:
        outcome, reasons, got, others = judge_once(args, want, pstart, pend, others_models, fetch)
        polls.append({"at": datetime.now(timezone.utc).strftime("%H:%M:%SZ"), "outcome": outcome, "invocations": got["Invocations"]["sum"] if got and "Invocations" in got else None})
        if outcome not in ("pending", "incomplete") or not waits:
            break
        sleep(waits.pop(0))
    return finish(out, outcome, model_id=args.model_id, window_padded=[pstart.strftime("%FT%TZ"), pend.strftime("%FT%TZ")], receipt=want, reasons=reasons,
                  metrics={k: {"sum": v["sum"], "points": v["points"]} for k, v in (got or {}).items()}, other_profiles_invocations=others, polls=polls)


def judge_once(args, want, start, end, others_models, fetch):
    try:
        got, problems = parse_metrics(fetch(args.region, args.model_id, start, end))
    except (RuntimeError, ValueError, OSError) as e:
        return "error", [f"CloudWatch read failed: {e}"], None, {}
    others, other_errors = {}, {}
    for model in others_models:           # an unattributable caller is decisive whatever the main series says
        try:
            o, o_problems = parse_metrics(fetch(args.region, model, start, end))
        except (RuntimeError, ValueError, OSError) as e:
            return "error", [f"the other-profile check for {model} failed: {e}"], got, others
        if o_problems:
            return "error", [f"the other-profile check for {model} is incomplete: {o_problems[0]}"], got, others
        others[model] = o["Invocations"]["sum"]
        other_errors[model] = {n: o[n]["sum"] for n in ERRORS}
    if any(v != 0 for v in others.values()) or any(v != 0 for e in other_errors.values() for v in e.values()):
        return "over", [f"another approved profile shows activity in the window: invocations {others}, errors and throttles {other_errors}"], got, others
    if problems:
        return "incomplete", problems, got, others
    seen = {n: got[n]["sum"] for n in ERRORS if got[n]["sum"] != 0}
    if seen:
        return "anomaly", [f"unexpected error or throttle metrics for {args.model_id} in the window: {seen}"], got, others
    verdict = judge(want, got)
    reasons = {"match": [], "pending": ["fewer invocations or token counts in the metrics than in the receipt (publication delay is unknown)"],
               "over": ["more invocations in the metrics than model calls in the receipt: an unreceipted call or another caller"],
               "mismatch": ["a token count exceeds the receipt's, or a sum is not a whole number"]}[verdict]
    return verdict, reasons, got, others


def finish(out, outcome, **rest):
    json.dump({"outcome": outcome, **rest}, out, indent=2, default=str)
    out.write("\n")
    return CODES[outcome]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--receipt", required=True, type=argparse.FileType())
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--model-id", default=None, help="inference profile ID; default: the receipt's model")
    ap.add_argument("--region", default="eu-north-1")
    ap.add_argument("--other-models", default=None, help="comma list; default: the other approved profiles")
    ap.add_argument("--wait", default="", help="seconds between polls while pending or incomplete, for example 60,120,240,480")
    return run(ap.parse_args(argv))



if __name__ == "__main__":
    sys.exit(main())
