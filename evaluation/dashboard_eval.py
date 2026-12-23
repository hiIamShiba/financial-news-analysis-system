"""Offline Gate A (factual fidelity) and Gate B (forward paper-run) evaluator."""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.app.assessment_pipeline import (
    ALLOWED_STANCES,
    find_shadow_leakage,
    validate_assessment,
)

UNIVERSE_15 = (
    "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "BRK-B",
    "LLY", "V", "JPM", "WMT", "JNJ", "MA", "PG",
)
BASELINES = ("always_buy", "stay_cash", "positive_trailing_5d")


def load_bundles_from_dir(root_dir: Path | str, *, include_superseded: bool = False) -> list[dict]:
    """Load published or fixture bundles under root_dir, following index.json by default."""
    root = Path(root_dir)
    if (root / "research" / "v1").is_dir():
        search_root = root / "research" / "v1"
    else:
        search_root = root
    if not include_superseded:
        index_paths = sorted(search_root.glob("*/index.json"))
        if index_paths:
            bundles: list[dict] = []
            for idx_path in index_paths:
                ticker_dir = idx_path.parent
                index_data = json.loads(idx_path.read_text(encoding="utf-8"))
                for entry in sorted(
                    index_data.get("sessions", []),
                    key=lambda s: (s.get("session_date", ""), s.get("bundle_id", "")),
                ):
                    rel_path = entry.get("path")
                    if not rel_path:
                        continue
                    bundle_path = ticker_dir / rel_path
                    if bundle_path.is_file():
                        bundles.append(json.loads(bundle_path.read_text(encoding="utf-8")))
            return bundles
    bundle_paths = sorted(search_root.glob("*/bundles/*.json"))
    return [json.loads(p.read_text(encoding="utf-8")) for p in bundle_paths]


def evaluate_gate_a_automated(bundles: list[dict]) -> dict:
    """Run 100% automated identity, numeric, cutoff, citation, schema, and leakage checks."""
    identity_failures = 0
    numeric_failures = 0
    cutoff_failures = 0
    citation_failures = 0
    schema_failures = 0
    leakage_failures = 0
    passed_bundles = 0

    stance_coverage: dict[str, int] = {s: 0 for s in ALLOWED_STANCES}
    stance_coverage["withheld"] = 0
    stance_coverage["unavailable"] = 0
    abstention_reasons: dict[str, int] = {}
    failure_examples: list[dict] = []

    for bundle in bundles:
        bundle_id = bundle.get("bundle_id", "unknown")
        ticker = bundle.get("ticker", "unknown")
        status = bundle.get("assessment_status", "unavailable")
        assessment = bundle.get("assessment")
        bundle_errors: list[str] = []

        leaks = find_shadow_leakage(bundle)
        if leaks:
            leakage_failures += 1
            bundle_errors.extend(f"leak:{p}" for p in leaks)

        article_ids = {str(a["id"]) for a in (bundle.get("articles") or [])}
        for evt in bundle.get("events") or []:
            for aid in evt.get("article_ids") or []:
                if str(aid) not in article_ids:
                    citation_failures += 1
                    bundle_errors.append(f"unresolved_event_article:{aid}")

        for gap in bundle.get("gaps") or []:
            code = gap.get("code") if isinstance(gap, dict) else str(gap)
            abstention_reasons[code] = abstention_reasons.get(code, 0) + 1

        if status == "published" and isinstance(assessment, dict):
            stance = assessment.get("stance", "Insufficient evidence")
            if stance in stance_coverage:
                stance_coverage[stance] += 1
            res = validate_assessment(bundle, assessment)
            if not res["valid"]:
                for err in res["errors"]:
                    bundle_errors.append(err)
                    if err.startswith(("ticker_mismatch", "bundle_id_mismatch", "invalid_stance", "invalid_horizon")):
                        identity_failures += 1
                    elif err.startswith("numeric_mismatch"):
                        numeric_failures += 1
                    elif err.startswith("cutoff_violation"):
                        cutoff_failures += 1
                    elif err.startswith(("unknown_evidence_id", "directional_missing", "missing_evidence_ids")):
                        citation_failures += 1
                    else:
                        schema_failures += 1
        elif status == "withheld":
            stance_coverage["withheld"] += 1
            if assessment is not None:
                identity_failures += 1
                bundle_errors.append("withheld_bundle_has_non_null_assessment")
        else:
            stance_coverage["unavailable"] += 1
            if assessment is not None:
                identity_failures += 1
                bundle_errors.append("unavailable_bundle_has_non_null_assessment")

        if bundle_errors:
            failure_examples.append({"bundle_id": bundle_id, "ticker": ticker, "errors": bundle_errors})
        else:
            passed_bundles += 1

    total = len(bundles)
    return {
        "total_bundles": total,
        "passed_bundles": passed_bundles,
        "pass_rate": round(passed_bundles / total, 4) if total else 0.0,
        "identity_failures": identity_failures,
        "numeric_failures": numeric_failures,
        "cutoff_failures": cutoff_failures,
        "citation_failures": citation_failures,
        "schema_failures": schema_failures,
        "leakage_failures": leakage_failures,
        "stance_coverage": stance_coverage,
        "abstention_reasons": abstention_reasons,
        "failure_examples": failure_examples[:10],
        "passed": total > 0 and passed_bundles == total,
    }


