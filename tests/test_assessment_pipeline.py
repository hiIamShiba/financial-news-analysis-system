import copy
import json
import unittest
from pathlib import Path

from src.app.assessment_pipeline import (
    _build_assessment_prompt,
    build_bundle,
    finalize_assessment,
    find_shadow_leakage,
    generate_shadow_assessment,
    to_public_bundle,
    validate_assessment,
)


def _sample_market(ticker="AAPL", session_date="2026-12-04", status="ok", missing_ret_20=False):
    dates = [f"2026-11-{d:02d}" for d in range(10, 31)]
    observations = []
    for idx, d in enumerate(dates):
        observations.append({
            "id": f"px:{ticker}:{d}:close",
            "observed_at": f"{d}T16:00:00-05:00",
            "fetched_at": "2026-12-05T08:17:00+07:00",
            "session_date": d,
            "close": round(200.0 + idx, 2),
            "currency": "USD",
            "basis": "split_adjusted_close",
            "provider": "yfinance",
        })
    observations[-1]["id"] = f"px:{ticker}:{session_date}:close"
    observations[-1]["session_date"] = session_date
    observations[-1]["observed_at"] = f"{session_date}T16:00:00-05:00"
    observations[-1]["close"] = 250.00

    s5 = observations[-6]
    s20 = observations[0]
    pct_5 = round((250.00 / s5["close"] - 1.0) * 100.0, 2)
    pct_20 = None if missing_ret_20 else round((250.00 / s20["close"] - 1.0) * 100.0, 2)

    return {
        "ticker": ticker,
        "session_date": session_date,
        "as_of": "2026-12-05T08:17:00+07:00",
        "status": status,
        "observations": observations if status != "unavailable" else [],
        "returns": {
            "5": {"pct": None if status == "unavailable" else pct_5, "start_id": s5["id"], "end_id": observations[-1]["id"]},
            "20": {"pct": None if status == "unavailable" else pct_20, "start_id": s20["id"], "end_id": observations[-1]["id"]},
        },
        "gaps": [],
        "revision": "mkt-rev-1",
    }


def _sample_brief(ticker="AAPL", session_date="2026-12-04", events=None, gaps=None):
    articles = [
        {
            "id": "art-1",
            "title": "Apple holiday demand remains resilient",
            "summary": "Apple services and iPhone demand beat expectations by 6%.",
            "publisher": "Yahoo",
            "url": "https://example.com/art-1",
            "published_at": "2026-12-04T20:00:00+07:00",
            "first_observed_at": "2026-12-04T20:05:00+07:00",
            "availability_mode": "recorded",
            "sentiment": {"label": "Positive", "score": 0.91, "model": "finbert-v1", "scope": "whole_article"},
        }
    ]
    default_events = [
        {
            "id": f"evt:{ticker}:{session_date}:1",
            "text": "Apple holiday demand remains resilient",
            "article_ids": ["art-1"],
            "published_at": "2026-12-04T20:00:00+07:00",
            "is_update": False,
        }
    ]
    return {
        "ticker": ticker,
        "session_date": session_date,
        "cutoff": "2026-12-05T08:17:00+07:00",
        "collection_at": "2026-12-05T08:17:00+07:00",
        "availability_mode": "recorded",
        "articles": articles if events is None or events else [],
        "events": default_events if events is None else events,
        "gaps": gaps or [],
    }


def _valid_candidate(bundle, stance="Consider buying"):
    obs_id = bundle["market"]["observations"][-1]["id"]
    ret5 = bundle["market"]["returns"]["5"]["pct"]
    return {
        "ticker": bundle["ticker"],
        "bundle_id": bundle["bundle_id"],
        "stance": stance,
        "horizon_sessions": 5,
        "reasons": [
            {
                "text": f"Closed at $250.00 with a 5-session gain of +{ret5:.2f}% while services beat by 6%.",
                "evidence_ids": [obs_id, "art-1"],
            }
        ],
        "counterevidence": [
            {
                "text": "High expectations leave limited room for margin compression.",
                "evidence_ids": ["art-1"],
            }
        ],
        "limitations": ["Single-source summary data only."],
        "reconsideration": "Re-evaluate if close drops below $245.00.",
    }


