"""Read-only candidate contracts for the existing 05:06 and 06:00 entry points.

No network, schedule, dispatch, collection or reporting side effect. Trusted
snapshot callers must capture the authenticated server refs, not caller clocks
or the time appearing in Git metadata. See README for the production boundary.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from subprocess import CalledProcessError

import dated_recovery
from edition_visibility import SHA, edition_cutoff, select, stamp
from remote_ledger import RemoteLedgerError


@dataclass(frozen=True)
class View:
    ref_tip: str
    read_finished: datetime

    def check(self, as_of):
        if not isinstance(self.ref_tip, str) or not SHA.fullmatch(self.ref_tip):
            raise ValueError("expected immutable snapshot")
        if self.read_finished.tzinfo is None or self.read_finished > as_of:
            raise ValueError("snapshot was not read at decision time")


class RunState(Enum):
    ACTIVE = "eligible collector active"
    MISSING_OR_FAILED = "authoritatively missing or terminally failed"
    UNKNOWN = "not verified"


def decision_time(day, now):
    if now.tzinfo is None:
        raise ValueError("decision time must be zoned")
    cutoff = edition_cutoff(day)
    return cutoff, min(now, cutoff)


def canonical(day, snapshot, row_reader, root, qualifies, as_of):
    snapshot.check(as_of)
    rows = row_reader(day, snapshot.ref_tip)
    admitted = []
    for row in rows:
        try:
            if stamp(row["observed_utc"]) <= min(as_of, snapshot.read_finished):
                admitted.append(row)
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    return select(day, admitted, root, qualifies=qualifies)


READ_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError,
               CalledProcessError, RemoteLedgerError)


def guard(day, now, runs, published, verified_legacy):
    """'published' and 'verified_legacy' are existing/supplementary reads.

    Transport error must be raised rather than reported as False by the
    existing duplicate checks. An admitted receipt never replaces a known
    active run as an independent duplicate-prevention signal.
    """
    cutoff, as_of = decision_time(day, now)
    if not cutoff-timedelta(minutes=54) <= now < cutoff:
        return "outside_scheduled_dispatch_window"
    if runs == RunState.ACTIVE:
        return "existing_run"
    try:
        if published(as_of):
            return "verified_publication"
    except READ_ERRORS:
        # A diagnostic source may be unavailable without degrading existing
        # independently verified production run/publication controls.
        pass
    try:
        if verified_legacy(as_of):
            return "verified_publication"
    except READ_ERRORS:
        return "reconcile_before_dispatch"
    if runs != RunState.MISSING_OR_FAILED:
        return "reconcile_before_dispatch"
    return "eligible_to_attempt_existing_dispatch"


def report(day, now, observed, dated):
    """Result classification only; never fabricates numerical values."""
    cutoff, as_of = decision_time(day, now)
    if now < cutoff:
        return "not_due", None, ()
    reasons = []
    for label, attempt in (("canonical", observed), ("dated", dated)):
        try:
            value = attempt(as_of)
            if value is not None:
                return label, value, tuple(reasons)
            reasons.append((label, "not found"))
        except READ_ERRORS as exc:
            reasons.append((label, type(exc).__name__))
    return "existing_rescue", None, tuple(reasons)


def dated_snapshot(day, snapshot, repo, loader, as_of, qualifies):
    snapshot.check(as_of)
    bundle, assets = dated_recovery.read_recovery_at_commit(
        repo, snapshot.ref_tip, day, snapshot.read_finished, loader, timedelta(hours=3)
    )
    if not qualifies(bundle, assets):
        raise ValueError("dated bundle does not satisfy report readiness policy")
    return bundle, assets