def load_human_reviews(path: Path | str) -> list[dict]:
    """Load human claim-review adjudication records from JSON or JSONL."""
    target = Path(path)
    if not target.is_file():
        return []
    text = target.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if text.startswith("["):
        return json.loads(text)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def evaluate_gate_a_human(reviews: list[dict]) -> dict:
    """Score human factual-claim adjudication against Gate A targets."""
    if not reviews:
        return {
            "total_claims": 0,
            "distinct_reports": 0,
            "supported_claims": 0,
            "unsupported_claims": 0,
            "unevaluable_claims": 0,
            "disputed_claims": 0,
            "adjudicated_claims": 0,
            "materially_misleading_claims": 0,
            "support_rate": 0.0,
            "passed": False,
        }

    supported = 0
    unsupported = 0
    unevaluable = 0
    disputed = 0
    adjudicated = 0
    materially_misleading = 0
    reports: set[str] = set()

    for row in reviews:
        report_id = str(row.get("report_id") or f"{row.get('ticker')}:{row.get('session_date')}")
        reports.add(report_id)
        r1 = str(row.get("reviewer_1_verdict") or "unevaluable").lower()
        r2 = row.get("reviewer_2_verdict")
        adj = row.get("adjudicated_verdict")

        if r2 is not None and str(r2).lower() != r1:
            disputed += 1
        if adj is not None:
            adjudicated += 1
            verdict = str(adj).lower()
        elif r2 is not None:
            verdict = str(r2).lower()
        else:
            verdict = r1

        if verdict == "supported":
            supported += 1
        elif verdict == "unsupported":
            unsupported += 1
        else:
            unevaluable += 1

        if row.get("materially_misleading"):
            materially_misleading += 1

    total = len(reviews)
    support_rate = round(supported / total, 4) if total else 0.0
    passed = (
        total >= 100
        and len(reports) >= 30
        and support_rate >= 0.95
        and materially_misleading == 0
    )
    return {
        "total_claims": total,
        "distinct_reports": len(reports),
        "supported_claims": supported,
        "unsupported_claims": unsupported,
        "unevaluable_claims": unevaluable,
        "disputed_claims": disputed,
        "adjudicated_claims": adjudicated,
        "materially_misleading_claims": materially_misleading,
        "support_rate": support_rate,
        "passed": passed,
    }


