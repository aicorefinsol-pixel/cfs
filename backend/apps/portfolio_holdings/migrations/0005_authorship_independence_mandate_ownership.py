"""Portfolio Phase 2A (Nov 2026): immutable authorship, a strict independence set, permanent
mandate-reference ownership at first submission, a historical backfill, and verify-then-supersede.

New tables (all append-only, written only by the database from inside another trigger, or by the
backfill below before those triggers exist):
  portfolio_holdings_content_event      who added / changed / removed a line, lot, mandate line or
                                        evidence row of a snapshot. snapshot_id is a plain number, not
                                        a foreign key to the content, so deleting a line keeps its author.
  portfolio_holdings_mandate_owner      the client that FIRST submitted a (provider key, reference key).
  portfolio_holdings_legacy_provenance  snapshots whose content authorship could NOT be reconstructed.

Authorship. The line, lot, mandate and evidence guards now require a transaction-local
'portfolio_holdings.content_actor' (set by the service, see context.set_content_actor). Absent or
malformed it is REFUSED (fail closed). The actor must pass the same eligibility check as a maker
(active user, not Admin/Boss, linked active employee) and is recorded with the operation. The
setting is not cleared per statement (one transaction writes many content rows); the service clears
it when it is done. Evidence additionally requires the actor to be the row's created_by.

Independence. portfolio_holdings_in_independence_set(snapshot, actor) is true for the snapshot's
creator, its current and every PAST submitter, every recorded content author or editor, and the
authenticated initiator of its import batch. VERIFY, REJECT and SUPERSEDE are refused for anyone in
the set. RETURN is NOT: it keeps exactly the 0002 rule (the creator and the submitter cannot return
their own snapshot); no other member of the set is refused a return. A person who only RETURNED the
snapshot is not in the set and may verify after resubmission if otherwise eligible. Submission is
refused for anyone but the creator.

Rebaseline order. The NEW snapshot is verified first (its predecessor is still the verified
baseline), then the predecessor is superseded, in one transaction. The old partial unique index
pholdings_snapshot_one_verified cannot be deferred, so it is removed and replaced by a DEFERRED
constraint trigger (portfolio_holdings_one_verified) that enforces "at most one VERIFIED baseline per
client" at COMMIT, under the client's advisory lock. The existing deferred completeness check still
requires, at COMMIT, that a verified rebaseline's predecessor is SUPERSEDED and that a superseded
baseline has a verified successor.

Mandate ownership. At the DRAFT -> PENDING submission, every mandate line of the snapshot is claimed
in a deterministic order (provider key, then reference key; advisory lock per reference). If another
client already owns the reference the submission is refused with a message that does not name that
client. Ownership is permanent: it survives return, rejection and withdrawal. The old draft-time
cross-client conflict check in the mandate guard is removed. Correction and reassignment of
ownership are NOT built.

HISTORICAL BACKFILL (RunPython, BEFORE the new triggers are installed; reads only this database's own
tables; the migration never decides an owner silently):
  - Ownership follows the approved FIRST-SUBMISSION rule. EVERY snapshot with a SUBMITTED event is
    considered, whatever its current status (VERIFIED, SUPERSEDED, REJECTED, PENDING, and also
    returned-to-DRAFT or WITHDRAWN ones). Its time is its EARLIEST SUBMITTED event, never the last.
    Its content at that moment is PROVEN, not assumed: the digest recorded by the earliest SUBMITTED
    event must equal the digest the snapshot's current content hashes to (the version 1 or version 2
    function). If it does, the mandate lines it holds now are exactly those first submitted. The
    owner of a (provider key, reference key) is the client of the earliest such snapshot.
  - The migration REFUSES, changing nothing, with an actionable report when (a) the same
    provider/reference is held by DIFFERENT clients, or (b) a snapshot's earliest submission cannot be
    proven (no SUBMITTED event for a submitted-state snapshot, no digest, or content that changed
    after its earliest submission, as happens after a return). It never chooses an owner and never
    defers ownership to a future submission; the unresolved records stay untouched for the owner.
  - Authorship: evidence rows carry created_by and created_at, so each becomes an EVIDENCE/ADD
    event. Lines, lots and mandate lines have NO recorded author: nothing is invented. Every snapshot
    that has such rows, VERIFIED ones included, is KEPT unchanged and listed in
    portfolio_holdings_legacy_provenance (visibly incomplete provenance); the database refuses to
    VERIFY one that is still open (fail closed) until the owner decides how to handle it.
    Snapshot-level actors (creator, submitters, source-date editors, the import initiator) are
    already in the independence function.

Concurrency. Every transition to VERIFIED or SUPERSEDED takes the client's advisory lock
('pholdings_client:<id>', the same key the creation guard uses) before it decides, and the deferred
one-verified check takes it again at COMMIT. Two transactions that would verify snapshots of the same
client are therefore serialized, and the second one sees the first one's committed result.

Limits (read as written): the content actor is a transaction-local setting like the snapshot actor;
the database cannot authenticate the human who set it, or stop a SQL-capable session from naming a
real eligible user. The database checks the named user's state and groups, not the OPS department
rule (the service does).

Reverse: restores the previous function texts, re-creates the one-verified unique index, drops the new
triggers and functions, then the three tables - but ONLY when (owner-approved, data-based safeguard)
  - no authorship / content-event record, no mandate-ownership record and no legacy-provenance record
    exists (reversing would destroy that history), and
  - no client has more than one VERIFIED baseline (re-creating the unique index would otherwise fail
    half-way or be forced through; the verify-then-supersede window can never be committed, so this
    is a defence in depth).
Otherwise the reversal refuses BEFORE anything is changed, with a report. It never reads a setting or
a feature flag; recovery is fix-forward or a restore from backup. The forward behaviour is unchanged.
"""

