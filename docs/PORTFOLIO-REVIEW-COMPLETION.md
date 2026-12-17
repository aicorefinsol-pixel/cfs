# Quarterly Portfolio Review Completion (Package 4, Nov 2026)

REPORT ONLY. It is not a KRA metric: it is not registered in `apps.performance.metrics.REGISTRY` (no `RM_`
code), no KRA plan line references it, it never writes a performance table, and it changes no R01-R16
figure, ACTIVE plan, target, weight, deduction or finalized month. Scoring it needs a separate approval and
a new KRA plan version.

Gate: `PORTFOLIO_REVIEW_TRACKER_ENABLED` (default OFF; only the value `true` switches it on). While off, every
endpoint answers 404, the screens draw nothing and the scheduled job does nothing.

## Rules (owner-approved)

- Calendar quarters in Asia/Kolkata, half-open: `[quarter start 00:00 IST, next quarter start 00:00 IST)`.
- Q4 2026 is informational and reconstructed; Q1 2027 is the first official quarter. Nothing before Q4 2026
  is ever built.
- Completion % = distinct clients of the RM's frozen quarter-start snapshot with at least one Admin-approved
  review decided in the quarter / clients in that snapshot x 100. Exact fraction; rounded to 4 decimals only for
  display. No client in the snapshot: N/A `NO_ELIGIBLE_CLIENTS`, never 0% or 100%.
- Counted: `PortfolioReview.status = APPROVED`, an ADMIN-stage APPROVE decision, and `decided_at` (server time) in
  the quarter. A client counts once however many reviews it has. A review approved by anyone counts for the RM
  whose snapshot holds the client.

## The snapshot

For quarter start `S`, a client is in RM `r`'s snapshot when it was onboarded before `S`, `r` held it
(`assigned_at <= S AND (ended_at IS NULL OR ended_at > S)`) and it was active (latest (de)activation event before
`S`; else the first event at or after `S`; else active today and never deactivated). It is rebuilt from history,
never from current ownership, so a late or repeated run gives the same content. Evidence that cannot prove this
(no assignment history, a gap at `S`, overlapping assignments, an inactive client with no event) is listed in
`unresolved`, left out of every denominator and marks the snapshot UNRESOLVED (never an official figure).

Tables (`prkra_snapshot`, `prkra_snapshot_client`, `prkra_result`) are append-only by database triggers; the
snapshot's clients must match its count and sha256 digest at commit. A result is stored once, when the quarter
closes; a correction is a new superseding row with a reason (`completion.supersede_result`; no API).

## Job

`portfolio_review_kra.quarter_job`, daily 00:30 IST, registered with the command-center heartbeat: builds every
missing snapshot of each started quarter from Q4 2026 and stores the result of each closed quarter once.

## API (read only, no new permission)

`GET /portfolio-review-completion/me/` (RM), `/rms/` (per-RM summaries), `/rms/<employee_id>/` (client-level, never
a Boss), `/quarters/`. `?quarter=2027Q1`.

## Hardening (Nov 2026, migration 0002)

- **Unresolved clients belong to no RM.** A client whose quarter-start assignment cannot be proven (no history, a
  gap, overlapping assignments, unproven active state) is never attributed by a hint, a later assignment or the
  current owner. It is listed as `{client_id, reason}` in the quarter-wide `unresolved` that every snapshot of the
  quarter repeats, and every snapshot of that quarter is UNRESOLVED (not official) until an Admin resolves it. An RM
  sees only the count and the reasons; the identities (`warnings[].clients`, `rms/` -> `unresolved_clients`) go only to
  an Admin (`clients.manage_all_clients`, never a Boss). Such a client is also hidden from an RM's "added after start".
- **Per-RM endpoint.** `rms/<id>/` answers 404 (no name) for an unknown employee and for any employee who is not an
  RM (RM department, or holds/held an assignment or snapshot). `rms/` and every summary carry no client id.