def _net_return_pct(decision: dict, fee_bps_per_side: float) -> float | None:
    fee = fee_bps_per_side / 10000.0
    entry_open = decision.get("entry_open")
    exit_close = decision.get("exit_close")
    if entry_open is not None and exit_close is not None and float(entry_open) > 0:
        gross_ratio = (float(exit_close) * (1.0 - fee)) / (float(entry_open) * (1.0 + fee))
        return (gross_ratio - 1.0) * 100.0
    gross_pct = decision.get("gross_return_pct")
    if gross_pct is not None:
        gross_ratio = (1.0 + float(gross_pct) / 100.0) * (1.0 - fee) / (1.0 + fee)
        return (gross_ratio - 1.0) * 100.0
    return None


def build_gate_b_cohorts(
    bundles: list[dict],
    price_bars_by_ticker: dict[str, list[dict]],
) -> tuple[list[dict], dict]:
    """Align prospective bundles to 5-session forward open-to-close returns, excluding reconstructions."""
    excluded_reconstruction = 0
    unmatured = 0
    by_session: dict[str, list[dict]] = {}

    bar_index_by_ticker: dict[str, tuple[list[dict], dict[str, int]]] = {}
    for ticker, bars in price_bars_by_ticker.items():
        ordered = sorted(bars, key=lambda b: b["session_date"])
        idx_map = {b["session_date"]: i for i, b in enumerate(ordered)}
        bar_index_by_ticker[ticker] = (ordered, idx_map)

    for bundle in bundles:
        if bundle.get("availability_mode") == "historical_reconstruction" or bundle.get("is_demo_sample"):
            excluded_reconstruction += 1
            continue

        ticker = bundle["ticker"]
        session_date = bundle["session_date"]
        bars, idx_map = bar_index_by_ticker.get(ticker, ([], {}))
        if session_date not in idx_map:
            unmatured += 1
            continue

        pub_idx = idx_map[session_date]
        entry_idx = pub_idx + 1
        exit_idx = entry_idx + 4  # 5th session including entry day
        if exit_idx >= len(bars):
            unmatured += 1
            continue

        entry_open = float(bars[entry_idx]["open"])
        exit_close = float(bars[exit_idx]["close"])
        ret_5 = ((bundle.get("market") or {}).get("returns") or {}).get("5") or {}
        trailing_5d = ret_5.get("pct")

        assessment = bundle.get("assessment")
        stance = assessment.get("stance") if isinstance(assessment, dict) else "Insufficient evidence"

        by_session.setdefault(session_date, []).append({
            "ticker": ticker,
            "stance": stance,
            "availability_mode": bundle.get("availability_mode", "recorded"),
            "trailing_5d_pct": trailing_5d,
            "entry_session": bars[entry_idx]["session_date"],
            "exit_session": bars[exit_idx]["session_date"],
            "entry_open": entry_open,
            "exit_close": exit_close,
        })

    cohorts = [
        {"session_date": sess, "decisions": sorted(decs, key=lambda d: d["ticker"])}
        for sess, decs in sorted(by_session.items())
    ]
    return cohorts, {
        "excluded_historical_reconstruction": excluded_reconstruction,
        "unmatured_bundles": unmatured,
    }


def _block_bootstrap_ci(
    values: list[float],
    block_length: int,
    n_bootstrap: int,
    seed: int,
) -> tuple[float, float]:
    n = len(values)
    if n == 0:
        return (0.0, 0.0)
    if n == 1:
        val = round(values[0], 4)
        return (val, val)

    rng = random.Random(seed)
    eff_block = max(1, min(block_length, n))
    max_start = max(0, n - eff_block)
    means: list[float] = []

    for _ in range(n_bootstrap):
        sample: list[float] = []
        while len(sample) < n:
            start = rng.randint(0, max_start) if max_start > 0 else 0
            sample.extend(values[start:start + eff_block])
        sample = sample[:n]
        means.append(sum(sample) / n)

    means.sort()
    low_idx = max(0, min(n_bootstrap - 1, int(math.floor(0.025 * (n_bootstrap - 1)))))
    high_idx = max(0, min(n_bootstrap - 1, int(math.ceil(0.975 * (n_bootstrap - 1)))))
    return (round(means[low_idx], 4), round(means[high_idx], 4))


