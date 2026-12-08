"""Pin one complete clean-ice reference batch per comparison run.

The reference book grows one trace at a time.  A run must see a stable,
complete batch, and a batch already used is never amended:

* records that arrive while a batch is in use stay pending;
* they take effect together, as one whole new batch, only once a full batch of
  them (:data:`BATCH_SIZE` records) has arrived;
* until then they simply wait for the next batch and never leak into the batch
  being used.

Every recorded trial stores the digest of the batch it was recorded against, so
rechecks keep comparing that trial with the same references even after the book
has grown.
"""
from core.errors import DomainError
from domain import trajectory_dtw

MIN_REFERENCES = 4
BATCH_SIZE = 80


def _book(conn, draw):
    return conn.execute(
        "SELECT ref, speed_ms FROM clean_reference_throws WHERE sheet=%s AND stone_set=%s ORDER BY ref",
        (draw["sheet"], draw["stone_set"]),
    ).fetchall()


def _members(conn, digest):
    return conn.execute(
        "SELECT r.ref,r.speed_ms FROM reference_batches b "
        "JOIN reference_batch_members m ON m.batch_id=b.id "
        "JOIN clean_reference_throws r ON r.ref=m.ref "
        "WHERE b.training_digest=%s ORDER BY r.ref",
        (digest,),
    ).fetchall()


def load(conn, digest):
    """Load a sealed batch verbatim, including the limit fixed at sealing."""
    if digest is None:
        return None
    row = conn.execute(
        "SELECT pass_limit FROM reference_batches WHERE training_digest=%s", (digest,)
    ).fetchone()
    references = _members(conn, digest)
    if row is None or not references:
        return None
    return {"digest": digest, "references": references, "pass_limit": row["pass_limit"]}


def _seal(conn, draw, references):
    digest = trajectory_dtw.digest(references)
    existing = conn.execute(
        "SELECT pass_limit FROM reference_batches WHERE training_digest=%s", (digest,)
    ).fetchone()
    if existing is not None:
        return load(conn, digest)
    limit = trajectory_dtw.Baseline(references, digest).limit()
    conn.execute(
        "INSERT INTO reference_batches(training_digest,sheet,stone_set,reference_count,pass_limit) "
        "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (training_digest) DO NOTHING",
        (digest, draw["sheet"], draw["stone_set"], len(references), limit),
    )
    for row in references:
        conn.execute(
            "INSERT INTO reference_batch_members(batch_id,ref) "
            "SELECT id,%s FROM reference_batches WHERE training_digest=%s",
            (row["ref"], digest),
        )
    return {"digest": digest, "references": list(references), "pass_limit": limit}


def seal(conn, draw, references):
    """Seal an explicit list of references as one batch."""
    if len(references) < MIN_REFERENCES:
        raise DomainError(409, "Four matched clean-ice reference traces are required to seal a batch")
    return _seal(conn, draw, references)


def ensure(conn, draw, digest=None):
    """Return the batch a run must see as ``{digest, references, pass_limit}``.

    A batch that is already sealed is used verbatim, limit included.  Only when
    nothing is sealed yet is the first complete batch (up to
    :data:`BATCH_SIZE` records) sealed.  Later records never leak into a sealed
    batch: a whole new batch of at least :data:`BATCH_SIZE` records takes effect
    as the *next* batch, and anything short of that simply waits.
    """
    pinned = load(conn, digest)
    if pinned is not None:
        return pinned
    latest = conn.execute(
        "SELECT training_digest FROM reference_batches WHERE sheet=%s AND stone_set=%s ORDER BY id DESC LIMIT 1",
        (draw["sheet"], draw["stone_set"]),
    ).fetchone()
    if latest is not None:
        sealed = load(conn, latest["training_digest"])
        marked = {row["ref"] for row in sealed["references"]}
        pending = [row for row in _book(conn, draw) if row["ref"] not in marked]
        if len(pending) < BATCH_SIZE:
            # No complete new batch has arrived; the sealed batch keeps serving.
            return sealed
        return _seal(conn, draw, pending)
    fresh = _book(conn, draw)
    if len(fresh) < MIN_REFERENCES:
        raise DomainError(409, "No complete clean-ice reference batch is available for this draw")
    return _seal(conn, draw, fresh[:BATCH_SIZE])
