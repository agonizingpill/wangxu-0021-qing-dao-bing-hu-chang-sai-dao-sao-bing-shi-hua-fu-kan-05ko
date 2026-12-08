"""Worker dispatch for path-bound instrumented throws."""
from core.errors import DomainError
from domain import trial_comparison


def run(conn, kind, payload):
    if kind == "compare_curling_throw":
        return trial_comparison.run_comparison(conn, payload["tag"])
    raise DomainError(422, "Unknown ice-check worker task")
