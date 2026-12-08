"""Issue a start card only after every marked repair has been accepted.

The card freezes the conclusions exactly as they stood at signing.  Reads of a
signed card return that frozen snapshot, so a later recomputation or a rerun
can never change what the referee was given.
"""
from pydantic import BaseModel
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.sheets import Code


class StartCardIssue(BaseModel):
    card_ref: Code


def _conclusions(conn, draw):
    """All recorded conclusions, including failed rounds kept on file."""
    return conn.execute(
        "SELECT p.patch_ref,t.tag,t.stone_id,t.side,t.round_number,c.best_reference,c.distance,"
        "c.pass_limit,c.passed,c.samples,c.training_digest "
        "FROM repair_patches p JOIN clearance_throws t ON t.draw_code=p.draw_code AND t.patch_ref=p.patch_ref "
        "LEFT JOIN throw_comparisons c ON c.throw_tag=t.tag "
        "WHERE p.draw_code=%s ORDER BY p.patch_ref,t.round_number,t.side",
        (draw["code"],),
    ).fetchall()


def certify(conn, draw, request, actor):
    patches = conn.execute(
        "SELECT patch_ref,current_round,accepted_by FROM repair_patches WHERE draw_code=%s ORDER BY patch_ref",
        (draw["code"],),
    ).fetchall()
    if not patches or any(not row["accepted_by"] for row in patches):
        raise DomainError(409, "All marked patches must pass before issuing the draw start card")
    rounds = {}
    for row in conn.execute(
        "SELECT t.patch_ref,t.round_number,t.side,t.stone_id,t.tag,c.passed FROM clearance_throws t "
        "LEFT JOIN throw_comparisons c ON c.throw_tag=t.tag WHERE t.draw_code=%s "
        "ORDER BY t.patch_ref,t.round_number,t.side",
        (draw["code"],),
    ).fetchall():
        rounds.setdefault((row["patch_ref"], row["round_number"]), []).append(row)
    for patch in patches:
        current = rounds.get((patch["patch_ref"], patch["current_round"]), [])
        if any(result["passed"] is None for result in current):
            raise DomainError(409, "Wait until every current-round comparison has finished")
        if {result["side"] for result in current if result["passed"]} != {"left", "right"}:
            raise DomainError(409, "All current-round throws must pass before issuing the draw start card")
        stones = {result["stone_id"] for result in current if result["passed"]}
        if len(stones) < 2:
            raise DomainError(409, "Passing left and right throws must use two different stones")
    results = _conclusions(conn, draw)
    card = conn.execute(
        "INSERT INTO draw_start_cards(draw_code,card_ref,accepted_patches,certified_by,results) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (draw["code"], request.card_ref, len(patches), actor, Jsonb(results)),
    ).fetchone()
    conn.execute("UPDATE draw_sessions SET phase='certified' WHERE code=%s", (draw["code"],))
    return card