import importlib
import logging

from django.conf import settings
from django.db import migrations, models
from django.utils import timezone

log = logging.getLogger("portfolio_holdings.migration")

_BASE = importlib.import_module("apps.portfolio_holdings.migrations.0002_integrity_triggers")
_DIGEST = importlib.import_module(
    "apps.portfolio_holdings.migrations.0004_snapshot_digest_versioning"
)
RAISE = _BASE.RAISE


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


def _old_function(name):
    """The 0002 text of one trigger function, as CREATE OR REPLACE."""
    header = f"CREATE FUNCTION {name}()"
    start = _BASE.FORWARD.index(header)
    end = _BASE.FORWARD.index("END $$;", start) + len("END $$;")
    return _BASE.FORWARD[start:end].replace(header, f"CREATE OR REPLACE FUNCTION {name}()")


_DRAFT_ONLY = (
    "        RAISE EXCEPTION 'the content of a snapshot changes only while it is a draft' "
    + RAISE
    + ";\n    END IF;\n"
)


def _record(kind):
    return (
        "    PERFORM portfolio_holdings_record_content(v_snapshot, '"
        + kind
        + "', CASE TG_OP WHEN 'INSERT' THEN 'ADD' WHEN 'UPDATE' THEN 'CHANGE' ELSE 'REMOVE' END);\n"
    )


# --- the four content guards: the 0002 text plus the authorship record -----------------------------------

LINE_OLD = _old_function("portfolio_holdings_line_guard")
LINE_NEW = _replace_once(LINE_OLD, _DRAFT_ONLY, _DRAFT_ONLY + _record("LINE"))

LOT_OLD = _old_function("portfolio_holdings_lot_guard")
LOT_NEW = _replace_once(LOT_OLD, _DRAFT_ONLY, _DRAFT_ONLY + _record("LOT"))

MANDATE_OLD = _old_function("portfolio_holdings_mandate_guard")
_CONFLICT_BLOCK = (
    "    PERFORM pg_advisory_xact_lock(\n"
    "        hashtextextended('pholdings_mandate:' || NEW.provider_key || '|' || NEW.reference_key, 0));\n"
    "    IF EXISTS (\n"
    "        SELECT 1 FROM portfolio_holdings_snapshot_mandate o\n"
    "          JOIN portfolio_holdings_snapshot os ON os.id = o.snapshot_id\n"
    "         WHERE o.provider_key = NEW.provider_key AND o.reference_key = NEW.reference_key\n"
    "           AND os.client_id <> v_client\n"
    "           AND os.status IN ('DRAFT', 'PENDING', 'VERIFIED', 'SUPERSEDED')) THEN\n"
    "        RAISE EXCEPTION 'this mandate reference is already claimed by another client for this provider' "
    + RAISE
    + ";\n    END IF;\n"
)
MANDATE_NEW = _replace_once(MANDATE_OLD, _CONFLICT_BLOCK, "")
MANDATE_NEW = _replace_once(MANDATE_NEW, _DRAFT_ONLY, _DRAFT_ONLY + _record("MANDATE"))

