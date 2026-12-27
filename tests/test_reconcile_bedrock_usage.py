"""Regression tests of reconcile_bedrock_usage.py: no AWS, no model, no network. Run: python3 -B -m unittest -v test_reconcile_bedrock_usage"""
import io, json, sys, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import reconcile_bedrock_usage as r

MAIN, SONNET, OPUS = "eu.anthropic.claude-haiku-5-5", "eu.anthropic.claude-sonnet-5-5", "eu.anthropic.claude-opus-5-5"


def receipt(calls=((18, 4),), cache_read_input_tokens=0, cache_creation_input_tokens=0):
    """A receipt with Holmes's own statistics. LiteLLM's prompt_tokens include both cache counts (checked in the pinned image)."""
    n = len(calls)
    cached, written = n * cache_read_input_tokens, n * cache_creation_input_tokens
    return {"provider": "bedrock", "model": "bedrock/converse/" + MAIN,
            "usage": {"num_llm_calls": n, "prompt_tokens": sum(i for i, _ in calls) + cached + written,
                      "completion_tokens": sum(o for _, o in calls), "cached_tokens": cached, "cache_creation_tokens": written}}


def response(inv=1, i=18, o=4, cr=0, cw=0, status=None, messages=None, drop=(), values=None, ce=0, se=0, th=0):
    """A get-metric-data response; a series with value 0 has no datapoints, as CloudWatch returns for an unpublished metric."""
    sums = {"Invocations": inv, "InputTokenCount": i, "OutputTokenCount": o, "CacheReadInputTokenCount": cr, "CacheWriteInputTokenCount": cw,
            "InvocationClientErrors": ce, "InvocationServerErrors": se, "InvocationThrottles": th}
    results = []
    for name in r.NAMES:
        if name in drop:
            continue
        v = (values or {}).get(name, [sums[name]] if sums.get(name) else [])
        results.append({"Id": name, "Label": name, "Timestamps": ["2026-12-22T10:05:00+00:00"] * len(v), "Values": v,
                        "StatusCode": (status or {}).get(name, "Complete"), **({"Messages": messages[name]} if messages and name in messages else {})})
    return {"MetricDataResults": results}


def run(rc, fetch, wait="", start="2026-12-22T10:00:00Z", end="2026-12-22T10:10:00Z", others=f"{SONNET},{OPUS}"):
    out = io.StringIO()
    args = SimpleNamespace(receipt=io.StringIO(json.dumps(rc)), start=start, end=end, model_id=MAIN, region="eu-north-1", other_models=others, wait=wait)
    code = r.run(args, fetch=fetch, sleep=lambda s: None, out=out)
    return code, json.loads(out.getvalue())


def fetcher(main, other=None):
    other = response(0, 0, 0) if other is None else other
    return lambda region, model, start, end: main if model == MAIN else other


