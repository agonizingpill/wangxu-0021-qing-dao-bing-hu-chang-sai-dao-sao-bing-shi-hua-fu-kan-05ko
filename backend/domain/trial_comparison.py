"""Compute and recompute one recorded trial against its pinned reference batch.

The comparison row is keyed by the trial tag, so recomputation refreshes the
same conclusion instead of appending a second one.  A trial that already has a
pinned batch keeps using it, which makes a recheck reproducible even after
late reference records arrived.
"""
from core.errors import DomainError
from domain import reference_batches, sheets, trajectory_dtw


def _trial(conn, tag):
    row = conn.execute("SELECT * FROM clearance_throws WHERE tag=%s", (tag,)).fetchone()
    if row is None:
        raise DomainError(404, "Instrumented throw not found")
    return row


def compute(conn, tag):
    """Return (trial, result, batch digest) using the trial's pinned batch."""
    trial = _trial(conn, tag)
    draw = sheets.get_draw(conn, trial["draw_code"], change=True)
    existing = conn.execute(
        "SELECT reference_batch, pass_limit FROM throw_comparisons WHERE throw_tag=%s", (tag,)
    ).fetchone()
    batch = reference_batches.ensure(conn, draw, existing and existing["reference_batch"])
    stored = existing["pass_limit"] if existing else None
    return trial, trajectory_dtw.Baseline(
        batch["references"], batch["digest"], stored).compare(trial["speed_ms"]), batch["digest"]


def store(conn, tag):
    """Insert the trial's single conclusion, or refresh that same row in place."""
    trial, result, digest = compute(conn, tag)
    return conn.execute(
        "INSERT INTO throw_comparisons(throw_tag,best_reference,distance,pass_limit,passed,samples,"
        "training_digest,reference_batch) "
        "VALUES (%(tag)s,%(best_reference)s,%(distance)s,%(pass_limit)s,%(passed)s,%(samples)s,"
        "%(training_digest)s,%(batch)s) "
        "ON CONFLICT (throw_tag) DO UPDATE SET best_reference=EXCLUDED.best_reference,"
        "distance=EXCLUDED.distance,pass_limit=EXCLUDED.pass_limit,passed=EXCLUDED.passed,"
        "samples=EXCLUDED.samples,training_digest=EXCLUDED.training_digest,"
        "reference_batch=EXCLUDED.reference_batch,compared_at=now() RETURNING *",
        {"tag": tag, "batch": digest, **result},
    ).fetchone()


def run_comparison(conn, tag):
    return store(conn, tag)