EVIDENCE_OLD = _old_function("portfolio_holdings_evidence_guard")
EVIDENCE_NEW = _replace_once(
    EVIDENCE_OLD,
    "    PERFORM portfolio_holdings_check_actor(NEW.created_by_id);\n",
    "    IF portfolio_holdings_content_actor() IS DISTINCT FROM NEW.created_by_id THEN\n"
    "        RAISE EXCEPTION 'the author of an evidence row is the actor of its creation' "
    + RAISE
    + ";\n    END IF;\n"
    + _record("EVIDENCE"),
)

# --- the snapshot guard: the 0004 text plus the independence set, creator-only submit, ownership claim ---

_G = _DIGEST.GUARD_FUNCTION
_G = _replace_once(
    _G,
    "            v_digest := portfolio_holdings_snapshot_digest_v2(OLD.id);\n",
    "            IF v_actor <> OLD.created_by_id THEN\n"
    "                RAISE EXCEPTION 'only the maker submits a draft' " + RAISE + ";\n"
    "            END IF;\n"
    "            PERFORM portfolio_holdings_claim_mandates(OLD.id, OLD.client_id);\n"
    "            v_digest := portfolio_holdings_snapshot_digest_v2(OLD.id);\n",
)
# RETURN is deliberately NOT changed: the approved rule is exactly "the maker (creator) and the
# submitter cannot return their own snapshot" (the 0002 check stays). No other member of the
# independence set is refused a return, and a person who only returned is not in the set.
for verb, message in (
    ("verify", "the maker, a submitter or an author of the content cannot verify it"),
    ("reject", "the maker, a submitter or an author of the content cannot reject it"),
):
    prefix = ""
    if verb == "verify":
        # fail closed on a historical snapshot whose content authorship could not be reconstructed
        prefix = (
            "            IF portfolio_holdings_authorship_unknown(OLD.id) THEN\n"
            "                RAISE EXCEPTION 'the content authorship of this historical snapshot "
            "cannot be reconstructed, so it cannot be verified until the owner decides how to "
            "handle it' " + RAISE + ";\n"
            "            END IF;\n"
        )
    _G = _replace_once(
        _G,
        "            IF v_actor IN (OLD.created_by_id, OLD.submitted_by_id) THEN\n"
        f"                RAISE EXCEPTION 'the maker or submitter cannot {verb} their own snapshot' "
        + RAISE
        + ";\n",
        prefix
        + "            IF portfolio_holdings_in_independence_set(OLD.id, v_actor) THEN\n"
        f"                RAISE EXCEPTION '{message}' " + RAISE + ";\n",
    )
_G = _replace_once(
    _G,
    "            IF v_actor IN (v_succ.created_by_id, v_succ.submitted_by_id) THEN\n"
    "                RAISE EXCEPTION 'the maker or submitter of the rebaseline cannot supersede' "
    + RAISE
    + ";\n",
    "            IF portfolio_holdings_in_independence_set(v_succ.id, v_actor) THEN\n"
    "                RAISE EXCEPTION 'the maker, a submitter or an author of the rebaseline cannot supersede' "
    + RAISE
    + ";\n",
)
# Rebaseline order: the NEW snapshot is verified first (its predecessor is still the verified
# baseline), then the predecessor is superseded in the same transaction. The deferred checks at
# COMMIT (completeness: a verified rebaseline needs its predecessor superseded; a superseded baseline
# needs a verified successor; one_verified below: at most one verified baseline per client) make the
# pair atomic.
_G = _replace_once(
    _G,
    "                    WHERE p.id = OLD.supersedes_id AND p.status = 'SUPERSEDED') THEN\n"
    "                RAISE EXCEPTION 'the superseded baseline must be marked superseded first' "
    + RAISE
    + ";\n",
    "                    WHERE p.id = OLD.supersedes_id AND p.status = 'VERIFIED') THEN\n"
    "                RAISE EXCEPTION 'a rebaseline is verified while its predecessor is still the "
    "verified baseline; the predecessor is superseded next, in the same transaction' "
    + RAISE
    + ";\n",
)
_G = _replace_once(
    _G,
    "             WHERE x.supersedes_id = OLD.id AND x.status = 'PENDING';\n",
    "             WHERE x.supersedes_id = OLD.id AND x.status = 'VERIFIED';\n",
)
_G = _replace_once(
    _G,
    "                RAISE EXCEPTION 'a verified baseline is superseded only by a pending rebaseline' "
    + RAISE
    + ";\n",
    "                RAISE EXCEPTION 'a verified baseline is superseded only by its verified rebaseline' "
    + RAISE
    + ";\n",
)
# Client-level serialization of the two transitions that decide the verified baseline.
_G = _replace_once(
    _G,
    "        ELSIF OLD.status = 'PENDING' AND NEW.status = 'VERIFIED' THEN\n",
    "        ELSIF OLD.status = 'PENDING' AND NEW.status = 'VERIFIED' THEN\n"
    "            PERFORM pg_advisory_xact_lock(\n"
    "                hashtextextended('pholdings_client:' || NEW.client_id::text, 0));\n",
)
_G = _replace_once(
    _G,
    "        ELSIF OLD.status = 'VERIFIED' AND NEW.status = 'SUPERSEDED' THEN\n",
    "        ELSIF OLD.status = 'VERIFIED' AND NEW.status = 'SUPERSEDED' THEN\n"
    "            PERFORM pg_advisory_xact_lock(\n"
    "                hashtextextended('pholdings_client:' || NEW.client_id::text, 0));\n",
)
GUARD_NEW = _G
GUARD_OLD = _DIGEST.GUARD_FUNCTION

