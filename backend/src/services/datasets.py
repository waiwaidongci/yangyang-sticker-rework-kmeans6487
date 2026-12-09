import hashlib
import json

from src.database import pool
from src.domain.contract import MIN_ROWS, normalize
from src.errors import Problem
from src.models import audit, datasets


def prepare(data):
    try:
        rows = normalize([row.model_dump() for row in data.rows])
    except ValueError as error:
        raise Problem(422, "invalid_observations", str(error)) from None
    if len(rows) < MIN_ROWS:
        raise Problem(422, "insufficient_rows", f"This project requires at least {MIN_ROWS} observations.")
    checksum = hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
    ).hexdigest()
    return rows, checksum


def ingest(data, actor_id):
    rows, checksum = prepare(data)
    with pool.connection() as conn:
        item, created = datasets.insert(conn, data.name, checksum, rows, actor_id)
        if created:
            audit.record(
                conn, actor_id, "dataset.ingested", item["id"],
                {"rows": len(rows), "checksum": checksum, "version": item["version"],
                 "lineage_id": str(item["lineage_id"])},
            )
    return item


def detail(dataset_id):
    with pool.connection() as conn:
        record = datasets.retrieve(conn, dataset_id)
    if record is None:
        raise Problem(404, "dataset_missing", "Observation batch was not found.")
    return {**record, "preview": record["rows"][:5]}


def list_batches(limit, offset):
    with pool.connection() as conn:
        return datasets.latest(conn, limit, offset)


def list_versions(dataset_id):
    with pool.connection() as conn:
        record = datasets.retrieve(conn, dataset_id)
        if record is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        items = datasets.lineage(conn, record["lineage_id"])
    return {"name": record["name"], "lineage_id": record["lineage_id"], "versions": items}