class UnusableReceiptNeverPasses(unittest.TestCase):
    def test_zero_usage_is_never_a_pass(self):
        for key in ("num_llm_calls", "prompt_tokens", "completion_tokens"):
            rc = receipt(); rc["usage"][key] = 0
            code, out = run(rc, fetcher(response(0, 0, 0)))
            self.assertEqual((code, out["outcome"]), (6, "receipt_unusable"), key)

    def test_missing_usage_or_receipt_not_an_object(self):
        for rc in ({"provider": "bedrock"}, [], {"provider": "bedrock", "usage": []}):
            self.assertEqual(run(rc, fetcher(response(0, 0, 0)))[0], 6)

    def test_missing_or_bad_statistics(self):
        for key in ("num_llm_calls", "prompt_tokens", "completion_tokens", "cached_tokens", "cache_creation_tokens"):
            for bad in (None, "18", -1, True, 1.5):
                with self.subTest(key=key, bad=bad):
                    rc = receipt(); rc["usage"][key] = bad
                    self.assertEqual(run(rc, fetcher(response()))[0], 6)

    def test_cache_counts_above_the_prompt_count(self):
        rc = receipt(); rc["usage"]["cached_tokens"] = 19
        self.assertEqual(run(rc, fetcher(response()))[0], 6)

    def test_another_provider(self):
        rc = receipt(); rc["provider"] = "anthropic"
        self.assertEqual(run(rc, fetcher(response()))[0], 6)

    def test_receipt_problem_never_calls_cloudwatch(self):
        calls = []
        run({"provider": "bedrock"}, lambda *a: calls.append(a) or response())
        self.assertEqual(calls, [])

    def test_the_input_count_excludes_the_cache_counts(self):
        totals, problems = r.receipt_totals(receipt(((18, 4),), cache_read_input_tokens=7, cache_creation_input_tokens=3))
        self.assertEqual(problems, [])
        self.assertEqual((totals["InputTokenCount"], totals["CacheReadInputTokenCount"], totals["CacheWriteInputTokenCount"]), (18, 7, 3))

    def test_the_model_and_the_other_profiles_default_from_the_receipt_and_the_catalogue(self):
        seen = []
        out = io.StringIO()
        args = SimpleNamespace(receipt=io.StringIO(json.dumps(receipt())), start="2026-12-22T10:00:00Z", end="2026-12-22T10:10:00Z",
                               model_id=None, region="eu-north-1", other_models=None, wait="")
        def f(region, model, s, e): seen.append(model); return response() if model == MAIN else response(0, 0, 0)
        self.assertEqual(r.run(args, fetch=f, sleep=lambda s: None, out=out), 0)
        self.assertEqual(sorted(seen), sorted([MAIN, SONNET, OPUS]))


class IncompleteMetricResponsesFailClosed(unittest.TestCase):   # review findings 3 and 4
    def test_partial_data_with_matching_numbers(self):
        code, out = run(receipt(), fetcher(response(status={"InputTokenCount": "PartialData"})))
        self.assertEqual((code, out["outcome"]), (7, "incomplete"))

    def test_forbidden_and_internal_error(self):
        for s in ("Forbidden", "InternalError"):
            self.assertEqual(run(receipt(), fetcher(response(status={"Invocations": s})))[0], 7)

    def test_messages_make_it_incomplete(self):
        self.assertEqual(run(receipt(), fetcher(response(messages={"OutputTokenCount": [{"Code": "x", "Value": "y"}]})))[0], 7)

    def test_missing_series_is_not_zero_and_does_not_crash(self):
        self.assertEqual(run(receipt(), fetcher(response(drop=("CacheWriteInputTokenCount",))))[0], 7)

    def test_missing_invocations_series(self):
        self.assertEqual(run(receipt(), fetcher(response(drop=("Invocations",))))[0], 7)

    def test_non_numeric_or_non_finite_values(self):
        for bad in ("1", float("nan"), float("inf"), True):
            code, _ = run(receipt(), fetcher(response(values={"Invocations": [bad]})))
            self.assertEqual(code, 7, bad)

    def test_malformed_response(self):
        for bad in ({}, {"MetricDataResults": "x"}, [], {"MetricDataResults": [{"Label": "Invocations"}]}):
            code, out = run(receipt(), fetcher(bad))
            self.assertEqual(code, 7, bad)
            self.assertNotEqual(out["outcome"], "match")

    def test_malformed_response_for_the_other_profile_check_is_error(self):
        self.assertEqual(run(receipt(), fetcher(response(), other={}))[0], 2)

    def test_cloudwatch_read_failure_is_error(self):
        def boom(*a): raise RuntimeError("AccessDenied")
        self.assertEqual(run(receipt(), boom)[0], 2)

    def test_incomplete_is_repolled_and_can_recover(self):
        seq = iter([response(status={"Invocations": "PartialData"}), response()])
        code, out = run(receipt(), lambda region, model, s, e: next(seq) if model == MAIN else response(0, 0, 0), wait="60")
        self.assertEqual((code, len(out["polls"])), (0, 2))


