"""Prototype: observe exact canonical bytes and read eligible immutable receipts.

This does not persist entries, authorize a timestamp supplied by a bundle,
or change the publisher, backup guard or report entry point.
"""
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import re

from read_bundle_candidate import get_bytes, read_canonical, validate_manifest_identity

SCHEMA = "weather-edition-visibility-v1"
UTC = timezone.utc
JST = timezone(timedelta(hours=9))
HOURS = 3
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
CLOCK = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)")


def edition_cutoff(day):
    d = date.fromisoformat(day)
    if d.isoformat() != day:
        raise ValueError("noncanonical edition date")
    return datetime.combine(d, time(6), JST).astimezone(UTC)


def stamp(value):
    if not isinstance(value, str) or not CLOCK.fullmatch(value):
        raise ValueError("invalid zoned timestamp")
    return datetime.fromisoformat(value).astimezone(UTC)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def base_for(source_root, commit):
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        raise ValueError("invalid immutable Git commit")
    return source_root.rstrip("/") + "/" + commit + "/"


def chronology(day, manifest, observed):
    cutoff = edition_cutoff(day)
    validate_manifest_identity(manifest, day)
    products = manifest.get("products")
    if not isinstance(products, dict):
        raise ValueError("missing product preparation time")
    collected = stamp(manifest["collection_utc"])
    prepared = stamp(products["prepared_at_utc"])
    if not cutoff-timedelta(hours=HOURS) <= collected <= prepared <= observed <= cutoff:
        raise ValueError("outside report eligibility window")
    if stamp(manifest["window_start_utc"]) != cutoff or stamp(manifest["window_end_utc"]) != cutoff + timedelta(days=1):
        raise ValueError("invalid report forecast window")
    return collected, prepared


def pinned_read(base, blob, read):
    manifest_url = base + "latest/manifest.json"

    def load(url, expected_size=None):
        if url == manifest_url:
            return blob
        return read(url, expected_size=expected_size)
    return load


def observe(day, commit, expected_digest, source_root, *, read=get_bytes, now=None):
    """Verify exact manifest and advertised products; time it after final read."""
    if not isinstance(expected_digest, str) or not DIGEST.fullmatch(expected_digest):
        raise ValueError("invalid expected manifest digest")
    base = base_for(source_root, commit)
    cutoff = edition_cutoff(day)
    blob = read(base + "latest/manifest.json", expected_size=2_000_000)
    if len(blob) > 2_000_000 or digest(blob) != expected_digest:
        raise ValueError("observed manifest digest mismatch")
    manifest = json.loads(blob)
    chronology(day, manifest, cutoff)
    read_canonical(commit, base, day, cutoff, HOURS, read=pinned_read(base, blob, read))
    observed = stamp((now or (lambda: datetime.now(UTC)))().isoformat())
    collected, prepared = chronology(day, manifest, observed)
    return dict(schema=SCHEMA, day=day, commit=commit, manifest_sha256=expected_digest,
                collected_utc=collected.isoformat(), prepared_utc=prepared.isoformat(),
                observed_utc=observed.isoformat())


def select(day, receipts, source_root, *, qualifies):
    """Use a trusted externally persisted ledger, not times asserted by data.

    'qualifies' is the caller's existing numerical/core-product policy; this
    prototype never treats the receipt or generic quality flag as completeness.
    Late or malformed observations cannot eclipse an eligible immutable entry.
    """
    cutoff = edition_cutoff(day)
    ranked = []
    for row in receipts:
        try:
            if row["schema"] != SCHEMA or row["day"] != day:
                continue
            col, prep, obs = (stamp(row[k]) for k in ("collected_utc", "prepared_utc", "observed_utc"))
            commit, expected = row["commit"], row["manifest_sha256"]
            base = base_for(source_root, commit)
            if not DIGEST.fullmatch(expected) or not cutoff-timedelta(hours=HOURS) <= col <= prep <= obs <= cutoff:
                continue
            ranked.append((col, prep, obs, commit, base, expected))
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    for col, prep, obs, commit, base, expected in sorted(set(ranked), reverse=True):
        try:
            b = get_bytes(base + "latest/manifest.json", expected_size=2_000_000)
            if len(b) > 2_000_000 or digest(b) != expected:
                continue
            manifest = json.loads(b)
            if chronology(day, manifest, obs) != (col, prep):
                continue
            bundle, files = read_canonical(commit, base, day, cutoff, HOURS,
                                           read=pinned_read(base, b, get_bytes))
            if qualifies(bundle, files):
                return bundle, files
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            continue
    raise ValueError("no independently observed eligible canonical edition")
