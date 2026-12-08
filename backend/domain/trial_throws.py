"""Collect instrumented throws crossing both halves of the marked repair."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from core.jobs import enqueue
from domain import patch_geometry, reference_book, reference_batches, sheets, trial_comparison


class TestThrow(BaseModel):
    tag: sheets.Code
    stone_id: sheets.Code
    lane_cm: sheets.Coordinate
    from_cm: sheets.Coordinate
    to_cm: sheets.Coordinate
    speed_ms: sheets.SpeedTrace


class Recheck(BaseModel):
    tags: list[sheets.Code] = Field(min_length=1, max_length=64)


def add(conn, draw, patch_ref, data):
    patch = patch_geometry.get(conn, draw["code"], patch_ref)
    if patch["accepted_by"]:
        raise DomainError(409, "Sweep patch already has accepted throws")
    side = patch_geometry.crossed_side(sheets.get_sheet(conn, draw["sheet"]), patch, data.from_cm,
                                      data.to_cm, data.lane_cm)
    reference_book.validate_trace(data.speed_ms)
    # A stable, complete batch must exist before the throw is recorded, so a
    # later recheck can reproduce the verdict against the same batch.
    reference_batches.ensure(conn, draw)
    trial = conn.execute(
        "INSERT INTO clearance_throws(tag,draw_code,patch_ref,round_number,stone_id,side,lane_cm,from_cm,to_cm,"
        "speed_ms) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (data.tag, draw["code"], patch_ref, patch["current_round"], data.stone_id, side, data.lane_cm,
         data.from_cm, data.to_cm, data.speed_ms),
    ).fetchone()
    job = enqueue(conn, "compare_curling_throw", {"tag": data.tag})
    return {"throw": trial, "job": job}


def recheck(conn, draw, tags):
    """Rerun conclusions for already recorded trials; never add new verdicts.

    Every tag keeps exactly one conclusion row: a finished comparison is
    refreshed in place, an unfinished one reuses its queued job instead of
    queueing a second comparison.
    """
    rows = conn.execute(
        "SELECT tag, draw_code FROM clearance_throws WHERE tag = ANY(%s) ORDER BY tag", (list(tags),)
    ).fetchall()
    found = {row["tag"] for row in rows}
    missing = [tag for tag in tags if tag not in found]
    if missing:
        raise DomainError(404, "Instrumented throw not found: " + ", ".join(missing))
    foreign = sorted({row["tag"] for row in rows if row["draw_code"] != draw["code"]})
    if foreign:
        raise DomainError(409, "Trial throws belong to another draw: " + ", ".join(foreign))
    queued, rerun = [], []
    for row in rows:
        # An unfinished trial already has a comparison job; rerunning it would
        # queue a duplicate, so leave that job to finish.
        comparison = conn.execute(
            "SELECT 1 FROM throw_comparisons WHERE throw_tag=%s", (row["tag"],)
        ).fetchone()
        if comparison is None:
            busy = conn.execute(
                "SELECT 1 FROM jobs WHERE kind='compare_curling_throw' AND status='queued' "
                "AND payload->>'tag'=%s LIMIT 1", (row["tag"],),
            ).fetchone()
            if busy is not None:
                queued.append(row["tag"])
                continue
        # Recomputing refreshes that tag's single existing conclusion row.
        trial_comparison.store(conn, row["tag"])
        rerun.append(row["tag"])
    return {"requested": len(tags), "recomputed": len(rerun), "still_queued": len(queued),
            "jobs": queued}


BOOK_FIELDS = ("t.tag,t.stone_id,t.side,t.lane_cm,t.from_cm,t.to_cm,t.round_number,"
               "c.best_reference,c.distance,c.pass_limit,c.passed,c.samples,c.training_digest,"
               "c.reference_batch,c.compared_at")


def _book(conn, code, patch_ref, clause, params):
    return conn.execute(
        f"SELECT {BOOK_FIELDS} FROM clearance_throws t LEFT JOIN throw_comparisons c ON c.throw_tag=t.tag "
        "WHERE t.draw_code=%s AND t.patch_ref=%s AND " + clause + " ORDER BY t.tag",
        (code, patch_ref, *params),
    ).fetchall()


def read_back(conn, code, patch_ref, tags):
    """Conclusions as stored on the original trial rows (never recomputed)."""
    rows = _book(conn, code, patch_ref, "t.tag = ANY(%s)", (list(tags),)) if tags else []
    found = {row["tag"] for row in rows}
    missing = [tag for tag in tags if tag not in found]
    return {"conclusions": rows, "missing": missing}


def read_one(conn, code, patch_ref, tag):
    rows = _book(conn, code, patch_ref, "t.tag = %s", (tag,))
    return rows[0] if rows else None


def results(conn, code, patch_ref, round_number=None):
    return _book(conn, code, patch_ref,
                 "(%s::int IS NULL OR t.round_number=%s)", (round_number, round_number))

