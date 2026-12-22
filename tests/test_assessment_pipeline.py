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
        self.assertEqual(seen_keys, ["primary-key", "primary-key", "backup-key"])
        self.assertEqual(sleeps, [2])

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


if __name__ == "__main__":
    unittest.main()