class DelayedMetricsArePendingNotMismatch(unittest.TestCase):   # review finding 2 (v1 returned mismatch)
    def test_tokens_not_yet_published(self):
        code, out = run(receipt(), fetcher(response(1, 0, 0)))
        self.assertEqual((code, out["outcome"]), (3, "pending"))

    def test_only_input_tokens_published(self):
        self.assertEqual(run(receipt(), fetcher(response(1, 18, 0)))[0], 3)

    def test_invocation_not_yet_published(self):
        self.assertEqual(run(receipt(), fetcher(response(0, 0, 0)))[0], 3)

    def test_two_calls_one_published(self):
        self.assertEqual(run(receipt(((18, 4), (20, 5))), fetcher(response(1, 18, 4)))[0], 3)

    def test_cache_tokens_in_receipt_not_yet_in_metrics(self):
        self.assertEqual(run(receipt(cache_read_input_tokens=100), fetcher(response()))[0], 3)

    def test_pending_then_match_after_polls(self):
        seq = iter([response(0, 0, 0), response(1, 0, 0), response(1, 18, 4)])
        code, out = run(receipt(), lambda region, model, s, e: next(seq) if model == MAIN else response(0, 0, 0), wait="60,120,240")
        self.assertEqual((code, [p["outcome"] for p in out["polls"]]), (0, ["pending", "pending", "match"]))

    def test_pending_after_every_poll_stays_non_zero(self):
        code, out = run(receipt(), fetcher(response(0, 0, 0)), wait="60,120,240,480")
        self.assertEqual((code, out["outcome"], len(out["polls"])), (3, "pending", 5))


class OverAndMismatch(unittest.TestCase):
    def test_extra_invocation(self):
        self.assertEqual(run(receipt(), fetcher(response(2, 18, 4)))[0], 4)

    def test_extra_tokens(self):
        for kw in ({"i": 19}, {"o": 5}, {"cr": 1}, {"cw": 1}):
            self.assertEqual(run(receipt(), fetcher(response(**kw)))[0], 5, kw)

    def test_fractional_sum(self):
        self.assertEqual(run(receipt(), fetcher(response(values={"InputTokenCount": [18.5]})))[0], 5)

    def test_other_profile_invoked_even_while_pending(self):
        code, out = run(receipt(), fetcher(response(0, 0, 0), other=response(1, 18, 4)))
        self.assertEqual((code, out["outcome"]), (4, "over"))

    def test_other_profile_invoked_with_matching_main(self):
        self.assertEqual(run(receipt(), fetcher(response(), other=response(1, 18, 4)))[0], 4)

    def test_other_profile_check_incomplete_is_error(self):
        self.assertEqual(run(receipt(), fetcher(response(), other=response(0, 0, 0, status={"Invocations": "PartialData"})))[0], 2)

    def test_other_profile_check_failure_is_error(self):
        def f(region, model, s, e):
            if model == MAIN: return response()
            raise RuntimeError("throttled")
        self.assertEqual(run(receipt(), f)[0], 2)


class MatchIsExact(unittest.TestCase):
    def test_one_call(self):
        code, out = run(receipt(), fetcher(response()))
        self.assertEqual((code, out["outcome"], out["reasons"]), (0, "match", []))

    def test_two_calls_with_cache_counts(self):
        rc = receipt(((18, 4), (20, 5)), cache_read_input_tokens=7, cache_creation_input_tokens=3)
        self.assertEqual(run(rc, fetcher(response(2, 38, 9, cr=14, cw=6)))[0], 0)

    def test_match_needs_other_profiles_to_be_zero_and_checked(self):
        seen = []
        def f(region, model, s, e): seen.append(model); return response() if model == MAIN else response(0, 0, 0)
        self.assertEqual(run(receipt(), f)[0], 0)
        self.assertEqual(sorted(seen), sorted([MAIN, SONNET, OPUS]))


