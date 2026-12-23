# How the collector reports production health

**Feature specifications.** Use these rules with the [delivery plan](MONITORING_PLAN.md). Phases 1–4 are deployed (Phase 4 is in its 14-day observation period from December 22, 2026 through January 5, 2027). The numerical thresholds below are active defaults subject to review after the observation period.

## M1. Scheduled refreshes

**Operator question.** Did the expected run start, and when is the next one?

- Create one expected slot per New York calendar day at 18:30, including weekends and exchange holidays. Use the named zone `America/New_York`. Display the next occurrence in Vietnam time with its date and zone. It falls at 05:30 or 06:30 the following day.
- Compare the observed scheduler configuration with the expected schedule. Show enabled state, last attempt, next invocation and last successful check. Flag a paused scheduler or a changed schedule immediately. Preserve expected slots during pauses.
- Allow 15 minutes for startup. A confirmed invocation error fails immediately. After the grace period, mark a slot missed only when current execution evidence confirms no scheduled start. Missing access yields Unknown.
- A late scheduled start changes the slot to Running and retains the delay flag. A manual execution can restore freshness. It never fills a scheduled slot.
- Flag an unfinished refresh after 45 minutes from its expected start. Keep its actual stage visible. Measure the age of the last verified data from its collection completion time. Flag it stale after 26 hours, even if another run is underway.

## M2. Execution identity and evidence

**Operator question.** Which articles, research results and deployment belong to this attempt?

| Record | Required fields and rules |
| --- | --- |
| Schedule | Expected instant in UTC, schedule version, observed scheduler state, attempt time, observation time |
| Execution | Source, provider execution ID, attempt number, trigger, optional scheduled instant, start, finish and outcome. Use source, ID and attempt as the unique key. |
| Stage | Execution key, stage name, state, reason code, observation time, optional start and finish, counts and evidence reference |
| Publication | Execution key, full pushed revision, matching workflow attempt, production verification time or explicit skip reason |

Store offset-aware timestamps. Preserve collection history schema v1. Write new collection fields under v2. Keep provider IDs as strings when matching. Store the pushed revision separately after the commit exists. Keep ownership links and raw logs private.

Prefer an exact execution key. For old records without IDs, accept only one complete collection interval inside exactly one execution, with no competing record. Mark that match as inferred. Leave ambiguous records unmatched. Time proximity alone cannot establish deployment success. Use the matching revision and workflow attempt, including manual dispatches.

## M3. Pipeline stages

**Reader question.** How far did the latest refresh get?

| Stage | Evidence required for success | Exception or failure |
| --- | --- | --- |
| Scheduler | Enabled configuration matches the intended cadence and the due invocation succeeded | A manual run bypasses this stage. Show scheduler health separately. |
| Collection | Successful query with a recorded window, ticker results, archive size and new IDs | A completed zero-result query is valid. Preserve cap, zero-volume, low-volume and retry alerts with their original severity. |
| Classification | Every new ID has a valid label and score. Record edits separately. Confirm raw and processed ID sets agree. | Missing labels or mismatched IDs fail validation. Skip inference only when neither new nor edited text needs scoring. |
| Research | Persist expected session and ticker counts, valid reports, reused reports, missing coverage, invalid reports, provider failures and elapsed time | Skip when no session is due or all required reports are already current. Missing required coverage fails. Recovered provider warnings degrade the run. |
| Snapshot | Successful push of the expected revision with the required artifacts | Record an explicit unchanged outcome if no publishable data changed. A failed push fails this stage. |
| Checks | Required checks passed for the exact revision | A failed check fails the stage. A queued check stays pending. |
| Publication | The production file verification step passed for that revision | A failed verification fails the stage. A manual recovery with an explicit no-change outcome may skip checks and publication. |

Each stage shows Pending, Running, Passed, Skipped, Failed or Unknown with a reason. Use Pending only while a known prerequisite or queued action is outstanding. Missing evidence after completion is Unknown. Mark stages blocked by an earlier failure as Skipped with the blocking stage named.

Keep the latest attempt and the last verified publication visible together. An explicit no-change check can confirm that the existing published data remains current. Show its check time separately and retain the original publication timestamp. Never advance freshness on an unverified data change.

## M4. Overall health

**Reader question.** Can I rely on the displayed data now?

Evaluate the following rules in order. Display every applicable reason below the primary state. Recompute time limits on refresh and at least once per minute while the page is open.

| Priority | State | Condition |
| --- | --- | --- |
| 1 | Unknown | Snapshot missing, invalid or expired, or the latest snapshot request failed. Label previous results with their observation time. |
| 2 | Failed | Current evidence confirms an unresolved required-stage failure, paused scheduler or failed invocation. |
| 3 | Stale | A run is missed, a refresh exceeds its deadline, or verified data exceeds its age limit. |
| 4 | Unknown | Required evidence is unavailable, ambiguous or out of date for the current attempt. |
| 5 | Running | A refresh is active or a required downstream action is pending within its deadline. |
| 6 | Degraded | A schedule mismatch, late start or warning remains after required stages pass. Informational alerts alone do not count. |
| 7 | Operational | All due stages passed or have verified skip reasons, monitoring evidence is current and data is fresh. |