NEW_FUNCTIONS = rf"""
CREATE FUNCTION portfolio_holdings_content_actor() RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
    ctx text;
    v_actor bigint;
BEGIN
    ctx := coalesce(current_setting('portfolio_holdings.content_actor', true), '');
    IF ctx !~ '^[0-9]{{1,18}}$' THEN
        RAISE EXCEPTION 'a baseline content change needs its author (portfolio_holdings.content_actor)' {RAISE};
    END IF;
    v_actor := ctx::bigint;
    PERFORM portfolio_holdings_check_actor(v_actor);
    RETURN v_actor;
END $$;

CREATE FUNCTION portfolio_holdings_record_content(p_snapshot bigint, p_kind text, p_operation text)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO portfolio_holdings_content_event
        (snapshot_id, content_kind, operation, actor_id, created_at)
    VALUES (p_snapshot, p_kind, p_operation, portfolio_holdings_content_actor(), now());
END $$;

CREATE FUNCTION portfolio_holdings_in_independence_set(p_snapshot bigint, p_actor bigint)
RETURNS boolean LANGUAGE sql STABLE AS $$
SELECT EXISTS (
    SELECT 1 FROM portfolio_holdings_snapshot s
     WHERE s.id = p_snapshot
       AND (s.created_by_id = p_actor
            OR s.submitted_by_id = p_actor
            OR EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_event e
                        WHERE e.snapshot_id = s.id AND e.actor_id = p_actor
                          AND e.action IN ('CREATED', 'REVISED', 'SUBMITTED'))
            OR EXISTS (SELECT 1 FROM portfolio_holdings_content_event c
                        WHERE c.snapshot_id = s.id AND c.actor_id = p_actor)
            OR EXISTS (SELECT 1 FROM portfolio_holdings_import_batch b
                        WHERE b.id = s.import_batch_id AND b.created_by_id = p_actor)))
$$;

CREATE FUNCTION portfolio_holdings_claim_mandates(p_snapshot bigint, p_client bigint)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    r record;
    v_owner bigint;
BEGIN
    FOR r IN SELECT m.provider_key, m.reference_key
               FROM portfolio_holdings_snapshot_mandate m
              WHERE m.snapshot_id = p_snapshot
              ORDER BY m.provider_key, m.reference_key LOOP
        PERFORM pg_advisory_xact_lock(
            hashtextextended('pholdings_mandate:' || r.provider_key || '|' || r.reference_key, 0));
        SELECT o.client_id INTO v_owner FROM portfolio_holdings_mandate_owner o
         WHERE o.provider_key = r.provider_key AND o.reference_key = r.reference_key;
        IF FOUND THEN
            IF v_owner <> p_client THEN
                RAISE EXCEPTION 'a mandate reference of this baseline conflicts with an existing ownership record' {RAISE};
            END IF;
        ELSE
            INSERT INTO portfolio_holdings_mandate_owner
                (provider_key, reference_key, client_id, first_snapshot_id, created_at)
            VALUES (r.provider_key, r.reference_key, p_client, p_snapshot, now());
        END IF;
    END LOOP;
END $$;

CREATE FUNCTION portfolio_holdings_authorship_unknown(p_snapshot bigint)
RETURNS boolean LANGUAGE sql STABLE AS $$
SELECT EXISTS (SELECT 1 FROM portfolio_holdings_legacy_provenance l WHERE l.snapshot_id = p_snapshot)
$$;

CREATE FUNCTION portfolio_holdings_one_verified() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'VERIFIED' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('pholdings_client:' || NEW.client_id::text, 0));
        IF (SELECT count(*) FROM portfolio_holdings_snapshot x
             WHERE x.client_id = NEW.client_id AND x.status = 'VERIFIED') > 1 THEN
            RAISE EXCEPTION 'a client has at most one verified baseline' {RAISE};
        END IF;
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION portfolio_holdings_append_only_from_trigger() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION '% rows are append-only', TG_TABLE_NAME {RAISE};
    END IF;
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION '% rows are written only by the snapshot guards', TG_TABLE_NAME {RAISE};
    END IF;
    RETURN NEW;
END $$;
"""