def _simulate_cohorts(cohorts: list[dict], fee_bps_per_side: float) -> dict:
    policy_names = ("model", *BASELINES)
    cohort_returns: dict[str, list[float]] = {name: [] for name in policy_names}
    cohort_exposures: dict[str, list[float]] = {name: [] for name in policy_names}
    cohort_turnovers: dict[str, list[float]] = {name: [] for name in policy_names}
    returns_by_stance: dict[str, list[float]] = {s: [] for s in ALLOWED_STANCES}

    matured_buy_calls = 0
    buy_tickers: set[str] = set()
    directional_calls = 0
    total_eligible = 0
    excluded_reconstruction = 0

    for cohort in cohorts:
        eligible = [
            d for d in (cohort.get("decisions") or [])
            if d.get("availability_mode", "recorded") != "historical_reconstruction"
            and _net_return_pct(d, fee_bps_per_side) is not None
        ]
        excluded_reconstruction += sum(
            1 for d in (cohort.get("decisions") or [])
            if d.get("availability_mode") == "historical_reconstruction"
        )
        if not eligible:
            continue

        n = len(eligible)
        weight = 1.0 / n
        total_eligible += n

        ret_sum = {name: 0.0 for name in policy_names}
        exp_sum = {name: 0.0 for name in policy_names}

        for dec in eligible:
            net_ret = _net_return_pct(dec, fee_bps_per_side)
            assert net_ret is not None
            stance = dec.get("stance") or "Insufficient evidence"
            if stance in returns_by_stance:
                returns_by_stance[stance].append(net_ret)
            if stance in ("Consider buying", "Avoid buying"):
                directional_calls += 1
            if stance == "Consider buying":
                matured_buy_calls += 1
                buy_tickers.add(dec["ticker"])
                ret_sum["model"] += weight * net_ret
                exp_sum["model"] += weight

            ret_sum["always_buy"] += weight * net_ret
            exp_sum["always_buy"] += weight

            trailing_5d = dec.get("trailing_5d_pct")
            if trailing_5d is not None and float(trailing_5d) > 0:
                ret_sum["positive_trailing_5d"] += weight * net_ret
                exp_sum["positive_trailing_5d"] += weight

        for name in policy_names:
            cohort_returns[name].append(ret_sum[name])
            cohort_exposures[name].append(exp_sum[name])
            # Round-trip turnover per cohort = entry + exit of deployed allocation.
            cohort_turnovers[name].append(2.0 * exp_sum[name])

    return {
        "cohort_returns": cohort_returns,
        "cohort_exposures": cohort_exposures,
        "cohort_turnovers": cohort_turnovers,
        "returns_by_stance": returns_by_stance,
        "prospective_sessions": len(cohort_returns["model"]),
        "matured_buy_calls": matured_buy_calls,
        "distinct_buy_tickers": len(buy_tickers),
        "directional_coverage": round(directional_calls / total_eligible, 4) if total_eligible else 0.0,
        "excluded_historical_reconstruction": excluded_reconstruction,
    }


