"""Manual confirmation workflow for microzones flagged by the analysis.

The clustering engine only *proposes* candidates (``record["review"]``).
Every flagged microzone must receive a human verdict before a run may be
published.  This module is intentionally pure Python so the 240-microzone
review batch is processed in milliseconds and the rules can be tested without
PostgreSQL or Redis.
"""
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any


class MicroVerdict(StrEnum):
    CONFIRMED = "confirmed"  # 人工确认残胶异常，排入复擦工单
    CLEARED = "cleared"      # 人工复核排除（误报或复测已达标）


# Accept the common verdict vocabularies used by callers and tests.
_VERDICT_ALIASES: dict[str, MicroVerdict] = {}
for _value in MicroVerdict:
    _VERDICT_ALIASES[_value.value] = _value
    _VERDICT_ALIASES[_value.name.lower()] = _value
_VERDICT_ALIASES.update({
    "confirm": MicroVerdict.CONFIRMED,
    "confirmed_residue": MicroVerdict.CONFIRMED,
    "residue": MicroVerdict.CONFIRMED,
    "manual_confirm": MicroVerdict.CONFIRMED,
    "manual_confirmed": MicroVerdict.CONFIRMED,
    "true": MicroVerdict.CONFIRMED,
    "yes": MicroVerdict.CONFIRMED,
    "approve": MicroVerdict.CONFIRMED,
    "approved": MicroVerdict.CONFIRMED,
    "needs_rework": MicroVerdict.CONFIRMED,
    "check_residue_by_hand": MicroVerdict.CONFIRMED,
    "clear": MicroVerdict.CLEARED,
    "cleared_residue": MicroVerdict.CLEARED,
    "false_positive": MicroVerdict.CLEARED,
    "dismiss": MicroVerdict.CLEARED,
    "dismissed": MicroVerdict.CLEARED,
    "false": MicroVerdict.CLEARED,
    "no": MicroVerdict.CLEARED,
    "reject": MicroVerdict.CLEARED,
    "rejected": MicroVerdict.CLEARED,
    "wipe_and_verify_zone": MicroVerdict.CLEARED,
})

_ID_KEYS = ("id", "micro_id", "microzone_id", "observation_id", "record_id")
_VERDICT_KEYS = ("verdict", "decision", "result", "state", "manual_verdict", "review_verdict")
_NOTE_KEYS = ("note", "comment", "reason", "remark")


def normalize_verdict(value: Any) -> str:
    """Map a free-form verdict onto the canonical ``confirmed``/``cleared``."""
    if isinstance(value, MicroVerdict):
        return value.value
    if isinstance(value, bool):
        return MicroVerdict.CONFIRMED.value if value else MicroVerdict.CLEARED.value
    if value is None:
        raise ValueError("A manual verdict is required.")
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    try:
        return _VERDICT_ALIASES[key].value
    except KeyError as error:
        raise ValueError(f"Unknown manual review verdict: {value!r}") from error