NEW_TRIGGERS = """
CREATE TRIGGER portfolio_holdings_content_event_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_content_event FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_append_only_from_trigger();
CREATE TRIGGER portfolio_holdings_mandate_owner_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_mandate_owner FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_append_only_from_trigger();
CREATE TRIGGER portfolio_holdings_legacy_provenance_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_legacy_provenance FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_append_only_from_trigger();
CREATE CONSTRAINT TRIGGER portfolio_holdings_one_verified
    AFTER INSERT OR UPDATE ON portfolio_holdings_snapshot
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_one_verified();
CREATE TRIGGER portfolio_holdings_legacy_provenance_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_legacy_provenance FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();
CREATE TRIGGER portfolio_holdings_content_event_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_content_event FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();
CREATE TRIGGER portfolio_holdings_mandate_owner_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_mandate_owner FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();

ALTER TABLE portfolio_holdings_content_event
    ADD CONSTRAINT pholdings_content_kind_chk
        CHECK (content_kind IN ('LINE', 'LOT', 'MANDATE', 'EVIDENCE')),
    ADD CONSTRAINT pholdings_content_op_chk CHECK (operation IN ('ADD', 'CHANGE', 'REMOVE'));
ALTER TABLE portfolio_holdings_mandate_owner
    ADD CONSTRAINT pholdings_mandate_owner_key_chk
        CHECK (btrim(provider_key) <> '' AND btrim(reference_key) <> '');
"""

FORWARD = (
    NEW_FUNCTIONS
    + NEW_TRIGGERS
    + "\n".join([GUARD_NEW, LINE_NEW, LOT_NEW, MANDATE_NEW, EVIDENCE_NEW])
    + "\n"
)

REVERSE = (
    "\n".join([GUARD_OLD, LINE_OLD, LOT_OLD, MANDATE_OLD, EVIDENCE_OLD])
    + """
ALTER TABLE portfolio_holdings_mandate_owner DROP CONSTRAINT pholdings_mandate_owner_key_chk;
ALTER TABLE portfolio_holdings_content_event
    DROP CONSTRAINT pholdings_content_op_chk, DROP CONSTRAINT pholdings_content_kind_chk;
DROP TRIGGER portfolio_holdings_one_verified ON portfolio_holdings_snapshot;
DROP TRIGGER portfolio_holdings_legacy_provenance_no_truncate ON portfolio_holdings_legacy_provenance;
DROP TRIGGER portfolio_holdings_legacy_provenance_guard ON portfolio_holdings_legacy_provenance;
DROP FUNCTION portfolio_holdings_one_verified();
DROP FUNCTION portfolio_holdings_authorship_unknown(bigint);
DROP TRIGGER portfolio_holdings_mandate_owner_no_truncate ON portfolio_holdings_mandate_owner;
DROP TRIGGER portfolio_holdings_content_event_no_truncate ON portfolio_holdings_content_event;
DROP TRIGGER portfolio_holdings_mandate_owner_guard ON portfolio_holdings_mandate_owner;
DROP TRIGGER portfolio_holdings_content_event_guard ON portfolio_holdings_content_event;
DROP FUNCTION portfolio_holdings_append_only_from_trigger();
DROP FUNCTION portfolio_holdings_claim_mandates(bigint, bigint);
DROP FUNCTION portfolio_holdings_in_independence_set(bigint, bigint);
DROP FUNCTION portfolio_holdings_record_content(bigint, text, text);
DROP FUNCTION portfolio_holdings_content_actor();
"""
)


