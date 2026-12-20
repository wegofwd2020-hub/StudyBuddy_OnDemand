# StudyBuddy OnDemand — Metrics collection plan and runbook

**Status:** plan, not yet built. Phase 0 can start now with no new infrastructure.
**Measured against:** `origin/main` @ `e8cfd5b5` (2026-12-19).
**Owner:** maintainer (set per phase in §8).
**Reference:** the metric definitions come from the portfolio reference
`project-critique/QUALITY_METRICS.md`. This document says how StudyBuddy collects them.

---

## 1. Goal

Turn the quality metrics in `QUALITY_METRICS.md` into numbers StudyBuddy can produce on a
schedule, cite by commit and date, and gate on. The plan covers what exists, what must be
built, and how and when to run collection.

Out of scope: product analytics for school or student behaviour beyond the operational
metrics below, and any personal data (see §7).

## 2. Decisions this plan assumes

These are defaults chosen so the plan is complete. Change any of them before Phase 1.

| # | Decision | Default in this plan | Why |
|---|---|---|---|
| D1 | Metrics backend | **Grafana Cloud** (Prometheus remote-write + Loki) | The demo compose already references it (`docker-compose.demo.yml` comments). Avoids running a Prometheus server on the demo VPS. |
| D2 | North Star metrics | **p99 request latency**, **5xx error rate**, **change-failure rate**, **open critical/high CVEs** | Covers the demo now and needs no new user-facing instrumentation. Matches the "one or two per category" rule in the reference. |
| D3 | Environment in scope | **Demo** (`https://demo.usestudybuddy.com`) | It is the only live deployment (`deploy-demo.yml`, last success 2026-12-17). Production hosting (Epic 2) is not built. |
| D4 | Thresholds | **None enforced until a 14-day baseline exists** | Thresholds set before a baseline are guesses. §6 gives proposed starting values only. |
| D5 | Collection schedule | **Weekly** scheduled run, plus post-deploy and on-demand | Matches the reference's cadence. Daily is noise for a single-environment demo. See §5. |

## 3. What already exists

Verified at `e8cfd5b5`:

| Capability | Where | Notes |
|---|---|---|
| HTTP request metrics | `backend/src/core/observability.py` | `sb_requests_total`, `sb_request_duration_seconds` (histogram, labels `method`, `path`). Excludes `/healthz`, `/health`, `/health/deep`, `/metrics`. |
| Domain counters | same file | `sb_auth_exchanges_total`, `sb_auth_failures_total`, `sb_events_total`. |
| Metrics endpoint | `GET /metrics` | Requires `METRICS_TOKEN`. The auth header scheme must be confirmed in code before scraping (see §4, step P1-b). |
| Health | `/healthz`, `/health`, `/health/deep` | `/health/deep` checks six services. |
| Error tracking | `sentry-sdk[fastapi]` (pinned 2.56.0) | `SENTRY_ENVIRONMENT: demo` set in demo compose. DSN presence unverified. |
| Coverage | `test.yml` backend job | Per-module threshold script `scripts/check_coverage_thresholds.py`. Uploaded as artifact `backend-coverage`. |
| Security scans | `nightly-vuln-scan.yml` (pip-audit), `nightly-secrets-scan.yml` (gitleaks, full history) | Vuln scan upserts a single open issue on findings. |
| Deploy history | `deploy-demo.yml` | Runs on every push to `main`. Its run history is the deploy log. |
| Progress chart | `scripts/generate_progress.py`, `progress.yml` | Nightly. An existing pattern for generated reports committed back to the repo. |

## 4. Gap list

