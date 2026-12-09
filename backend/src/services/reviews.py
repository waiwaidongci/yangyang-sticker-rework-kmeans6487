from src.database import pool
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, reviews, runs
from src.services import micro_reviews


def read(run_id):
    with pool.connection() as conn:
        review = reviews.retrieve(conn, run_id)
    if review is None:
        raise Problem(404, "review_missing", "The run has no final review.")
    return review


def decide(run_id, actor_id, data):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id, lock=True)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        existing = reviews.retrieve(conn, run_id)
        if existing is not None:
            if existing["verdict"] == data.verdict and existing["note"] == data.note:
                return existing
            raise Problem(409, "review_finalized", "This run already has a final review.")
        if run["state"] != RunState.SUCCEEDED:
            raise Problem(409, "run_not_complete", "Review requires a successful run.")
        if data.verdict == Verdict.APPROVE:
            if not run["report"]["handoff"]["eligible"]:
                raise Problem(409, "gate_not_met", "The reported value did not meet the handoff rule.")
            pending = micro_reviews.pending_ids(conn, run)
            if pending:
                raise Problem(
                    409, "manual_confirmation_required",
                    f"{len(pending)} flagged microzones still await manual confirmation; "
                    "anomalies cannot be published before review.",
                    details={"pending_ids": pending},
                )
        review = reviews.create(conn, run_id, actor_id, data)
        audit.record(conn, actor_id, "review.finalized", run_id, {"verdict": data.verdict.value})
        return review


def bulk_micro_review(run_id, actor_id, decisions):
    """Convenience entry point for the per-microzone manual confirmation batch."""
    return micro_reviews.bulk_decide(run_id, actor_id, decisions)


# Workflow-oriented alias.
review_microzones = bulk_micro_review