SUBMITTED_STATES = ("PENDING", "VERIFIED", "REJECTED", "SUPERSEDED")


def classify_snapshot(info):
    """PURE. Decide what the stored history PROVES about one snapshot. `info` is a dict
    {snapshot_id, client_id, status, submissions: [(created_at, event_id, content_digest), ...],
    current_digests: {the digests the CURRENT content hashes to (version 1 and 2)}, keys}.
    Returns (verdict, payload):
      ("never_submitted", None)   no SUBMITTED event and not in a submitted state;
      ("reliable", entry)         the current content hashes to the digest recorded by its EARLIEST
                                  SUBMITTED event, so the mandate lines it holds now are provably the
                                  ones submitted first; the entry's time is that earliest event;
      ("unresolved", reason)      anything else. Never guessed.
    Status is irrelevant on purpose: a snapshot returned to DRAFT or withdrawn is included whenever its
    history proves an earlier submission and the digest proves its content."""
    submissions = sorted(info["submissions"], key=lambda s: (s[0], s[1]))
    if not submissions:
        if info["status"] in SUBMITTED_STATES:
            return "unresolved", (
                f"its status is {info['status']} but it has no SUBMITTED event, so no submission "
                "time can be established"
            )
        return "never_submitted", None
    earliest_at, _event_id, earliest_digest = submissions[0]
    if not earliest_digest:
        return "unresolved", "its earliest SUBMITTED event records no content digest"
    if earliest_digest not in info["current_digests"]:
        return "unresolved", (
            "its current content no longer matches the digest recorded at its EARLIEST submission "
            f"({len(submissions)} submission(s) in all), so the mandate lines first submitted "
            "cannot be reconstructed"
        )
    return "reliable", {
        "snapshot_id": info["snapshot_id"],
        "client_id": info["client_id"],
        "submitted_at": earliest_at,  # the EARLIEST submission, never the last
        "keys": [tuple(key) for key in info["keys"]],
    }


def plan_ownership(entries):
    """PURE. `entries` are the "reliable" entries of classify_snapshot. Returns (owners, conflicts):
      owners    {(provider_key, reference_key): (client_id, snapshot_id, submitted_at)} - the client of
                the EARLIEST submitted snapshot (ties broken by snapshot id) that holds the key;
      conflicts a sorted list of {key, holders: [(client_id, snapshot_id, submitted_at), ...]} for
                every key held by MORE THAN ONE client. A conflict is never resolved here."""
    owners, holders = {}, {}
    for entry in sorted(entries, key=lambda e: (e["submitted_at"], e["snapshot_id"])):
        for key in entry["keys"]:
            key = tuple(key)
            holders.setdefault(key, []).append(
                (entry["client_id"], entry["snapshot_id"], entry["submitted_at"])
            )
            owners.setdefault(key, holders[key][0])
    conflicts = [
        {"key": key, "holders": rows}
        for key, rows in sorted(holders.items())
        if len({client for client, _, _ in rows}) > 1
    ]
    return owners, conflicts


def format_conflict_report(conflicts, unresolved):
    """`unresolved` is a list of dicts {snapshot_id, client_id, status, reason, keys}."""
    lines = ["portfolio_holdings 0005 cannot be applied: the historical data is not reliable."]
    for conflict in conflicts:
        provider, reference = conflict["key"]
        held = "; ".join(
            f"client {client} via snapshot {snapshot} (first submitted {when:%Y-%m-%d %H:%M})"
            for client, snapshot, when in conflict["holders"]
        )
        lines.append(
            f"  CONFLICT mandate provider={provider!r} reference={reference!r} is held by: {held}"
        )
    for item in unresolved:
        keys = ", ".join(f"{p}/{r}" for p, r in item["keys"]) or "none"
        lines.append(
            f"  UNRESOLVED snapshot {item['snapshot_id']} (client {item['client_id']}, "
            f"status {item['status']}): {item['reason']}. Mandate lines held now: {keys}"
        )
    lines.append(
        "Nothing was changed: every record above is untouched. This migration never chooses an owner "
        "and never defers ownership to a future submission. The owner must decide each case "
        "(who owns the reference, and from when), and the decision must be supplied as an approved "
        "data correction before the migration is run again."
    )
    return "\n".join(lines)


def _current_digests(connection, snapshot_id):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT portfolio_holdings_snapshot_digest_v1(%s), "
            "portfolio_holdings_snapshot_digest_v2(%s)",
            [snapshot_id, snapshot_id],
        )
        return {d for d in cursor.fetchone() if d}