| Metric (reference §) | Status | Gap to close | Phase |
|---|---|---|---|
| Availability (1) | Not collected | External uptime probe on `/healthz`. | P1 |
| 5xx error rate (1) | **North Star.** Data exists, not scraped | Scrape `/metrics` from Grafana Agent; build the ratio panel. | P1 |
| p99 latency (2) | **North Star.** Data exists, not scraped | Histogram present. Build the p99 query from `sb_request_duration_seconds`. | P1 |
| Apdex (2) | Not collected | Needs a threshold T, chosen by the maintainer. Query is derivable from the histogram. | P3 |
| Resource use / unit cost (2) | Not collected | Host CPU and memory from the node exporter. Unit cost stays in the private cost doc. | P2 |
| MTTR, MTBF (1) | Not collected | Needs an incident log (§5.3). | P2 |
| Defect escape rate, density (3) | Not collected | Needs production-bug labels in the issue tracker. | P2 |
| Test coverage (3) | Partly | Coverage exists. Record the number per run. | P0 |
| Flakiness (3) | Not collected | CI keeps no rerun history. Collect from GitHub run attempts. | P2 |
| Churn, complexity (3) | Easy | Git history plus complexity tool. | P0 |
| DORA: deploy frequency, lead time (3) | Easy | From `deploy-demo.yml` runs. | P0 |
| DORA: change-failure rate (3) | **North Star.** Partly | Needs failed-deploy and rollback labelling. Failed runs are already visible. | P0 |
| Open critical/high CVEs (4) | **North Star.** Partly | Vuln-scan issue holds findings. Count from its body. | P0 |
| Security MTTR (4) | Not collected | Needs finding and fix timestamps. | P2 |
| Gate pass rate (4) | Partly | Run history exists. Compute the pass rate. | P0 |
| Core Web Vitals (5) | Not collected | Lighthouse in CI, or real-user monitoring. | P3 |
| Task completion, time-on-task (5) | Not collected | Product analytics funnels. | P3 |
| Support tickets per user (5) | Not collected | No support channel tied to a count. | P3 |
| CSAT / NPS / retention (5) | Not collected | Survey tool plus returning-login counts. | P3 |

## 5. How and when collection runs

### 5.1 Schedule

| Trigger | When | What runs | Output |
|---|---|---|---|
| **Scheduled** | Weekly, Monday 06:00 UTC | Full collection (§5.2) against the demo | Report committed to `docs/metrics/`, plus a summary in the run log |
| **Post-deploy** | After each successful `deploy-demo.yml` run | Probe and DORA counters only | Appended to `docs/metrics/deploys.csv` |
| **On demand** | Maintainer runs `workflow_dispatch` | Full collection, any environment | Same as scheduled |
| **Before a pilot or milestone** | Manually, before the event | Full collection plus a 14-day window review | Dated report for the milestone |
| **Quarterly** | Each quarter | Review North Stars and thresholds (D2, D4) | Decision recorded in this file |

Why weekly and not nightly: the demo has one environment and changes land several times a
week. A nightly run adds noise and no new signal. The scheduled run is the baseline; the
post-deploy probe catches regressions in between.

### 5.2 What a full collection does

1. **Probe availability and latency.** Request `/healthz` ten times and record status and
   response time. Read `/metrics` with the token, and compute p99 and 5xx ratio over the
   last 7 days from Grafana Cloud.
2. **DORA from CI.** Pull `deploy-demo.yml` runs for the window with `gh run list`. Compute
   deploy frequency, lead time (commit timestamp to successful deploy), and change-failure
   rate (failed runs and rollbacks ÷ total deploys).
3. **Security.** Read the open vuln-scan issue and count critical and high findings. Read
   the latest gitleaks report artifact and record the pass or fail state.
4. **Quality.** Read the latest `backend-coverage` artifact for the total line and branch
   coverage. Compute churn from git: the top 10 files by change count in the last 90 days.
   Count `fix` commits against all commits in the window.
5. **Write the report.** Create `docs/metrics/YYYY-MM-DD.md`. Each number carries the
   commit SHA, the time window, and the command or query that produced it. Never write a
   number without its source.

### 5.3 Incident and defect logs

MTTR, MTBF, defect escape rate and security MTTR need a record that does not exist yet:
a small `docs/metrics/incidents.csv` with columns `opened_at, resolved_at, severity, source,
caused_by_change_sha`. Add a row for each production incident, rollback, or critical finding.
Without this file those four metrics stay blank, and the report says so.

## 6. Proposed thresholds (not enforced until the baseline)

These are starting points for the 14-day baseline in Phase 1. Replace them with measured
values before any gate is enforced.

| Metric | Proposed starting value | Gate type after baseline |
|---|---|---|
| 5xx error rate (7-day) | < 1% | Warn in the report; block deploy only after two baseline weeks |
| p99 latency (`sb_request_duration_seconds`) | < 2 s | Warn only |
| Change-failure rate (quarter) | < 15% | Review item, not a gate |
| Open critical CVEs | 0 | Gate: fail the report when > 0 |
| Open high CVEs | ≤ 3, each with a tracked ticket | Review item |

## 7. Data handling rules

- Metrics carry **no personal data**: no email, name, or student identifiers in labels.
  Check the `path` label for embedded IDs before dashboarding. The path label should use
  route templates, not raw URLs.