During the startup grace period, show “Awaiting scheduled start” under Running when a due invocation has yet to appear. If there is no verified baseline, show Unknown unless a first run is active or a failure is confirmed. A successful recovery clears a failed refresh only after verification. A scheduler fault stays open until the scheduler itself recovers. Historical failures remain visible.

## M5. Independent observation and public data

The observer checks every 15 minutes from 18:15 through 20:00 New York time and hourly outside that window. Expire each observation after twice its check interval. The 20:00 check starts the hourly interval and expires at 22:00. For an observation taken before the scheduled start, cap expiry at the startup deadline. For example, an 18:00 check expires at 18:45 even if the observer stops. At the deadline, a fresh check can confirm a miss. An expired observation alone yields Unknown.

Preserve each source's last successful observation. A failed read cannot renew that source's timestamp. Reconcile late results by execution key. Reject older writes that would overwrite newer observations. Persist failures outside the collector's temporary checkout. Historical gaps stay visible when the provider no longer retains evidence.

### Public snapshot v1

| Field | Contract |
| --- | --- |
| `schema_version`, `observed_at`, `expires_at` | Integer 1 and UTC timestamps. Reject unknown versions, invalid ordering or missing timestamps. |
| `health`, `reasons`, `next_due_at` | M4 state, approved reason codes and next expected UTC time. Map codes to human-readable text in the UI. |
| `last_verified` | Nullable collection time, verified publication time, latest unchanged check time and archive count, each labeled independently. |
| `latest_attempt`, `stages` | Public sequence number, trigger, timestamps, M3 states, durations in seconds and approved aggregate counts |
| `daily`, `ranges`, `history` | Dated aggregates, M6 results by window and sanitized slot and attempt summaries. Include coverage dates and unknown counts. |
| `model`, `incidents`, `resources` | Optional phase 4 aggregates. Omit unavailable sections. |

Use null for unavailable values and zero for measured zeros. Reject negative counts, impossible ratios, unexpected fields and arbitrary log text. Exclude cloud identifiers, account names, credentials, raw logs, prompts, internal links, provider errors and unpublished research. Validate before replacing the public snapshot. A rejected export leaves the previous expiry intact.

## M6. Historical metrics

Use the last 7, 30 or 90 New York calendar dates including today. Default to 30. Include only due slots in reliability measures. Show the observed date range, sample size, unknowns and pending count. Never treat dates before monitoring coverage as successes.

| Metric | Calculation |
| --- | --- |
| Scheduled success | Count expected slots with a successful scheduled collector execution. Divide by elapsed slots with a known outcome, including confirmed misses. Exclude manual recoveries. Show known outcomes over all elapsed slots beside the rate. |
| Publication success | Verified required publications divided by required publications with a terminal outcome. Count each revision once. Track pending, unknown and explicitly skipped revisions separately. |
| End-to-end latency | Production verification time minus invocation time for the same published attempt. Show median and nearest-rank p95 in seconds with sample count. Omit skipped and incomplete pairs. |
| Stage duration | Finish minus start for the same stage. Keep collection, inference, research, complete execution and end-to-end times separate. |
| Classification coverage | Distinct newly added IDs with valid predictions divided by distinct new IDs. Exclude reclassified edits. With no new IDs show “No new articles”. |
| Daily volume | Unique first additions to the archive by collection date. Show linked articles and edited records separately. Do not sum per-ticker counts across companies. |
| Ticker coverage | Queried symbols over configured symbols, with separate counts for zero fetched, zero new, capped and recovered articles. A successful empty response counts as queried. |
| Freshness | Time since the latest verified collection or verified unchanged check. Display the latest article publication time separately. |

Mark a still-active slot pending until its deadline. After the deadline, count it as overdue and unsuccessful when evidence confirms it is unfinished. Reconcile late success while preserving the missed deadline. A zero denominator produces “No eligible observations”. Show incomplete coverage beside any partial rate. Proposed 99% success goals apply only to fully observed windows.

## M7. Public System Status page

- Provide a shareable URL and a return link to company research. No login, run buttons, private logs or privileged browser requests.
- Lead with overall state, plain-language reason, last check, last verified publication and next scheduled run in Vietnam time. Then show archive size, latest additions, ticker coverage and classification coverage. Label the attempt behind each count.
- Show ordered stages and their durations. Place daily volume and latency charts below them. The range selector updates charts, rates and history together. Keep current status independent of the range.
- Show recent attempts newest first. Expand a row for stage reasons, ticker counts, retries and anomaly details. Distinguish manual recovery, late runs and missed slots. Keep unknown chart points as gaps.
- Support keyboard operation, visible focus, text equivalents for charts and statuses readable without color. At 360 pixels wide, stack cards and confine table scrolling to the table.
- Show loading until the first response. Explain empty history. Refresh every five minutes while visible, when the page regains focus and on manual retry. On fetch failure, label retained data as cached and show its timestamp. Never keep a green live indicator after a failed refresh. Retry without reloading the company dashboard.