def backfill_history(apps, schema_editor):
    """Backfill mandate ownership and the recoverable authorship from the history already stored.
    Runs BEFORE the append-only triggers of the new tables exist. Reads and inserts only; it refuses
    (changing nothing) on a conflict or on any snapshot whose submission history or content cannot be
    reliably reconstructed."""
    Snapshot = apps.get_model("portfolio_holdings", "BaselineSnapshot")
    Event = apps.get_model("portfolio_holdings", "SnapshotEvent")
    Mandate = apps.get_model("portfolio_holdings", "SnapshotMandateLine")
    Line = apps.get_model("portfolio_holdings", "SnapshotLine")
    Lot = apps.get_model("portfolio_holdings", "SnapshotLineLot")
    Evidence = apps.get_model("portfolio_holdings", "SnapshotEvidence")
    Owner = apps.get_model("portfolio_holdings", "MandateReferenceOwner")
    Content = apps.get_model("portfolio_holdings", "SnapshotContentEvent")
    Legacy = apps.get_model("portfolio_holdings", "SnapshotLegacyProvenance")

    submissions = {}
    for snapshot_id, created_at, event_id, digest in Event.objects.filter(
        action="SUBMITTED"
    ).order_by("id").values_list("snapshot_id", "created_at", "id", "content_digest"):
        submissions.setdefault(snapshot_id, []).append((created_at, event_id, digest))

    entries, unresolved = [], []
    for row in Snapshot.objects.order_by("id").values("id", "client_id", "status"):
        history = submissions.get(row["id"], [])
        if not history and row["status"] not in SUBMITTED_STATES:
            continue  # never submitted: nothing to claim
        keys = list(
            Mandate.objects.filter(snapshot_id=row["id"]).order_by("id").values_list(
                "provider_key", "reference_key"
            )
        )
        verdict, payload = classify_snapshot(
            {
                "snapshot_id": row["id"],
                "client_id": row["client_id"],
                "status": row["status"],
                "submissions": history,
                "current_digests": _current_digests(schema_editor.connection, row["id"]),
                "keys": keys,
            }
        )
        if verdict == "reliable":
            entries.append(payload)
        elif verdict == "unresolved":
            unresolved.append(
                {
                    "snapshot_id": row["id"],
                    "client_id": row["client_id"],
                    "status": row["status"],
                    "reason": payload,
                    "keys": sorted(keys),
                }
            )
    owners, conflicts = plan_ownership(entries)
    if conflicts or unresolved:
        raise RuntimeError(format_conflict_report(conflicts, unresolved))

    Owner.objects.bulk_create(
        [
            Owner(
                provider_key=provider,
                reference_key=reference,
                client_id=client,
                first_snapshot_id=snapshot,
                created_at=when,
            )
            for (provider, reference), (client, snapshot, when) in sorted(owners.items())
        ]
    )

    # (every query below clears the models' default ordering: it would JOIN through the clients table)
    # Authorship that WAS recorded: evidence rows (created_by, created_at) and their target snapshot.
    events = []
    for _id, actor, created_at, s1, s2, s3, s4 in Evidence.objects.order_by("id").values_list(
        "id",
        "created_by_id",
        "created_at",
        "snapshot_id",
        "line__snapshot_id",
        "lot__line__snapshot_id",
        "mandate_line__snapshot_id",
    ):
        snapshot_id = s1 or s2 or s3 or s4
        events.append(
            Content(
                snapshot_id=snapshot_id,
                content_kind="EVIDENCE",
                operation="ADD",
                actor_id=actor,
                created_at=created_at,
            )
        )
    Content.objects.bulk_create(events)

    # Authorship that was NOT recorded: lines, lots and mandate lines never stored their author.
    # These snapshots (VERIFIED ones included) are KEPT exactly as they are and marked as having
    # incomplete provenance; the database refuses to VERIFY one that is still open.
    with_content = (
        set(Line.objects.order_by().values_list("snapshot_id", flat=True))
        | set(Mandate.objects.order_by().values_list("snapshot_id", flat=True))
        | set(Lot.objects.order_by().values_list("line__snapshot_id", flat=True))
    )
    now = timezone.now()
    Legacy.objects.bulk_create(
        [
            Legacy(
                snapshot_id=snapshot_id,
                reason="lines, lots and mandate lines of this snapshot have no recorded author",
                recorded_at=now,
            )
            for snapshot_id in sorted(with_content)
        ]
    )

    # The inserted rows carry deferred foreign-key checks; PostgreSQL refuses the ALTER TABLE / CREATE
    # TRIGGER that follows while such events are pending. Run them now (they are NOT skipped).
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    schema_editor.execute("SET CONSTRAINTS ALL DEFERRED")

    log.warning(
        "portfolio_holdings 0005 backfill: %d ownership record(s), %d evidence authorship event(s), "
        "%d snapshot(s) with incomplete historical provenance (kept unchanged; the open ones cannot "
        "be verified until the owner decides how to handle them)",
        len(owners),
        len(events),
        len(with_content),
    )


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while authorship, ownership or legacy-provenance records exist, or while
    any client has more than one VERIFIED baseline (which the restored unique index cannot hold)."""
    found = []
    for model_name, label in (
        ("SnapshotContentEvent", "authorship (content-event)"),
        ("MandateReferenceOwner", "mandate-ownership"),
        ("SnapshotLegacyProvenance", "legacy-provenance"),
    ):
        count = apps.get_model("portfolio_holdings", model_name).objects.order_by().count()
        if count:
            found.append(f"{count} {label} record(s)")
    Snapshot = apps.get_model("portfolio_holdings", "BaselineSnapshot")
    doubled = list(
        Snapshot.objects.order_by()
        .filter(status="VERIFIED")
        .values("client_id")
        .annotate(n=models.Count("id"))
        .filter(n__gt=1)
        .values_list("client_id", flat=True)[:10]
    )
    if doubled:
        found.append(f"more than one VERIFIED baseline for client(s) {doubled}")
    if found:
        raise RuntimeError(
            "portfolio_holdings 0005 cannot be reversed: " + "; ".join(found) + ". Reversing "
            "would destroy that history or restore an index the data violates. Nothing was "
            "changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    # EXPLICITLY ATOMIC (PostgreSQL has transactional DDL). The new tables, the removed index, the
    # historical backfill and every function and trigger are ONE transaction: a conflict or an
    # unprovable history raises inside backfill_history and rolls back everything - no ownership
    # row, no authorship row, no table, no trigger, no function change. Never set this to False.
    atomic = True

    dependencies = [
        ("portfolio_holdings", "0004_snapshot_digest_versioning"),
        ("clients", "0008_one_terminal_decision_per_review"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SnapshotContentEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("snapshot_id", models.BigIntegerField(db_index=True)),
                ("content_kind", models.CharField(choices=[("LINE", "Line"), ("LOT", "Lot"), ("MANDATE", "Mandate line"), ("EVIDENCE", "Evidence")], max_length=10)),
                ("operation", models.CharField(choices=[("ADD", "Added"), ("CHANGE", "Changed"), ("REMOVE", "Removed")], max_length=6)),
                ("created_at", models.DateTimeField()),
                ("actor", models.ForeignKey(on_delete=models.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "portfolio_holdings_content_event", "ordering": ["id"], "default_permissions": ()},
        ),
        migrations.CreateModel(
            name="MandateReferenceOwner",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider_key", models.CharField(max_length=200)),
                ("reference_key", models.CharField(max_length=120)),
                ("first_snapshot_id", models.BigIntegerField()),
                ("created_at", models.DateTimeField()),
                ("client", models.ForeignKey(on_delete=models.PROTECT, related_name="+", to="clients.client")),
            ],
            options={"db_table": "portfolio_holdings_mandate_owner", "ordering": ["id"], "default_permissions": ()},
        ),
        migrations.AddConstraint(
            model_name="mandatereferenceowner",
            constraint=models.UniqueConstraint(fields=("provider_key", "reference_key"), name="pholdings_mandate_owner_uniq"),
        ),
        migrations.CreateModel(
            name="SnapshotLegacyProvenance",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("snapshot_id", models.BigIntegerField(unique=True)),
                ("reason", models.CharField(max_length=300)),
                ("recorded_at", models.DateTimeField()),
            ],
            options={"db_table": "portfolio_holdings_legacy_provenance", "ordering": ["id"], "default_permissions": ()},
        ),
        # the partial unique index cannot be deferred: replaced by the deferred trigger in FORWARD
        migrations.RemoveConstraint(
            model_name="baselinesnapshot", name="pholdings_snapshot_one_verified"
        ),
        # BEFORE the append-only triggers exist (they refuse a direct insert)
        migrations.RunPython(backfill_history, migrations.RunPython.noop),
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