def evaluate_gate_b(
    cohorts: list[dict],
    *,
    fee_bps_per_side: float = 10.0,
    sensitivity_bps: tuple[float, ...] = (0.0, 25.0),
    block_length: int = 10,
    sensitivity_blocks: tuple[int, ...] = (5, 20),
    n_bootstrap: int = 1000,
    seed: int = 42,
) -> dict:
    """Evaluate Gate B forward paper-run cohorts against frozen baselines and CIs."""
    primary = _simulate_cohorts(cohorts, fee_bps_per_side)
    n_sessions = primary["prospective_sessions"]

    policies_summary: dict[str, dict] = {}
    for name in ("model", *BASELINES):
        rets = primary["cohort_returns"][name]
        exps = primary["cohort_exposures"][name]
        turns = primary["cohort_turnovers"][name]
        policies_summary[name] = {
            "mean_net_return_pct": round(sum(rets) / len(rets), 4) if rets else 0.0,
            "mean_exposure": round(sum(exps) / len(exps), 4) if exps else 0.0,
            "mean_turnover": round(sum(turns) / len(turns), 4) if turns else 0.0,
            "worst_cohort_loss_pct": round(min(rets), 4) if rets else 0.0,
        }

    paired_differences: dict[str, dict] = {}
    model_rets = primary["cohort_returns"]["model"]
    for idx, baseline in enumerate(BASELINES):
        base_rets = primary["cohort_returns"][baseline]
        diffs = [m - b for m, b in zip(model_rets, base_rets)]
        mean_diff = round(sum(diffs) / len(diffs), 4) if diffs else 0.0
        ci_low, ci_high = _block_bootstrap_ci(diffs, block_length, n_bootstrap, seed + idx)
        block_sens = {
            str(blk): list(_block_bootstrap_ci(diffs, blk, n_bootstrap, seed + idx + blk))
            for blk in sensitivity_blocks
        }
        paired_differences[baseline] = {
            "mean_diff_pct": mean_diff,
            "ci_95": [ci_low, ci_high],
            "block_length": block_length,
            "block_sensitivity": block_sens,
        }

    cost_sensitivity: dict[str, dict] = {}
    for bps in sensitivity_bps:
        sim = _simulate_cohorts(cohorts, bps)
        m_rets = sim["cohort_returns"]["model"]
        cost_sensitivity[str(bps)] = {
            "mean_net_return_pct": round(sum(m_rets) / len(m_rets), 4) if m_rets else 0.0,
            "paired_mean_diffs": {
                b: round(
                    sum(m - br for m, br in zip(m_rets, sim["cohort_returns"][b])) / len(m_rets),
                    4,
                )
                if m_rets
                else 0.0
                for b in BASELINES
            },
        }

    mean_return_by_stance = {
        stance: round(sum(vals) / len(vals), 4) if vals else None
        for stance, vals in primary["returns_by_stance"].items()
    }

    gate_passed = (
        n_sessions >= 60
        and primary["matured_buy_calls"] >= 50
        and primary["distinct_buy_tickers"] >= 5
        and all(
            d["mean_diff_pct"] > 0.0 and d["ci_95"][0] > 0.0
            for d in paired_differences.values()
        )
    )

    return {
        "universe": list(UNIVERSE_15),
        "horizon_sessions": 5,
        "fee_bps_per_side": fee_bps_per_side,
        "prospective_sessions": n_sessions,
        "matured_buy_calls": primary["matured_buy_calls"],
        "distinct_buy_tickers": primary["distinct_buy_tickers"],
        "directional_coverage": primary["directional_coverage"],
        "excluded_historical_reconstruction": primary["excluded_historical_reconstruction"],
        "mean_return_by_stance": mean_return_by_stance,
        "policies": policies_summary,
        "paired_differences": paired_differences,
        "cost_sensitivity": cost_sensitivity,
        "passed": gate_passed,
    }


