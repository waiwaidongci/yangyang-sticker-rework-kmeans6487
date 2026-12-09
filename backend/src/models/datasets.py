from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = "id, name, checksum, row_count, version, lineage_id, created_at"


def insert(conn, name, checksum, rows, actor_id):
    """Insert a dataset version.

    * Same name + same checksum returns the existing batch row (re-upload of
      identical content is idempotent and keeps the same dataset id).
    * Same name + different checksum (e.g. three boards appended) creates a
      new immutable version in the same lineage.  Previous versions and the
      runs/releases built from them are untouched.
    """
    existing = conn.execute(
        f"SELECT {SUMMARY} FROM datasets WHERE name=%s AND checksum=%s",
        (name, checksum),
    ).fetchone()
    if existing is not None:
        return existing, False

    previous = conn.execute(
        "SELECT id, lineage_id, version FROM datasets WHERE name=%s "
        "ORDER BY version DESC, created_at DESC LIMIT 1",
        (name,),
    ).fetchone()
    new_id = uuid4()
    if previous is None:
        version = 1
        lineage_id = new_id
    else:
        version = int(previous["version"]) + 1
        lineage_id = previous["lineage_id"]

    created = conn.execute(
        f"""INSERT INTO datasets
            (id, name, checksum, rows, row_count, created_by, version, lineage_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {SUMMARY}""",
        (new_id, name, checksum, Jsonb(rows), len(rows), actor_id, version, lineage_id),
    ).fetchone()
    return created, True


def retrieve(conn, dataset_id):
    return conn.execute("SELECT * FROM datasets WHERE id=%s", (dataset_id,)).fetchone()


def latest(conn, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM datasets ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def versions(conn, name):
    return conn.execute(
        f"SELECT {SUMMARY} FROM datasets WHERE name=%s ORDER BY version ASC",
        (name,),
    ).fetchall()


def lineage(conn, lineage_id):
    return conn.execute(
        f"SELECT {SUMMARY} FROM datasets WHERE lineage_id=%s ORDER BY version ASC",
        (lineage_id,),
    ).fetchall()