class AssessmentPipelineTests(unittest.TestCase):
    def test_prompt_pairs_each_signed_return_with_its_own_observations(self):
        bundle = build_bundle(_sample_market(), _sample_brief())
        returns = bundle["market"]["returns"]
        returns["5"]["pct"] = -3.291844
        returns["20"]["pct"] = -1.861649
        prompt = _build_assessment_prompt(bundle)
        payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])
        self.assertEqual(payload["return_claims"], [
            {"text": "The 5-session return was -3.29%.",
             "evidence_ids": [returns["5"]["start_id"], returns["5"]["end_id"]]},
            {"text": "The 20-session return was -1.86%.",
             "evidence_ids": [returns["20"]["start_id"], returns["20"]["end_id"]]},
        ])

    def test_split_article_percentages_use_only_complete_figures(self):
        brief = _sample_brief(ticker="JNJ")
        brief["articles"][0].update({
            "title": "Altria vs. Johnson & Johnson: Which Dividend Stock Pays You More in 10 Years?",
            "summary": "Key TakeawaysAltria Group yields 5. 7% and Johnson & Johnson yields 2.",
        })
        bundle = build_bundle(_sample_market(ticker="JNJ"), brief)
        saved_article = copy.deepcopy(bundle["articles"][0])
        payload = json.loads(_build_assessment_prompt(bundle).split("INPUT BUNDLE:\n", 1)[1])
        self.assertIn("Altria Group yields 5.7% and Johnson & Johnson yields 2.", payload["articles"][0]["summary"])
        self.assertEqual(bundle["articles"][0], saved_article)

        candidate = _valid_candidate(bundle, stance="Wait")
        candidate["reasons"] = [{"text": "Altria Group yields 5.7%.", "evidence_ids": ["art-1"]}]
        result = validate_assessment(bundle, candidate)
        self.assertTrue(result["valid"], result["errors"])
        candidate["reasons"][0]["text"] = "Altria Group yields 5. 7%."
        self.assertEqual(validate_assessment(bundle, candidate)["assessment"]["reasons"][0]["text"],
                         "Altria Group yields 5.7%.")

        for pct in ("7", "2", "10"):
            with self.subTest(pct=pct):
                candidate["reasons"][0]["text"] = f"The dividend yield is {pct}%."
                result = validate_assessment(bundle, candidate)
                self.assertIn(f"numeric_mismatch_pct:{pct}%", result["errors"])
        self.assertEqual(bundle["articles"][0], saved_article)

    def test_percentage_claims_preserve_leading_decimals_and_check_written_units(self):
        brief = _sample_brief()
        brief["articles"][0]["summary"] = "Shares are rallying.2% after earnings."
        bundle = build_bundle(_sample_market(), brief)
        candidate = _valid_candidate(bundle, stance="Wait")
        candidate["reasons"] = [{"text": "Shares rose 0.2%.", "evidence_ids": ["art-1"]}]
        self.assertTrue(validate_assessment(bundle, candidate)["valid"])
        candidate["reasons"][0]["text"] = "Shares rose 2 percent."
        self.assertIn("numeric_mismatch_pct:2%", validate_assessment(bundle, candidate)["errors"])

    def test_split_article_percentages_do_not_join_separate_sentences_or_fields(self):
        brief = _sample_brief()
        brief["articles"][0].update({
            "title": "The share price rose 8.",
            "summary": "6% of shares are held by employees. The index fell 9. 3% of investors sold.",
        })
        bundle = build_bundle(_sample_market(), brief)
        payload = json.loads(_build_assessment_prompt(bundle).split("INPUT BUNDLE:\n", 1)[1])
        self.assertEqual(payload["articles"][0]["summary"], brief["articles"][0]["summary"])

        candidate = _valid_candidate(bundle, stance="Wait")
        candidate["reasons"] = [{"text": "The article reports a 6% employee stake.", "evidence_ids": ["art-1"]}]
        result = validate_assessment(bundle, candidate)
        self.assertTrue(result["valid"], result["errors"])

        for pct in ("8.6", "9.3"):
            with self.subTest(pct=pct):
                candidate["reasons"][0]["text"] = f"Shares moved {pct}%."
                result = validate_assessment(bundle, candidate)
                self.assertIn(f"numeric_mismatch_pct:{pct}%", result["errors"])

    def test_cited_historical_stock_investment_supports_its_own_return(self):
        brief = _sample_brief(ticker="JNJ")
        source = "Counting dividends, $100,000 put in the stock a year ago is worth about $125,000 today"
        brief["articles"][0]["summary"] = f"Johnson & Johnson had a good year. {source}."
        bundle = build_bundle(_sample_market(ticker="JNJ"), brief)
        payload = json.loads(_build_assessment_prompt(bundle).split("INPUT BUNDLE:\n", 1)[1])
        claim = "The article's one-year stock investment example returned about 25.00% including dividends."
        self.assertEqual(payload["articles"][0]["investment_returns"], [{
            "source": source,
            "text": claim,
        }])

        candidate = _valid_candidate(bundle, stance="Wait")
        candidate["reasons"] = [{"text": claim, "evidence_ids": ["art-1"]}]
        result = validate_assessment(bundle, candidate)
        self.assertTrue(result["valid"], result["errors"])

        for unsupported_claim, token in (
            ("The stock returned -25% over the prior year.", "-25"),
            ("The stock posted a 25% loss over the prior year.", "25"),
            ("The article reports a 25% dividend yield.", "25"),
            ("The article reports revenue growth of 25%.", "25"),
            ("Shares are up 25% this week.", "25"),
            ("We expect a 25% gain next year.", "25"),
        ):
            with self.subTest(claim=unsupported_claim):
                candidate["reasons"][0]["text"] = unsupported_claim
                result = validate_assessment(bundle, candidate)
                self.assertIn(f"numeric_mismatch_pct:{token}%", result["errors"])

        candidate["reasons"][0]["text"] = claim
        for summary in (
            "The company spent $100,000 on salaries and $125,000 on equipment. Revenue grew 25 million dollars.",
            "$100,000 put in the stock a year ago. Another account is worth about $125,000 today.",
            "$100,000 invested in the stock a year from now would be worth about $125,000 today.",
            "$0 put in the stock a year ago is worth about $125,000 today.",
        ):
            with self.subTest(summary=summary):
                bundle["articles"][0]["summary"] = summary
                payload = json.loads(_build_assessment_prompt(bundle).split("INPUT BUNDLE:\n", 1)[1])
                self.assertEqual(payload["articles"][0]["investment_returns"], [])
                result = validate_assessment(bundle, candidate)
                self.assertIn("numeric_mismatch_pct:25.00%", result["errors"])

    def test_valid_directional_assessment_and_shadow_strip(self):
        bundle = build_bundle(_sample_market(), _sample_brief())

        def fake_llm(prompt, model_id, timeout):
            return _valid_candidate(bundle), {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}

        shadow = generate_shadow_assessment(bundle, llm_client=fake_llm)
        self.assertEqual(shadow["status"], "ok")
        self.assertTrue(shadow["valid"])
        self.assertEqual(shadow["provenance"]["model_provider"], "groq")
        self.assertEqual(shadow["provenance"]["model_id"], "qwen/qwen3.8-27b")
        self.assertGreater(shadow["provenance"]["estimated_cost_usd"], 0.0)

        bundle["shadow"] = shadow
        withheld = to_public_bundle(bundle, allow_public_stance=False)
        self.assertEqual(withheld["assessment_status"], "withheld")
        self.assertIsNone(withheld["assessment"])
        self.assertEqual(find_shadow_leakage(withheld), [])

        published = to_public_bundle(bundle, allow_public_stance=True)
        self.assertEqual(published["assessment_status"], "published")
        self.assertEqual(published["assessment"]["stance"], "Consider buying")
        self.assertEqual(find_shadow_leakage(published), [])

    def test_rejects_unknown_citation_numeric_mismatch_and_cutoff_violation(self):
        bundle = build_bundle(_sample_market(), _sample_brief())
        obs_id = bundle["market"]["observations"][-1]["id"]

        bad_cite = _valid_candidate(bundle)
        bad_cite["reasons"][0]["evidence_ids"].append("art-does-not-exist")
        res = validate_assessment(bundle, bad_cite)
        self.assertFalse(res["valid"])
        self.assertIn("unknown_evidence_id:art-does-not-exist", res["errors"])
        self.assertEqual(res["assessment"]["stance"], "Insufficient evidence")

        bad_price = _valid_candidate(bundle)
        bad_price["reasons"][0]["text"] = "Closed at $299.00 on strong volume."
        bad_price["reasons"][0]["evidence_ids"] = [obs_id, "art-1"]
        res_price = validate_assessment(bundle, bad_price)
        self.assertFalse(res_price["valid"])
        self.assertTrue(any(e.startswith("numeric_mismatch_price") for e in res_price["errors"]))

        bad_pct = _valid_candidate(bundle)
        bad_pct["reasons"][0]["text"] = "5-session return jumped 42.0%."
        res_pct = validate_assessment(bundle, bad_pct)
        self.assertFalse(res_pct["valid"])
        self.assertTrue(any(e.startswith("numeric_mismatch_5d_pct") for e in res_pct["errors"]))

        future_bundle = copy.deepcopy(bundle)
        future_bundle["articles"][0]["published_at"] = "2026-12-05T12:00:00+07:00"
        res_cutoff = validate_assessment(future_bundle, _valid_candidate(future_bundle))
        self.assertFalse(res_cutoff["valid"])
        self.assertIn("cutoff_violation_article:art-1", res_cutoff["errors"])

    def test_forces_insufficient_evidence_on_quality_failures_and_directional_gaps(self):
        # Missing 20-session return
        b_missing = build_bundle(_sample_market(missing_ret_20=True), _sample_brief())
        res_missing = validate_assessment(b_missing, _valid_candidate(b_missing))
        self.assertFalse(res_missing["valid"])
        self.assertEqual(res_missing["assessment"]["stance"], "Insufficient evidence")

        # Stale collection
        b_stale = build_bundle(
            _sample_market(),
            _sample_brief(gaps=[{"code": "stale_collection", "reason": "stale"}]),
        )
        res_stale = validate_assessment(b_stale, _valid_candidate(b_stale))
        self.assertFalse(res_stale["valid"])
        self.assertEqual(res_stale["assessment"]["stance"], "Insufficient evidence")

        # Quiet week (zero qualifying events)
        b_quiet = build_bundle(_sample_market(), _sample_brief(events=[]))
        res_quiet = validate_assessment(b_quiet, _valid_candidate(b_quiet))
        self.assertFalse(res_quiet["valid"])
        self.assertEqual(res_quiet["assessment"]["stance"], "Insufficient evidence")

        # Directional stance missing price citation
        b_ok = build_bundle(_sample_market(), _sample_brief())
        no_price = _valid_candidate(b_ok)
        no_price["reasons"][0]["evidence_ids"] = ["art-1"]
        res_noprice = validate_assessment(b_ok, no_price)
        self.assertFalse(res_noprice["valid"])
        self.assertIn("directional_missing_price_or_news_citation", res_noprice["errors"])

    def test_provider_outage_leaves_public_brief_usable(self):
        bundle = build_bundle(_sample_market(), _sample_brief())

        def failing_llm(*args, **kwargs):
            raise TimeoutError("Groq timeout")

        shadow = generate_shadow_assessment(bundle, llm_client=failing_llm)
        self.assertEqual(shadow["status"], "outage")
        public = finalize_assessment(bundle, shadow, allow_public_stance=True)
        self.assertIn("model_outage", [gap["code"] for gap in public["gaps"]])
        self.assertNotIn("Groq timeout", json.dumps(public))
        self.assertEqual(bundle["shadow"]["error"], "Groq timeout")
        self.assertEqual(public["assessment_status"], "unavailable")
        self.assertIsNone(public["assessment"])
        self.assertEqual(len(public["articles"]), 1)
        self.assertEqual(len(public["events"]), 1)

    def test_committed_v1_fixtures_are_valid_and_leak_free(self):
        fixtures_root = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "reports" / "research" / "v1"
        for ticker in ("AAPL", "MSFT", "BRK-B", "NVDA"):
            index = json.loads((fixtures_root / ticker / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["schema_version"], 1)
            self.assertTrue(index["sessions"])
            for entry in index["sessions"]:
                bundle = json.loads((fixtures_root / ticker / entry["path"]).read_text(encoding="utf-8"))
                self.assertEqual(find_shadow_leakage(bundle), [])
                if bundle["assessment_status"] == "published":
                    res = validate_assessment(bundle, bundle["assessment"])
                    self.assertTrue(res["valid"], f"{ticker} failed: {res['errors']}")
                else:
                    self.assertIsNone(bundle["assessment"])

    def test_groq_429_retry_backup_rotation_and_secret_token_leakage(self):
        import io
        import os
        import urllib.error
        from unittest.mock import patch

        bundle = build_bundle(_sample_market(), _sample_brief())
        seen_keys = []
        sleeps = []

        def fake_http(prompt, *, model_id, api_key, timeout):
            seen_keys.append(api_key)
            if api_key == "primary-key":
                raise urllib.error.HTTPError(
                    url="https://api.groq.com/openai/v1/chat/completions",
                    code=429,
                    msg="Too Many Requests",
                    hdrs={"Retry-After": "2"},
                    fp=io.BytesIO(b"rate limit"),
                )
            return _valid_candidate(bundle), {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80}

        with patch.dict(os.environ, {"GROQ_API_KEY": "primary-key", "GROQ_API_KEY_BACKUP": "backup-key"}):
            res = generate_shadow_assessment(
                bundle,
                max_retries=1,
                sleep_fn=sleeps.append,
                http_fn=fake_http,
            )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["valid"])
        self.assertEqual(seen_keys, ["primary-key", "backup-key"])
        self.assertEqual(sleeps, [])

        # If all keys return 429, report rate_limited and sanitize public output
        def always_429(*args, **kwargs):
            raise urllib.error.HTTPError(
                url="https://api.groq.com/openai/v1/chat/completions",
                code=429,
                msg="Too Many Requests",
                hdrs={"Retry-After": "12"},
                fp=io.BytesIO(b"rate limit"),
            )

        with patch.dict(os.environ, {"GROQ_API_KEY": "only-key"}, clear=False):
            rl = generate_shadow_assessment(
                bundle,
                api_key="only-key",
                max_retries=0,
                sleep_fn=lambda _: None,
                http_fn=always_429,
            )
        self.assertEqual(rl["status"], "rate_limited")
        self.assertEqual(rl["retry_after_seconds"], 12)
        bundle["shadow"] = rl
        public = to_public_bundle(bundle, allow_public_stance=True)
        self.assertEqual(public["assessment_status"], "unavailable")
        self.assertIsNone(public["assessment"])

        # Secret token leakage detection catches Groq key prefixes in string values
        fake_gsk = "gsk_" + "A" * 24
        self.assertTrue(find_shadow_leakage({"note": f"leaked {fake_gsk}"}))

    def test_price_delta_tolerance_prompt_omits_evt_id_and_gate_status(self):
        bundle = build_bundle(_sample_market(), _sample_brief())
        self.assertEqual(bundle["gate_status"], "pending")

        # Prompt events omit evt:... IDs so the LLM cannot cite them.
        prompt = _build_assessment_prompt(bundle)
        payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])
        self.assertEqual(len(payload["events"]), 1)
        self.assertNotIn("id", payload["events"][0])

        # Dollar delta between two cited observations (e.g. $250.00 - $215.00 = $35.00) is accepted.
        start_obs = bundle["market"]["observations"][-6]
        end_obs = bundle["market"]["observations"][-1]
        delta = round(float(end_obs["close"]) - float(start_obs["close"]), 2)
        cand_delta = _valid_candidate(bundle)
        cand_delta["reasons"][0]["text"] = (
            f"Rose ${delta:.2f} from ${start_obs['close']:.2f} to ${end_obs['close']:.2f} "
            "while services beat by 6%."
        )
        cand_delta["reasons"][0]["evidence_ids"] = [start_obs["id"], end_obs["id"], "art-1"]
        res_delta = validate_assessment(bundle, cand_delta)
        self.assertTrue(res_delta["valid"], res_delta["errors"])

        # Unbacked dollar figure still fails numeric consistency check.
        cand_bad = copy.deepcopy(cand_delta)
        cand_bad["reasons"][0]["text"] = "Jumped $99.00 over the week."
        res_bad = validate_assessment(bundle, cand_bad)
        self.assertFalse(res_bad["valid"])
        self.assertTrue(any(e.startswith("numeric_mismatch_price") for e in res_bad["errors"]))

        # gate_status switches cleanly between pending and verified on to_public_bundle.
        bundle["shadow"] = {"status": "ok", "validated": res_delta["assessment"]}
        pub_pending = to_public_bundle(bundle, allow_public_stance=True, gate_verified=False)
        self.assertEqual(pub_pending["assessment_status"], "published")
        self.assertEqual(pub_pending["gate_status"], "pending")

        pub_verified = to_public_bundle(bundle, allow_public_stance=True, gate_verified=True)
        self.assertEqual(pub_verified["assessment_status"], "published")
        self.assertEqual(pub_verified["gate_status"], "verified")

        # Scale amounts ($116 billion, $4.2 billion, US$2.4b, $302.5M) must not backtrack into partial numbers.
        cand_scale = _valid_candidate(bundle)
        ret5_pct = bundle["market"]["returns"]["5"]["pct"]
        cand_scale["reasons"][0]["text"] = (
            f"Closed at $250.00 (+{ret5_pct:.2f}%) with $116 billion AI upside, $4.2 billion capex, "
            "US$2.4b acquisitions, and $302.5M commitments while services beat by 6%."
        )
        res_scale = validate_assessment(bundle, cand_scale)
        self.assertTrue(res_scale["valid"], res_scale["errors"])

        # Fallback from numeric_mismatch_price must pass re-validation cleanly without raising in verify_public_bundle.
        from src.app.publish_research import verify_public_bundle

        res_mismatch = validate_assessment(bundle, cand_bad)
        self.assertFalse(res_mismatch["valid"])
        self.assertEqual(res_mismatch["assessment"]["stance"], "Insufficient evidence")
        bundle_fallback = copy.deepcopy(bundle)
        bundle_fallback["shadow"] = {"status": "ok", "validated": res_mismatch["assessment"]}
        pub_fallback = to_public_bundle(bundle_fallback, allow_public_stance=True, gate_verified=False)
        verify_public_bundle(pub_fallback)
        self.assertEqual(pub_fallback["assessment"]["stance"], "Insufficient evidence")

    def test_parse_duration_seconds_variants(self):
        from src.app.assessment_pipeline import _parse_duration_seconds

        cases = (
            ("19.717s", 20),
            ("250ms", 1),
            ("1m12.5s", 73),
            ("14m24s", 864),
            ("0.4", 1),
            ("12", 12),
            ("0", None),
            ("", None),
            (None, None),
            ("not-a-duration", None),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(_parse_duration_seconds(raw), expected)

    def test_groq_429_daily_exhaustion_fails_fast_and_rotates_backup_key(self):
        import io
        import os
        import urllib.error
        from unittest.mock import patch

        bundle = build_bundle(_sample_market(), _sample_brief())
        secret = "gsk_" + "Z" * 24
        seen_keys = []
        sleeps = []

        def daily_429_http(prompt, *, model_id, api_key, timeout):
            seen_keys.append(api_key)
            body = json.dumps({
                "error": {
                    "message": f"Rate limit reached for tokens per day (TPD). Try again in 14m24s. key={secret}",
                    "type": "tokens",
                    "code": "rate_limit_exceeded",
                }
            }).encode("utf-8")
            raise urllib.error.HTTPError(
                url="https://api.groq.com/openai/v1/chat/completions",
                code=429,
                msg="Too Many Requests",
                hdrs={"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "14m24s"},
                fp=io.BytesIO(body),
            )

        with patch.dict(os.environ, {"GROQ_API_KEY": "primary-key", "GROQ_API_KEY_BACKUP": "backup-key"}):
            res = generate_shadow_assessment(
                bundle,
                max_retries=2,
                sleep_fn=sleeps.append,
                http_fn=daily_429_http,
            )
        self.assertEqual(res["status"], "rate_limited")
        self.assertTrue(res["daily_exhausted"])
        self.assertEqual(res["limit_scope"], "tokens_per_day")
        self.assertEqual(seen_keys, ["primary-key", "backup-key"])
        self.assertEqual(sleeps, [])
        diag = res["provider_diagnostic"]
        self.assertEqual(diag["http_status"], 429)
        self.assertEqual(diag["limit_scope"], "tokens_per_day")
        self.assertTrue(diag["daily_exhausted"])
        self.assertEqual(diag["attempts"], 2)
        self.assertNotIn(secret, json.dumps(diag))

        bundle["shadow"] = res
        public = to_public_bundle(bundle, allow_public_stance=True)
        self.assertEqual(find_shadow_leakage(public), [])
        self.assertNotIn(secret, json.dumps(public))

        # Retry-After > 300s also classifies as daily exhausted without wasting retries.
        calls_ra = []

        def long_retry_after(*args, **kwargs):
            calls_ra.append(1)
            raise urllib.error.HTTPError(
                url="https://api.groq.com/openai/v1/chat/completions",
                code=429,
                msg="Too Many Requests",
                hdrs={"Retry-After": "900"},
                fp=io.BytesIO(b""),
            )

        res_ra = generate_shadow_assessment(
            bundle, api_key="only-key", max_retries=2, sleep_fn=sleeps.append, http_fn=long_retry_after,
        )
        self.assertEqual(len(calls_ra), 1)
        self.assertTrue(res_ra["daily_exhausted"])
        self.assertEqual(res_ra["retry_after_seconds"], 900)
        self.assertEqual(sleeps, [])

    def test_groq_429_per_minute_uses_reset_header_and_recovers(self):
        import io
        import urllib.error

        bundle = build_bundle(_sample_market(), _sample_brief())
        calls = []
        sleeps = []

        def tpm_then_ok(prompt, *, model_id, api_key, timeout):
            calls.append(1)
            if len(calls) == 1:
                body = json.dumps({
                    "error": {
                        "message": "Rate limit reached for tokens per minute (TPM).",
                        "type": "tokens",
                    }
                }).encode("utf-8")
                raise urllib.error.HTTPError(
                    url="https://api.groq.com/openai/v1/chat/completions",
                    code=429,
                    msg="Too Many Requests",
                    hdrs={"x-ratelimit-reset-tokens": "22.4s", "x-ratelimit-remaining-tokens": "0"},
                    fp=io.BytesIO(body),
                )
            return _valid_candidate(bundle), {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80}

        res = generate_shadow_assessment(
            bundle, api_key="only-key", max_retries=2, sleep_fn=sleeps.append, http_fn=tpm_then_ok,
        )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["valid"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [23])

    def test_tpm_retry_floors_and_private_token_diagnostics(self):
        import io
        import os
        import urllib.error
        from contextlib import redirect_stdout
        from unittest.mock import patch

        bundle = build_bundle(_sample_market(), _sample_brief())
        for reset, expected in (("1s", [15, 30]), ("105s", [105, 105])):
            with self.subTest(reset=reset):
                waits, prompts = [], []
                output = io.StringIO()

                def provider(prompt, **kwargs):
                    prompts.append(prompt)
                    if len(prompts) == 3:
                        return _valid_candidate(bundle), {
                            "prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180,
                        }
                    raise urllib.error.HTTPError("mock", 429, "limited", {
                        "Retry-After": "1", "x-ratelimit-reset-tokens": reset,
                        "x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "8000",
                    }, io.BytesIO(b'{"error":{"message":"TPM limit. Used 6432, Requested 1700. Try again in 1s. private-body"}}'))

                with patch.dict(os.environ, {"MONITOR_RESEARCH_SUMMARY": "test"}, clear=True), redirect_stdout(output):
                    result = generate_shadow_assessment(
                        bundle, api_key="private-key", http_fn=provider, sleep_fn=waits.append,
                    )
                self.assertTrue(result["valid"])
                self.assertEqual(waits, expected)
                log = output.getvalue()
                for sensitive in ("private-key", "private-body", "INPUT BUNDLE"):
                    self.assertNotIn(sensitive, log)
                first, second, success = map(json.loads, log.splitlines())
                self.assertEqual([first["wait_s"], second["wait_s"]], expected)
                self.assertEqual(first["retry_header_s"], 1)
                self.assertEqual(first["token_reset_s"], int(reset[:-1]))
                self.assertEqual(first["token_limit"], 8000)
                self.assertEqual(first["used_tokens"], 6432)
                self.assertEqual(first["requested_tokens"], 1700)
                self.assertEqual(first["remaining_tokens"], 8000)
                self.assertEqual(success["prompt_bytes"], len(prompts[0].encode()))
                self.assertEqual(success["prompt_chars"], len(prompts[0]))
                self.assertEqual(success["attempts"], 3)
                self.assertEqual(success["total_tokens"], 180)

    def test_groq_5xx_retries_on_single_key_and_recovers(self):
        import io
        import urllib.error

        bundle = build_bundle(_sample_market(), _sample_brief())
        calls = []
        sleeps = []

        def err503_then_ok(prompt, *, model_id, api_key, timeout):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    url="https://api.groq.com/openai/v1/chat/completions",
                    code=503,
                    msg="Service Unavailable",
                    hdrs={},
                    fp=io.BytesIO(b"upstream error"),
                )
            return _valid_candidate(bundle), {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80}

        res = generate_shadow_assessment(
            bundle, api_key="only-key", max_retries=2, sleep_fn=sleeps.append, http_fn=err503_then_ok,
        )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["valid"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [5])

    def test_prompt_rounds_floats_without_mutating_bundle_and_validates(self):
        market = _sample_market(ticker="MSFT", session_date="2026-12-31")
        market["observations"][0]["close"] = 476.540009
        market["observations"][-6]["close"] = 460.209991
        market["observations"][-1]["close"] = 457.309998
        market["returns"]["5"]["pct"] = -1.051234
        market["returns"]["20"]["pct"] = -4.035341

        brief = _sample_brief(ticker="MSFT", session_date="2026-12-31")
        brief["cutoff"] = "2026-12-31T18:35:00-05:00"
        brief["collection_at"] = "2026-12-31T18:35:00-05:00"
        brief["articles"][0]["published_at"] = "2026-12-31T10:00:00-05:00"
        brief["articles"][0]["first_observed_at"] = "2026-12-31T18:35:00-05:00"
        brief["articles"][0]["sentiment"]["score"] = 0.797732

        bundle = build_bundle(market, brief)
        orig_market = copy.deepcopy(bundle["market"])
        orig_articles = copy.deepcopy(bundle["articles"])

        prompt = _build_assessment_prompt(bundle)
        self.assertIn("at most two decimal places", prompt)
        payload = json.loads(prompt.split("INPUT BUNDLE:\n", 1)[1])

        closes_by_id = {obs["id"]: obs["close"] for obs in payload["key_observations"]}
        self.assertEqual(closes_by_id[market["observations"][0]["id"]], 476.54)
        self.assertEqual(closes_by_id[market["observations"][-6]["id"]], 460.21)
        self.assertEqual(closes_by_id[market["observations"][-1]["id"]], 457.31)
        self.assertEqual(payload["returns"]["5"]["pct"], -1.05)
        self.assertEqual(payload["returns"]["20"]["pct"], -4.04)
        self.assertEqual(payload["articles"][0]["sentiment"]["score"], 0.8)

        # Ensure the source bundle was never mutated.
        self.assertEqual(bundle["market"], orig_market)
        self.assertEqual(bundle["articles"], orig_articles)

        # Candidate citing the rounded 2-decimal values validates cleanly against the raw 6-decimal bundle.
        candidate = _valid_candidate(bundle, stance="Wait")
        obs_start = market["observations"][-6]["id"]
        obs_end = market["observations"][-1]["id"]
        candidate["reasons"] = [
            {
                "text": "The 5-session return was -1.05%.",
                "evidence_ids": [obs_start, obs_end],
            },
            {
                "text": "Shares closed at $457.31 with article sentiment score 0.80.",
                "evidence_ids": [obs_end, "art-1"],
            },
        ]
        result = validate_assessment(bundle, candidate)
        self.assertTrue(result["valid"], result["errors"])


if __name__ == "__main__":
    unittest.main()