def render_scorecard_markdown(eval_result: dict, *, evaluated_at: str | None = None) -> str:
    """Render the dated markdown scorecard distinguishing engineering vs public-stance approval."""
    stamp = evaluated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    gate_a_auto = eval_result["gate_a_automated"]
    gate_a_human = eval_result["gate_a_human"]
    gate_b = eval_result["gate_b"]

    public_approved = bool(gate_a_auto["passed"] and gate_a_human["passed"] and gate_b["passed"])
    stance_cov = gate_a_auto.get("stance_coverage") or {}
    published_pending_count = sum(stance_cov.get(s, 0) for s in ALLOWED_STANCES)
    if public_approved:
        public_decision = "APPROVED"
    elif published_pending_count > 0:
        public_decision = (
            "PENDING — research preview published with pending badge (`gate_status: \"pending\"`); "
            "verified badge withheld pending Gate A human review and Gate B forward paper run"
        )
    else:
        public_decision = "PENDING — awaiting 60 prospective sessions and full Gate A human adjudication; public stance stays withheld"

    lines = [
        "# Ticker Research Dashboard — Release Scorecard",
        "",
        f"**Evaluated at:** {stamp}  ",
        "**Engineering Complete:** YES (offline brief selection, bundle assembly, validator, atomic publication, rollback, telemetry, and evaluation harness implemented and tested)  ",
        f"**Public Stance Approved:** {public_decision}",
        "",
        "## Gate A — Factual Fidelity & Evidence Representation",
        "",
        "### Automated Checks",
        "",
        "| Metric | Observed | Target |",
        "| --- | --- | --- |",
        f"| Bundles checked | {gate_a_auto['total_bundles']} | >= 1 |",
        f"| Automated pass rate | {gate_a_auto['pass_rate']:.2%} ({gate_a_auto['passed_bundles']}/{gate_a_auto['total_bundles']}) | 100.00% |",
        f"| Identity failures | {gate_a_auto['identity_failures']} | 0 |",
        f"| Numeric failures | {gate_a_auto['numeric_failures']} | 0 |",
        f"| Cutoff failures | {gate_a_auto['cutoff_failures']} | 0 |",
        f"| Citation failures | {gate_a_auto['citation_failures']} | 0 |",
        f"| Schema/structure failures | {gate_a_auto.get('schema_failures', 0)} | 0 |",
        f"| Shadow/credential leakage | {gate_a_auto['leakage_failures']} | 0 |",
        "",
        f"- **Stance coverage:** `{json.dumps(gate_a_auto['stance_coverage'])}`",
        f"- **Abstention reasons:** `{json.dumps(gate_a_auto['abstention_reasons'])}`",
        "",
        "### Human Adjudication",
        "",
        "| Metric | Observed | Target |",
        "| --- | --- | --- |",
        f"| Reviewed claims | {gate_a_human['total_claims']} | >= 100 |",
        f"| Distinct reports | {gate_a_human['distinct_reports']} | >= 30 |",
        f"| Supported rate | {gate_a_human['support_rate']:.2%} | >= 95.00% |",
        f"| Materially misleading claims | {gate_a_human['materially_misleading_claims']} | 0 |",
        f"| Gate A Human Status | {'PASS' if gate_a_human['passed'] else 'PENDING'} | PASS |",
        "",
        "## Gate B — Forward Paper-Run Evaluation (15-Ticker Universe, 5-Session Horizon)",
        "",
        "| Metric | Observed | Target |",
        "| --- | --- | --- |",
        f"| Prospective decision sessions | {gate_b['prospective_sessions']} | >= 60 |",
        f"| Matured `Consider buying` calls | {gate_b['matured_buy_calls']} | >= 50 |",
        f"| Distinct tickers with buy calls | {gate_b['distinct_buy_tickers']} | >= 5 |",
        f"| Directional coverage | {gate_b['directional_coverage']:.2%} | Informational |",
        f"| Excluded historical reconstructions | {gate_b['excluded_historical_reconstruction']} | Excluded from claims |",
        f"| Default transaction cost | {gate_b['fee_bps_per_side']} bps/side | Sensitivity: 0 & 25 bps |",
        f"| Gate B Status | {'PASS' if gate_b['passed'] else 'PENDING'} | PASS |",
        "",
        "### Policy & Baseline Comparison (Net 5-Session Return)",
        "",
        "| Policy | Mean Net Return (%) | Mean Exposure | Mean Turnover | Worst Cohort Loss (%) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for pname, stats in gate_b["policies"].items():
        lines.append(
            f"| `{pname}` | {stats['mean_net_return_pct']:.4f} | {stats['mean_exposure']:.4f} | "
            f"{stats['mean_turnover']:.4f} | {stats['worst_cohort_loss_pct']:.4f} |"
        )

    lines.extend([
        "",
        "### Paired Cohort Differences vs Baselines (Block Length = 10)",
        "",
        "| Baseline | Mean Diff (%) | 95% Block Bootstrap CI | Sensitivity (Block 5) | Sensitivity (Block 20) |",
        "| --- | --- | --- | --- | --- |",
    ])
    for bname, diff in gate_b["paired_differences"].items():
        lines.append(
            f"| `{bname}` | {diff['mean_diff_pct']:.4f} | {diff['ci_95']} | "
            f"{diff['block_sensitivity'].get('5')} | {diff['block_sensitivity'].get('20')} |"
        )

    release_lines = (
        [
            "- **Public dashboard (market + cited company brief):** Live with `Verified · Gate A & B passed` badge.",
            "- **Public purchase stances:** **APPROVED** (Gate A and Gate B passed).",
        ]
        if public_approved
        else (
            [
                "- **Public dashboard (market + cited company brief):** Live with research-preview stances labeled `Research preview · Gate A/B pending (not investment advice)` (`gate_status: \"pending\"`).",
                "- **Verified purchase stances:** **PENDING** until Gate A human review (>= 100 claims / >= 30 reports / >= 95% supported / 0 misleading) and Gate B forward paper run (>= 60 prospective sessions / >= 50 matured buy calls / CI lower bound > 0 vs all 3 baselines) both pass.",
            ]
            if published_pending_count > 0
            else [
                "- **Public dashboard (market + cited company brief):** Ready to ship with public stances `withheld` (`assessment: null`).",
                "- **Public purchase stances:** **WITHHELD** until Gate A human review (>= 100 claims / >= 30 reports / >= 95% supported / 0 misleading) and Gate B forward paper run (>= 60 prospective sessions / >= 50 matured buy calls / CI lower bound > 0 vs all 3 baselines) both pass.",
            ]
        )
    )
    lines.extend([
        "",
        "## Release Decision",
        "",
        *release_lines,
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Gate A and Gate B dashboard release metrics.")
    parser.add_argument("--publish-dir", default=str(REPO_ROOT / "data" / "fixtures" / "reports"))
    parser.add_argument("--include-superseded", action="store_true", help="Include unindexed superseded rollback bundles.")
    parser.add_argument("--human-reviews", help="Optional JSON/JSONL file with human claim adjudications.")
    parser.add_argument("--cohorts", help="Optional JSON file with prospective Gate B cohorts.")
    parser.add_argument("--bars", help="Optional JSON file mapping ticker to daily OHLC bars to build Gate B cohorts.")
    parser.add_argument("--scorecard", default=str(REPO_ROOT / "docs" / "DASHBOARD_SCORECARD.md"))
    parser.add_argument("--out-json", help="Optional path to write machine-readable evaluation summary.")
    args = parser.parse_args(argv)

    bundles = load_bundles_from_dir(args.publish_dir, include_superseded=args.include_superseded)
    gate_a_auto = evaluate_gate_a_automated(bundles)
    reviews = load_human_reviews(args.human_reviews) if args.human_reviews else []
    gate_a_human = evaluate_gate_a_human(reviews)

    cohorts = []
    if args.cohorts and Path(args.cohorts).is_file():
        cohorts = json.loads(Path(args.cohorts).read_text(encoding="utf-8"))
    elif args.bars and Path(args.bars).is_file():
        bars_by_ticker = json.loads(Path(args.bars).read_text(encoding="utf-8"))
        cohorts, _meta = build_gate_b_cohorts(bundles, bars_by_ticker)
    gate_b = evaluate_gate_b(cohorts)

    result = {
        "gate_a_automated": gate_a_auto,
        "gate_a_human": gate_a_human,
        "gate_b": gate_b,
    }
    markdown = render_scorecard_markdown(result)
    scorecard_path = Path(args.scorecard)
    scorecard_path.parent.mkdir(parents=True, exist_ok=True)
    scorecard_path.write_text(markdown, encoding="utf-8")

    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    print(f"Wrote scorecard to {scorecard_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
