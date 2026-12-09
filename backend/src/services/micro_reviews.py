"""Service layer for per-microzone manual confirmation."""
from src.database import pool
from src.domain import review as review_domain
from src.errors import Problem
from src.models import audit, micro_reviews, runs


def _report_records(run):
    report = run["report"] if run is not None else None
    if not isinstance(report, dict):
        return []
    artifact = report.get("artifact")
    if isinstance(artifact, dict) and isinstance(artifact.get("records"), list):
        return artifact["records"]
    return report.get("records") or []


def queue_payload(conn, run, stored=None):
    records = _report_records(run)
    if not records:
        raise Problem(409, "run_not_complete", "The run has no computed microzone results.")
    if stored is None:
        stored = micro_reviews.reviewed_map(conn, run["id"])

    queue = review_domain.review_queue(records)
    items = []
    for item in queue["items"]:
        row = stored.get(item["id"])
        if row is not None:
            item["verdict"] = row["verdict"]
            item["reviewed"] = True
            item["reviewer"] = row.get("reviewer")
            item["reviewer_id"] = str(row["reviewer_id"]) if row.get("reviewer_id") else None
            item["note"] = row.get("note")
            item["created_at"] = row.get("created_at")
            item["updated_at"] = row.get("updated_at")
        items.append(item)
    pending = [item["id"] for item in items if not item["reviewed"]]
    return {
        "run_id": str(run["id"]),
        "total_microzones": queue["total_microzones"],
        "required": queue["required"],
        "reviewed": queue["required"] - len(pending),
        "pending": pending,
        "complete": not pending,
        "items": items,
    }


def get_queue(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        return queue_payload(conn, run)


def pending_ids(conn, run):
    """Ids of algorithm-flagged microzones that still lack a human verdict."""
    records = _report_records(run)
    flagged = review_domain.flagged_ids(records)
    done = micro_reviews.reviewed_ids(conn, run["id"])
    return [micro_id for micro_id in flagged if micro_id not in done]


def bulk_decide(run_id, actor_id, payload):
    try:
        decisions = review_domain.normalize_decisions(payload)
    except ValueError as error:
        raise Problem(422, "invalid_review_decision", str(error)) from None
    if not decisions:
        raise Problem(422, "empty_review_batch", "Provide at least one microzone verdict.")
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id, lock=True)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        if run["state"] != "succeeded" or not run["report"]:
            raise Problem(409, "run_not_complete", "Manual review requires a successful run.")
        records = _report_records(run)
        known_ids = {str(row["id"]) for row in records}
        unknown = [item["id"] for item in decisions if item["id"] not in known_ids]
        if unknown:
            raise Problem(
                422, "unknown_microzone",
                "Review decisions reference microzones absent from this run.",
                details={"unknown_ids": unknown[:50]},
            )
        # Validate verdicts before touching the database.
        for item in decisions:
            try:
                review_domain.normalize_verdict(item["verdict"])
            except ValueError as error:
                raise Problem(422, "invalid_review_decision", str(error)) from None
        micro_reviews.bulk_upsert(
            conn, run_id, actor_id,
            [(item["id"], item["verdict"], item.get("note")) for item in decisions],
        )
        audit.record(
            conn, actor_id, "micro_review.bulk", run_id,
            {"decisions": len(decisions), "ids": [item["id"] for item in decisions][:250]},
        )
        stored = micro_reviews.reviewed_map(conn, run_id)
        result = queue_payload(conn, run, stored)
    return result


def decide_one(run_id, actor_id, micro_id, verdict, note=None):
    return bulk_decide(run_id, actor_id, [{"id": micro_id, "verdict": verdict, "note": note}])