def flagged_ids(records: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return the review-queue ids in report order."""
    return [str(row["id"]) for row in records if row.get("review")]


def _extract_decision(item: Any) -> tuple[str, str, str | None]:
    if isinstance(item, Mapping):
        micro_id = None
        for key in _ID_KEYS:
            if item.get(key) is not None:
                micro_id = str(item[key])
                break
        if micro_id is None:
            raise ValueError("Each review decision needs a microzone id.")
        raw_verdict = None
        for key in _VERDICT_KEYS:
            if item.get(key) is not None:
                raw_verdict = item[key]
                break
        if raw_verdict is None:
            raise ValueError(f"Review decision for {micro_id} needs a verdict.")
        note = None
        for key in _NOTE_KEYS:
            if item.get(key):
                note = str(item[key])
                break
        return micro_id, normalize_verdict(raw_verdict), note
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        note = str(item[2]) if len(item) > 2 and item[2] is not None else None
        return str(item[0]), normalize_verdict(item[1]), note
    raise ValueError("Review decisions must be objects with id and verdict.")


def normalize_decisions(decisions: Any) -> list[dict[str, Any]]:
    """Normalize list/dict decision payloads into unique ``{id, verdict, note}``.

    Repeated ids collapse to the last decision, which makes bulk re-submission
    idempotent at the domain level.
    """
    if decisions is None:
        return []
    if isinstance(decisions, Mapping):
        normalized: dict[str, dict[str, Any]] = {}
        for micro_id, verdict in decisions.items():
            normalized[str(micro_id)] = {
                "id": str(micro_id),
                "verdict": normalize_verdict(verdict),
                "note": None,
            }
        return list(normalized.values())
    if isinstance(decisions, Sequence) and not isinstance(decisions, (str, bytes)):
        by_id: dict[str, dict[str, Any]] = {}
        for item in decisions:
            micro_id, verdict, note = _extract_decision(item)
            by_id[micro_id] = {"id": micro_id, "verdict": verdict, "note": note}
        return list(by_id.values())
    raise ValueError("Review decisions must be a list or an id->verdict mapping.")


def review_queue(records: Sequence[Mapping[str, Any]], decisions: Any = None) -> dict[str, Any]:
    """Build the manual-review queue and merge any supplied verdicts.

    ``decisions`` is the same payload accepted by :func:`normalize_decisions`.
    The result is a plain dict suitable for persistence checks and HTTP
    responses; processing 240 microzones is O(n) with no model refitting.
    """
    queue_ids = flagged_ids(records)
    verdict_by_id = {item["id"]: item["verdict"] for item in normalize_decisions(decisions)}

    items = []
    resolved = 0
    for row in records:
        micro_id = str(row["id"])
        required = bool(row.get("review"))
        verdict = verdict_by_id.get(micro_id)
        if required:
            if verdict is not None:
                resolved += 1
            items.append({
                "id": micro_id,
                "board": row.get("board"),
                "position": row.get("position"),
                "residue_profile": row.get("residue_profile"),
                "residue_area_pct": row.get("residue_area_pct"),
                "speck_count": row.get("speck_count"),
                "cloth_drag_n": row.get("cloth_drag_n"),
                "centroid_distance": row.get("centroid_distance"),
                "boundary_ratio": row.get("boundary_ratio"),
                "reason": "distance_cutoff_or_profile_boundary",
                "review_required": True,
                "verdict": verdict,
                "reviewed": verdict is not None,
            })
    pending = [item["id"] for item in items if item["verdict"] is None]
    return {
        "items": items,
        "required": len(queue_ids),
        "reviewed": resolved,
        "pending": pending,
        "complete": not pending,
        "total_microzones": len(records),
    }


def apply_manual_reviews(records: Sequence[Mapping[str, Any]], decisions: Any) -> dict[str, Any]:
    """Validate decisions against ``records`` and return the resolved queue.

    Every decision id must exist in the batch.  Decisions may cover any
    microzone (a full 240-zone manual pass); only the algorithm-flagged ids
    are required for publication.  Re-running with the same decisions returns
    the same summary and never duplicates state.
    """
    normalized = normalize_decisions(decisions)
    known_ids = {str(row["id"]) for row in records}
    unknown = [item["id"] for item in normalized if item["id"] not in known_ids]
    if unknown:
        raise ValueError(f"Review decisions reference unknown microzones: {', '.join(unknown[:5])}")

    queue = review_queue(records, normalized)
    decided_flagged = [
        item["id"] for item in queue["items"]
        if item["reviewed"]
    ]
    return {
        **queue,
        "decisions_applied": len(normalized),
        "flagged_resolved": len(decided_flagged),
        "publishable": queue["complete"],
    }


# Workflow-oriented aliases for callers/tests that prefer those names.
bulk_review = apply_manual_reviews
review_microzones = apply_manual_reviews
confirm_microzones = apply_manual_reviews