## M8. Model output monitoring

Group new predictions by exact checkpoint revision. Report class shares, mean prediction score, score distribution in ten equal-width buckets and share below 0.60. Include a score of 1.0 in the final bucket. Show missing scores separately.

Compare each class share with the pooled share from the preceding 28 days for the same revision. Require at least 100 new scored articles today and 1,000 baseline predictions across 14 observed days. Otherwise display “Building baseline”. Flag a change of at least 15 percentage points for review. A checkpoint change starts a separate baseline. A distribution shift alone cannot establish an accuracy change.

The [model panel](../frontend/src/lib/StatusModel.svelte) labels the latest New York scoring date with evidence. A baseline day must have at least one accepted score. Edited articles, missing scores and older reports without a checkpoint stay out of both denominators. For rejected inference batches, the missing count represents pending new predictions without accepted scores. A single story can contribute to several ticker counts. Check the ticker mix and sample size before investigating a shift.

## M9. Incidents and notifications

Open an incident at the first confirmed failure or overdue deadline. Track lost monitoring separately. Group repeated observations by affected stage and unresolved cause. Record first detection, last observation, affected slot, recovery time and approved reason. Resolve on verified recovery of that condition. Show open duration separately from mean recovery time across resolved incidents.

The [incident panel](../frontend/src/lib/StatusIncidents.svelte) measures open duration through the observation timestamp, so a cached response never implies ongoing verification. It averages detection-to-recovery times across resolved incidents retained for 91 days. Open incidents persist until resolved. A monitoring gap starts at expiry and ends when observations resume.

Honor the existing desktop notification preference. Notify once per transition, including downstream failure and recovery. Persist delivery keys across restarts. Label collection completion as awaiting publication when applicable. Never announce publication before verification. The public history shows timestamps and sanitized reasons only.

## M10. Resources and estimates

Show requests, retries, cache hits, scored articles per inference second and available compute usage per attempt. Calculate estimated cost per 1,000 new articles as total estimated cost for covered attempts divided by their total new articles, multiplied by 1,000. Include failed-attempt costs in the same window. Show currency, included services, rate date, observation period and exclusions. Suppress the total when required inputs are missing or the denominator is zero. Keep estimates distinct from invoices.

The [resource panel](../frontend/src/lib/StatusResources.svelte) covers completed attempts that started in the last 30 New York dates. HTTP requests include retries. Empty probe rounds and response reuse from memory or disk are counted separately. Throughput divides accepted scores, including edited articles, by measured inference wall time. Process CPU time can exceed wall time. See the [rate inputs and exclusions](MONITORING_OBSERVER.md#resource-estimates).

## Acceptance matrix

Use fixed clocks and sanitized fixtures. These are proposed checks, not test results.

| Case | Input | Expected result |
| --- | --- | --- |
| A | Winter and summer daily schedules | Next run shows 06:30 and 05:30 Vietnam time respectively, on the next date. |
| B | Scheduler paused after yesterday's success | Failed immediately. Yesterday's publication remains visible. |
| C | Two overlapping executions contain one legacy record | Neither receives its counts. The unmatched record remains available privately. |
| D | Three new articles and two edited articles all scored | Coverage reads 3/3. The inference workload reads five. |
| E | Collection succeeds, then CI queues, then verification fails | Running becomes Failed. No publication success notification. |
| F | Weekend with no research due and no new articles | Verified skips are allowed. No division by zero or fabricated prediction count. |
| G | Successful workflow for an unrelated revision | Publication remains unverified. |
| H | Missing research coverage or failed push before Git history updates | The failed stage appears even without a new collection record. |
| I | Five elapsed slots with three successes, one confirmed miss and one unknown | Show 3/4 successful and 4/5 observed. Manual recovery preserves the miss. |
| J | Observer stops, or a cached success outlives expiry | Unknown with last check time, even in an already open page. |
| K | Duplicate observation followed by an older update | One attempt remains. Latest verified evidence survives. |
| L | Unexpected private field or secret in the export fixture | Reject publication. Previous snapshot retains its original expiry. |
| M | Empty range, unavailable status feed and mobile keyboard navigation | Explain missing data, expose retry and keep company research usable. |
| N | Positive share rises from 30% to 46% with adequate samples | Review flag. A new checkpoint instead shows “Building baseline”. |
| O | Same failure appears on three checks, then recovery verifies | One incident, one failure notification and one recovery notification. |
| P | Missing resource price or zero articles | No total estimate per 1,000. Available usage remains visible. |
