"""Persistence for per-microzone manual confirmation verdicts."""


def reviewed_map(conn, run_id):
    """Return ``{micro_id: row}`` for every recorded verdict on a run."""
    rows = conn.execute(
        """SELECT m.micro_id, m.verdict, m.reviewer_id, m.note,
                  m.created_at, m.updated_at, u.username AS reviewer
           FROM micro_reviews m
           JOIN users u ON u.id = m.reviewer_id
           WHERE m.run_id = %s""",
        (run_id,),
    ).fetchall()
    return {row["micro_id"]: row for row in rows}


def bulk_upsert(conn, run_id, reviewer_id, decisions):
    """Insert or update many verdicts in one statement batch.

    ``decisions`` is an iterable of ``(micro_id, verdict, note)``.  The
    primary key ``(run_id, micro_id)`` makes repeated submissions idempotent:
    re-reviewing the same 240 microzones updates rows instead of adding results.
    """
    payload = [
        (run_id, micro_id, verdict, reviewer_id, note)
        for micro_id, verdict, note in decisions
    ]
    if payload:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO micro_reviews
                       (run_id, micro_id, verdict, reviewer_id, note)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (run_id, micro_id) DO UPDATE SET
                       verdict = EXCLUDED.verdict,
                       reviewer_id = EXCLUDED.reviewer_id,
                       note = EXCLUDED.note,
                       updated_at = now()""",
                payload,
            )
    return reviewed_map(conn, run_id)


def reviewed_ids(conn, run_id) -> set[str]:
    rows = conn.execute(
        "SELECT micro_id FROM micro_reviews WHERE run_id=%s", (run_id,),
    ).fetchall()
    return {row["micro_id"] for row in rows}