- `METRICS_TOKEN` lives in the deploy environment only. The collection job reads it from a
  repository secret. Never print it, log it, or commit it.
- Reports in `docs/metrics/` are generated from the demo environment. Keep any report that
  includes production or customer data out of this repository.
- The repository is private. Reports still belong in the private repo, not in
  `project-critique`, because they cite internal deploy and incident data. Only the
  portfolio-level summary goes to `project-critique`.

## 8. Phased build

| Phase | Scope | Done when | Owner |
|---|---|---|---|
| **P0** — no new infra | Write `scripts/metrics/collect.py` that produces the DORA, CVE, coverage and churn numbers (§5.2 steps 2–4). Add `metrics-collect.yml` (`schedule` + `workflow_dispatch`). | A full report is generated from CI data alone and committed under `docs/metrics/`. | TBD |
| **P1** — live metrics | Confirm the `/metrics` auth header scheme in code. Set up Grafana Agent scrape of the demo `/metrics`. Add uptime probe on `/healthz`. Build p99 and 5xx panels. | Two weeks of data in Grafana Cloud. Baseline written up. Thresholds (§6) revised from measured values. | TBD |
| **P2** — incident and quality history | Create `docs/metrics/incidents.csv`. Add a template to the PR process to label production-bug issues. Start flakiness collection from CI run attempts. | MTTR and change-failure rate are computed from real rows, not estimates. | TBD |
| **P3** — user metrics | Only after pilot users exist: Lighthouse CI for Core Web Vitals, product analytics funnel for task completion, support-ticket counting, a survey for CSAT/NPS. | Each metric has a named source and an owner. | TBD |

**P0 can run immediately.** It needs no new infrastructure and no access beyond the repo's
own CI data.

## 9. How to run collection today (before P0 is built)

These are the manual equivalents of the scheduled job. Run them from a clean checkout of
`origin/main`, and record the commit you used.

```bash
# Pin the commit
git fetch origin && git rev-parse origin/main

# Deploy frequency and lead time (last 90 days of demo deploys)
gh run list --workflow deploy-demo.yml --branch main --status success \
  --created ">=$(date -d '-90 days' +%F)" --json createdAt,headSha,conclusion --limit 200

# Change-failure rate: failed vs total runs in the same window
gh run list --workflow deploy-demo.yml --branch main --limit 200 \
  --json conclusion --jq 'group_by(.conclusion) | map({(.[0].conclusion): length}) | add'

# Open vulnerability findings (the scan upserts one issue)
gh issue list --search "vulnerab in:title" --state open --json number,title,body

# Churn: top 10 changed files in the backend, last 90 days
git log --since='90 days ago' --name-only --pretty=format: -- backend \
  | sort | uniq -c | sort -rn | head -10

# Coverage: download the latest backend-coverage artifact from the CI run
gh run list --workflow test.yml --branch main --limit 1 --json databaseId --jq '.[0].databaseId' \
  | xargs -I{} gh run download {} --name backend-coverage

# Availability and latency, ten probes of the demo health endpoint
for i in $(seq 10); do
  curl -sS -o /dev/null -w '%{http_code} %{time_total}s\n' https://demo.usestudybuddy.com/healthz
done
```

Notes:

- The `gh issue list` search string is a placeholder. Confirm the title that
  `nightly-vuln-scan.yml` uses before relying on it.
- The `/metrics` read and the p99 query are not included in the manual steps: they need
  the auth scheme (P1-b) and Grafana Cloud access.
- Record the commit SHA, the date, and the window next to every number.

## 10. Verification checklist

- [ ] Every number in a report names its source and window.
- [ ] No metric is reported as zero when the source is missing. Missing means "not
      collected", and the report says so.
- [ ] No personal data in any label, report or log line.
- [ ] `METRICS_TOKEN` is read from the secret store and never printed.
- [ ] The report commit is pinned to a commit on `origin/main`.
- [ ] Thresholds are marked as proposed until the 14-day baseline is recorded.

## 11. Open questions for the maintainer

1. Confirm D1 (Grafana Cloud), D2 (North Stars) and D3 (demo as the only environment).
2. Who owns each phase? The table in §8 has placeholders.
3. Confirm whether `SENTRY_DSN` and `METRICS_TOKEN` are set in the demo environment.
4. Confirm the header scheme `/metrics` expects, so P1 can scrape it.
5. Should the weekly report live in this repo (as planned) or in `studybuddy-docs`, which
   is private and already holds deploy runbooks?