class WindowAndArguments(unittest.TestCase):
    def test_reversed_or_empty_window(self):
        for s, e in (("2026-12-22T10:10:00Z", "2026-12-22T10:00:00Z"), ("2026-12-22T10:00:00Z", "2026-12-22T10:00:00Z")):
            self.assertEqual(run(receipt(), fetcher(response()), start=s, end=e)[0], 2)

    def test_window_longer_than_attribution_limit(self):
        self.assertEqual(run(receipt(), fetcher(response()), start="2026-12-22T10:00:00Z", end="2026-12-22T11:00:00Z")[0], 2)

    def test_bad_timestamp_and_bad_waits(self):
        self.assertEqual(run(receipt(), fetcher(response()), start="yesterday")[0], 2)
        self.assertEqual(run(receipt(), fetcher(response()), wait="60,-5")[0], 2)
        self.assertEqual(run(receipt(), fetcher(response()), wait="1000,1000")[0], 2)
        self.assertEqual(run(receipt(), fetcher(response()), wait="x")[0], 2)

    def test_padding_is_one_minute_each_side(self):
        seen = []
        run(receipt(), lambda region, model, s, e: seen.append((s, e)) or (response() if model == MAIN else response(0, 0, 0)))
        self.assertEqual(seen[0][0].strftime("%H:%M"), "09:59"); self.assertEqual(seen[0][1].strftime("%H:%M"), "10:11")


class UnexpectedErrorsAndThrottlesAreRejected(unittest.TestCase):    # owner request 2026-12-21: the error metrics must decide
    def test_each_error_metric_is_an_anomaly_even_with_an_exact_token_match(self):
        for kw in ({"ce": 1}, {"se": 1}, {"th": 1}):
            code, out = run(receipt(), fetcher(response(**kw)))
            self.assertEqual((code, out["outcome"]), (8, "anomaly"), kw)
            self.assertIn("unexpected error or throttle", out["reasons"][0])

    def test_a_throttle_hides_no_success(self):
        code, out = run(receipt(), fetcher(response(inv=0, i=0, o=0, th=1)))      # nothing succeeded, one throttle seen
        self.assertEqual((code, out["outcome"]), (8, "anomaly"))

    def test_anomaly_beats_pending_but_not_an_incomplete_response(self):
        self.assertEqual(run(receipt(), fetcher(response(inv=1, i=0, o=0, se=1)))[0], 8)
        self.assertEqual(run(receipt(), fetcher(response(se=1, status={"InvocationServerErrors": "PartialData"})))[0], 7)

    def test_an_anomaly_is_decisive_and_not_re_polled(self):
        polls = []
        def fetch(region, model, start, end):
            polls.append(model)
            return response(th=1) if model == MAIN else response(0, 0, 0)
        code, out = run(receipt(), fetch, wait="60,120")
        self.assertEqual(code, 8)
        self.assertEqual(len(out["polls"]), 1)

    def test_fractional_or_negative_error_sums_are_still_nonzero(self):
        self.assertEqual(run(receipt(), fetcher(response(values={"InvocationClientErrors": [0.5]})))[0], 8)

    def test_zero_error_series_with_points_is_clean(self):
        self.assertEqual(run(receipt(), fetcher(response(values={"InvocationThrottles": [0, 0]})))[0], 0)

    def test_another_profile_with_errors_or_throttles_is_over(self):
        for kw in ({"ce": 1}, {"se": 1}, {"th": 1}):
            code, out = run(receipt(), fetcher(response(), other=response(0, 0, 0, **kw)))
            self.assertEqual((code, out["outcome"]), (4, "over"), kw)


class ReadOnlyByConstruction(unittest.TestCase):
    def test_the_only_external_command_is_get_metric_data(self):
        with mock.patch.object(r.subprocess, "run") as sp:
            sp.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(response()), stderr="")
            run_args = SimpleNamespace(receipt=io.StringIO(json.dumps(receipt())), start="2026-12-22T10:00:00Z", end="2026-12-22T10:10:00Z",
                                       model_id=MAIN, region="eu-north-1", other_models="", wait="")
            self.assertEqual(r.run(run_args, sleep=lambda s: None, out=io.StringIO()), 0)
        for call in sp.call_args_list:
            argv = call.args[0]
            self.assertEqual(argv[:3], ["aws", "cloudwatch", "get-metric-data"])
            self.assertNotIn("bedrock", " ".join(argv[:3]).lower())

    def test_source_names_no_invocation_api(self):
        with open(r.__file__) as fh:
            src = fh.read()
        for word in ("invoke_model", "converse(", "bedrock-runtime", "get-secret-value", "secretsmanager"):
            self.assertNotIn(word, src.split('"""', 2)[2], word)


if __name__ == "__main__":
    unittest.main()
