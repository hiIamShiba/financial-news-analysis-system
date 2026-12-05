# Ticker Research Dashboard — Release Scorecard

**Evaluated at:** 2026-12-05 19:34:01Z  
**Engineering Complete:** YES (offline brief selection, bundle assembly, validator, atomic publication, rollback, telemetry, and evaluation harness implemented and tested)  
**Public Stance Approved:** PENDING — awaiting 60 prospective sessions and full Gate A human adjudication; public stance stays withheld

## Gate A — Factual Fidelity & Evidence Representation

### Automated Checks

| Metric | Observed | Target |
| --- | --- | --- |
| Bundles checked | 30 | >= 1 |
| Automated pass rate | 100.00% (30/30) | 100.00% |
| Identity failures | 0 | 0 |
| Numeric failures | 0 | 0 |
| Cutoff failures | 0 | 0 |
| Citation failures | 0 | 0 |
| Shadow/credential leakage | 0 | 0 |

- **Stance coverage:** `{"Consider buying": 0, "Wait": 0, "Avoid buying": 0, "Insufficient evidence": 0, "withheld": 19, "unavailable": 11}`
- **Abstention reasons:** `{"stale_collection": 15, "provider_rate_limited": 11}`

### Human Adjudication

| Metric | Observed | Target |
| --- | --- | --- |
| Reviewed claims | 0 | >= 100 |
| Distinct reports | 0 | >= 30 |
| Supported rate | 0.00% | >= 95.00% |
| Materially misleading claims | 0 | 0 |
| Gate A Human Status | PENDING | PASS |

## Gate B — Forward Paper-Run Evaluation (15-Ticker Universe, 5-Session Horizon)

| Metric | Observed | Target |
| --- | --- | --- |
| Prospective decision sessions | 0 | >= 60 |
| Matured `Consider buying` calls | 0 | >= 50 |
| Distinct tickers with buy calls | 0 | >= 5 |
| Directional coverage | 0.00% | Informational |
| Excluded historical reconstructions | 0 | Excluded from claims |
| Default transaction cost | 10.0 bps/side | Sensitivity: 0 & 25 bps |
| Gate B Status | PENDING | PASS |

### Policy & Baseline Comparison (Net 5-Session Return)

| Policy | Mean Net Return (%) | Mean Exposure | Mean Turnover | Worst Cohort Loss (%) |
| --- | --- | --- | --- | --- |
| `model` | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| `always_buy` | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| `stay_cash` | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| `positive_trailing_5d` | 0.0000 | 0.0000 | 0.0000 | 0.0000 |

### Paired Cohort Differences vs Baselines (Block Length = 10)

| Baseline | Mean Diff (%) | 95% Block Bootstrap CI | Sensitivity (Block 5) | Sensitivity (Block 20) |
| --- | --- | --- | --- | --- |
| `always_buy` | 0.0000 | [0.0, 0.0] | [0.0, 0.0] | [0.0, 0.0] |
| `stay_cash` | 0.0000 | [0.0, 0.0] | [0.0, 0.0] | [0.0, 0.0] |
| `positive_trailing_5d` | 0.0000 | [0.0, 0.0] | [0.0, 0.0] | [0.0, 0.0] |

## Release Decision

- **Public dashboard (market + cited company brief):** Ready to ship with public stances `withheld` (`assessment: null`).
- **Public purchase stances:** **WITHHELD** until Gate A human review (>= 100 claims / >= 30 reports / >= 95% supported / 0 misleading) and Gate B forward paper run (>= 60 prospective sessions / >= 50 matured buy calls / CI lower bound > 0 vs all 3 baselines) both pass.