- **Result integrity.** `prkra_result_percentage_chk`: zero denominator -> numerator 0, percentage NULL and
  `NO_ELIGIBLE_CLIENTS`; positive denominator -> 0 <= numerator <= denominator, empty `na_reason`, percentage =
  `round(numerator*100/denominator, 4)` exactly. A finalized quarter reports its stored result.
- **Quarter status** (`summary.quarter_status`): `RECONSTRUCTED_INFORMATIONAL` (Q4 2026), `OFFICIAL_IN_PROGRESS` (an
  official quarter before its close), `OFFICIAL_FINALIZED` (closed with its stored result) and
  `OFFICIAL_PENDING_FINALIZATION` (closed, the close job has not stored the result yet).
- **Discoverability.** The dashboard card's "Open quarter tracker" link goes straight to the tracker; no navigation item
  is added because the feature is flag-gated server-side (an always-visible menu entry would lead nowhere while off).
- Migration 0001 and 0002 both refuse to reverse while any snapshot, client or result exists.
- An official quarter whose assignment evidence is UNRESOLVED is labelled `OFFICIAL_EVIDENCE_INCOMPLETE` (never in progress-and-sound or finalized; `is_final` false) until an Admin resolves the clients.

## Final hardening (Nov 2026, migration 0003)

### Unresolved evidence: an intentional QUARTER-WIDE policy

- A client whose quarter-start assignment cannot be proven belongs to no RM (never attributed by a hint, a later
  assignment or the current owner). Because nobody can be blamed, the evidence gap is a property of the QUARTER:
  **one unresolved client keeps every RM snapshot of that quarter unofficial** (`OFFICIAL_EVIDENCE_INCOMPLETE`,
  `is_official` false, `is_final` false), in every state (open, closed, with stored results). This is deliberate:
  an official figure is never issued while the denominator evidence of the quarter is in doubt.
- **Resolution.** The frozen snapshots never change. An Admin (`clients.manage_all_clients`, never a Boss) records an
  append-only finding per client with `completion.resolve_unresolved(quarter, client_id, actor=..., reason=..., now=...)`
  (table `prkra_resolution`, no API): after checking the records outside this system the client was NOT eligible at
  the quarter start, so it is rightly in nobody's denominator. When every unresolved client of the quarter has a
  finding the evidence is complete. Results stored earlier stay as history (they say `is_official` false); the
  official figure is stored with `completion.supersede_result(snapshot, now, reason=..., actor=...)` per RM, and the
  database accepts `is_official` true only then. A client that WAS eligible cannot be added to a frozen denominator:
  that quarter then stays unofficial (restating a denominator is a separate decision).
- Only an Admin ever sees the identities of the clients still unresolved (`rms/` -> `unresolved_clients`,
  `rms/<id>/` -> `warnings[].clients`); resolved clients drop off that list.

### Who `rms/<id>/` may name
An employee is reachable only when the organisation proves an RM (the RM department, current or former) or the
frozen snapshot of the REQUESTED quarter names them as holding clients at its start. A historical
`ClientAssignment` alone proves nothing (an Admin who once held a client is a 404). Callers: Admin and client-level
readers (`manage_all_clients` / `view_all_clients`) get the client-level tracker; `crm.view_rm_dashboards` holders
(Admin, Boss) get the summaries (names, figures, no client data); a Boss never gets `me/` or `rms/<id>/`.

### Quarter status (list and `rms/` aggregate; each RM row keeps its own)
`RECONSTRUCTED_INFORMATIONAL` (Q4 2026) / `OFFICIAL_EVIDENCE_INCOMPLETE` (any unresolved client unconfirmed) /
`OFFICIAL_IN_PROGRESS` (not closed) / `OFFICIAL_PENDING_FINALIZATION` (closed, no RM has a final result) /
`OFFICIAL_PARTIALLY_FINALIZED` (closed, some RMs do) / `OFFICIAL_FINALIZED` (closed and EVERY RM snapshot has its
final stored result with complete evidence). An RM row is final only when its latest stored result carries complete
evidence.
