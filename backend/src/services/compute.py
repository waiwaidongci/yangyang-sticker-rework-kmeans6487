import json
import logging

from src.database import pool
from src.domain import algorithm, decision
from src.domain.contract import Parameters
from src.models import audit, datasets, runs


logger = logging.getLogger(__name__)


def _load_anchor(conn, job, dataset):
    """Find the established profile set for this batch lineage.

    A dataset version created by appending boards shares ``lineage_id`` with
    the original 180-microzone batch.  The latest succeeded run of the lineage
    supplies the frozen profiles and the accepted per-microzone judgments.
    """
    lineage_id = dataset.get("lineage_id") or dataset["id"]
    previous = runs.latest_succeeded_in_lineage(conn, lineage_id, exclude_run_id=job["id"])
    if previous is None or not previous.get("report"):
        return None, None
    report = previous["report"]
    if not isinstance(report, dict):
        return None, None
    model = algorithm.anchor_from_report(report)
    if model is None:
        return None, None
    if model.cluster_count != job["parameters"]["cluster_count"]:
        logger.info(
            "Lineage anchor cluster_count=%s does not match run %s params=%s; refitting.",
            model.cluster_count, job["id"], job["parameters"]["cluster_count"],
        )
        return None, None
    return report, previous["id"]


def process_one():
    with pool.connection() as conn:
        job = runs.claim(conn)
        if job is None:
            return False
        dataset = datasets.retrieve(conn, job["dataset_id"])
        anchor_report, anchor_run_id = _load_anchor(conn, job, dataset)
    report = None
    failure = None
    try:
        parameters = Parameters.model_validate(job["parameters"])
        if anchor_report is not None:
            result = algorithm.evaluate(dataset["rows"], parameters, anchor=anchor_report)
            analysis_mode = "anchored"
        else:
            result = algorithm.evaluate(dataset["rows"], parameters)
            analysis_mode = result.get("mode", "baseline")
        records = result["records"]
        if not records or any(set(record) != set(records[0]) for record in records):
            raise ValueError("Calculation returned inconsistent output rows.")
        report = {
            "dataset_sha256": dataset["checksum"],
            "dataset_version": dataset.get("version", 1),
            "lineage_id": str(dataset.get("lineage_id") or dataset["id"]),
            "observations": dataset["row_count"],
            "analysis_mode": analysis_mode,
            "anchor_run_id": str(anchor_run_id) if anchor_run_id else None,
            "metrics": result["metrics"],
            "diagnostics": result["diagnostics"],
            "handoff": decision.handoff(result),
            "artifact": {"columns": list(records[0]), "records": records},
        }
        json.dumps(report, allow_nan=False)
    except ValueError as error:
        failure = str(error)[:300]
        report = None
    except Exception:
        logger.exception("Run %s failed", job["id"])
        failure = "Calculation failed. Review the runtime log and submit a new run."
        report = None
    with pool.connection() as conn:
        saved = runs.finish(conn, job["id"], job["claim_token"], report, failure)
        if saved:
            audit.record(conn, job["created_by"], "run.failed" if failure else "run.succeeded", job["id"], {"attempt": job["attempts"]})
    return True
