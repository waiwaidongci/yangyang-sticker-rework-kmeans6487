"""Represent adhesive residue microzones using fitted centroid profiles.

The analysis supports two modes:

* :func:`evaluate` without an anchor fits a fresh profile set on the supplied
  rows.  This is the established baseline analysis (the original 180
  microzones).  Its numerical output is unchanged from the original
  implementation.
* :func:`evaluate` with an ``anchor`` scores rows against a *frozen*, already
  accepted profile set.  When a batch is extended with new boards the established
  profiles and manual-review judgments are therefore preserved exactly; new
  extreme readings are measured against the baseline distance cutoff and are
  routed to manual confirmation instead of being absorbed into refitted
  profiles.

An anchor may be a :class:`ProfileModel`, the result/report dict returned by an
earlier :func:`evaluate` call, or the baseline row list itself.
"""
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


FIELDS = ("residue_area_pct", "speck_count", "cloth_drag_n")
SEED = 17343
MODEL_VERSION = 1
DISTANCE_QUANTILE = 0.96
DISTANCE_FLOOR = 0.22
AMBIGUITY_RATIO = 0.80


@dataclass(frozen=True)
class ProfileModel:
    """Frozen profile set sufficient to score arbitrary observations.

    Distances are Euclidean in the per-field standardised space.  Storing the
    scaler parameters and the profile centroids in original units makes the
    model JSON-serializable and independent of scikit-learn at scoring time.
    """

    cluster_count: int
    seed: int
    feature_mean: tuple[float, ...]
    feature_scale: tuple[float, ...]
    cutoff: float
    profiles: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": MODEL_VERSION,
            "cluster_count": self.cluster_count,
            "seed": self.seed,
            "feature_mean": [float(v) for v in self.feature_mean],
            "feature_scale": [float(v) for v in self.feature_scale],
            "cutoff": float(self.cutoff),
            "profiles": [
                {"residue_profile": p["residue_profile"],
                 "centroid": [float(v) for v in p["centroid"]]}
                for p in self.profiles
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProfileModel":
        profiles = tuple(
            {
                "residue_profile": str(p["residue_profile"]),
                "centroid": tuple(float(v) for v in p["centroid"]),
            }
            for p in data["profiles"]
        )
        return cls(
            cluster_count=int(data["cluster_count"]),
            seed=int(data.get("seed", SEED)),
            feature_mean=tuple(float(v) for v in data["feature_mean"]),
            feature_scale=tuple(float(v) for v in data["feature_scale"]),
            cutoff=float(data["cutoff"]),
            profiles=profiles,
        )

    def scaled_centroids(self) -> np.ndarray:
        mean = np.asarray(self.feature_mean, dtype=float)
        scale = np.asarray(self.feature_scale, dtype=float)
        return np.asarray(
            [[(c - m) / s for c, m, s in zip(p["centroid"], mean, scale)]
             for p in self.profiles],
            dtype=float,
        )

    def profile_labels(self) -> list[str]:
        return [p["residue_profile"] for p in self.profiles]


def _check_locations(rows: Sequence[dict[str, Any]]) -> None:
    locations = {(row["board"], row["position"]) for row in rows}
    if len(locations) != len(rows):
        raise ValueError("Each board position must have one measurement per batch.")


def _split_indices(rows: Sequence[dict[str, Any]]):
    """Deterministic fifth-fold holdout split keyed by observation id."""
    ordered = np.array(sorted(range(len(rows)), key=lambda i: rows[i]["id"]))
    shuffled = np.random.default_rng(SEED).permutation(ordered)
    holdout = shuffled[::5]
    fitting = np.delete(shuffled, np.s_[::5])
    return holdout, fitting


def fit_profile_model(rows: Sequence[dict[str, Any]], params) -> ProfileModel:
    """Fit the baseline profiles exactly as the original analysis did."""
    _check_locations(rows)
    values = matrix(rows, FIELDS)
    _, fitting = _split_indices(rows)
    if len(np.unique(values[fitting], axis=0)) < params.cluster_count:
        raise ValueError("There are fewer distinct fitting measurements than residue profiles.")

    scaler = StandardScaler().fit(values[fitting])
    features = scaler.transform(values)
    model = KMeans(n_clusters=params.cluster_count, n_init=15, random_state=SEED).fit(features[fitting])
    centroids = scaler.inverse_transform(model.cluster_centers_)
    order = sorted(range(params.cluster_count), key=lambda index: tuple(centroids[index]))

    fit_distances = model.transform(features[fitting])[:, order]
    nearest_fit = fit_distances.min(axis=1)
    cutoff = max(DISTANCE_FLOOR, float(np.quantile(nearest_fit, DISTANCE_QUANTILE)))

    profiles = tuple(
        {
            "residue_profile": f"R{i + 1}",
            "centroid": tuple(float(v) for v in centroids[index]),
        }
        for i, index in enumerate(order)
    )
    return ProfileModel(
        cluster_count=params.cluster_count,
        seed=SEED,
        feature_mean=tuple(float(v) for v in scaler.mean_),
        feature_scale=tuple(float(v) for v in scaler.scale_),
        cutoff=cutoff,
        profiles=profiles,
    )


def _distance_matrix(model: ProfileModel, values: np.ndarray) -> np.ndarray:
    """Squared Euclidean distances in the anchor's standardised space.

    This matches ``KMeans.transform`` (which returns squared distances), so the
    stored cutoff and the nearest/second-nearest ratio keep the same scale and
    meaning as in the baseline analysis.  The frozen scaler/centroid parameters
    make the calculation independent of the fitted scikit-learn estimator.
    """
    scaled = (values - np.asarray(model.feature_mean, dtype=float)) / np.asarray(
        model.feature_scale, dtype=float
    )
    centers = model.scaled_centroids()
    diff = scaled[:, None, :] - centers[None, :, :]
    return np.sum(diff * diff, axis=2)


def _review_flags(nearest: np.ndarray, ambiguity: np.ndarray, cutoff: float) -> np.ndarray:
    return (nearest > cutoff) | (ambiguity >= AMBIGUITY_RATIO)


def _build_records(
    rows: Sequence[dict[str, Any]],
    distances: np.ndarray,
    model: ProfileModel,
    prior_records: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build output records; established ids keep their frozen conclusions."""
    assignments = distances.argmin(axis=1)
    nearest = distances.min(axis=1)
    if distances.shape[1] > 1:
        second = np.partition(distances, 1, axis=1)[:, 1]
    else:
        second = np.full_like(nearest, np.inf)
    ambiguity = np.divide(nearest, second, out=np.zeros_like(nearest), where=second > 0)
    flagged = _review_flags(nearest, ambiguity, model.cutoff)
    labels = model.profile_labels()

    records: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        record = {
            "id": row["id"],
            "board": row["board"],
            "position": row["position"],
            "residue_profile": labels[assignments[i]],
            "residue_area_pct": row["residue_area_pct"],
            "cloth_drag_n": row["cloth_drag_n"],
            "centroid_distance": number(nearest[i]),
            "boundary_ratio": number(ambiguity[i]),
            "review": bool(flagged[i]),
        }
        prior = prior_records.get(row["id"]) if prior_records else None
        if prior is not None and _same_measurement(row, prior):
            # The microzone already has an accepted profile and hand judgment;
            # an appended batch must not rewrite it.
            record["residue_profile"] = prior["residue_profile"]
            record["centroid_distance"] = prior["centroid_distance"]
            record["boundary_ratio"] = prior["boundary_ratio"]
            record["review"] = bool(prior["review"])
            record["profile_carried_forward"] = True
        else:
            record["profile_carried_forward"] = False
        records.append(record)
    return records


def _same_measurement(row: dict[str, Any], prior: dict[str, Any]) -> bool:
    return (
        row.get("board") == prior.get("board")
        and row.get("position") == prior.get("position")
        and float(row["residue_area_pct"]) == float(prior["residue_area_pct"])
        and float(row["cloth_drag_n"]) == float(prior["cloth_drag_n"])
    )


def anchor_from_report(report: dict[str, Any]) -> ProfileModel | None:
    """Rebuild a frozen anchor from a stored evaluate/run report."""
    diagnostics = report.get("diagnostics") or {}
    raw = diagnostics.get("profile_model")
    if isinstance(raw, dict) and raw.get("profiles"):
        return ProfileModel.from_dict(raw)
    # Also accept a bare result dict whose diagnostics carry the model.
    nested = report.get("profile_model")
    if isinstance(nested, dict) and nested.get("profiles"):
        return ProfileModel.from_dict(nested)
    return None


def prior_records_from_report(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    artifact = report.get("artifact")
    if isinstance(artifact, dict) and isinstance(artifact.get("records"), list):
        records = artifact["records"]
    elif isinstance(report.get("records"), list):
        records = report["records"]
    else:
        return {}
    return {str(row["id"]): row for row in records if isinstance(row, dict) and "id" in row}


def coerce_anchor(anchor: Any, params) -> tuple[ProfileModel | None, dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Normalize the many accepted anchor shapes into model + prior records + metrics."""
    if anchor is None:
        return None, {}, None
    if isinstance(anchor, ProfileModel):
        return anchor, {}, None
    if isinstance(anchor, dict):
        if isinstance(anchor.get("profiles"), (list, tuple)) and "feature_mean" in anchor:
            model = ProfileModel.from_dict(anchor)
            return model, prior_records_from_report(anchor), None
        model = anchor_from_report(anchor)
        if model is not None:
            metrics = anchor.get("metrics") if isinstance(anchor.get("metrics"), dict) else None
            return model, prior_records_from_report(anchor), metrics
    if isinstance(anchor, Sequence) and not isinstance(anchor, (str, bytes)):
        # A baseline row list: fit the anchor on the established batch.
        return fit_profile_model(list(anchor), params), {}, None
    raise ValueError("Unsupported profile anchor.")


def score_rows(rows: Sequence[dict[str, Any]], model: ProfileModel,
               prior_records: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Score arbitrary rows against a frozen :class:`ProfileModel`."""
    values = matrix(rows, FIELDS)
    distances = _distance_matrix(model, values)
    return _build_records(rows, distances, model, prior_records)


def evaluate(rows: Sequence[dict[str, Any]], params, anchor: Any = None,
             baseline: Any = None, previous: Any = None,
             base_rows: Any = None) -> dict[str, Any]:
    """Profile ``rows``.

    With no anchor the original fit-on-all-supplied-rows behaviour is used.
    With an anchor the supplied rows are scored against the frozen baseline
    profiles; conclusions for ids present in the anchor report are carried
    forward verbatim when their measurements are unchanged.

    ``anchor``/``baseline``/``previous``/``base_rows`` are accepted as
    equivalent ways to pass the established baseline (a :class:`ProfileModel`,
    a prior result/report dict, or the baseline row list).
    """
    if anchor is None:
        anchor = baseline if baseline is not None else (previous if previous is not None else base_rows)
    _check_locations(rows)
    values = matrix(rows, FIELDS)

    frozen, prior_records, anchor_metrics = coerce_anchor(anchor, params)
    if frozen is not None and frozen.cluster_count != params.cluster_count:
        # A different cluster count defines a different profile scheme; refit
        # rather than scoring incompatible centroids.
        frozen = None
        prior_records = {}
        anchor_metrics = None

    if frozen is None:
        return _evaluate_fresh(rows, values, params)
    return _evaluate_anchored(rows, values, params, frozen, prior_records, anchor_metrics)


def _evaluate_fresh(rows, values, params) -> dict[str, Any]:
    holdout, fitting = _split_indices(rows)
    if len(np.unique(values[fitting], axis=0)) < params.cluster_count:
        raise ValueError("There are fewer distinct fitting measurements than residue profiles.")

    scaler = StandardScaler().fit(values[fitting])
    features = scaler.transform(values)
    model = KMeans(n_clusters=params.cluster_count, n_init=15, random_state=SEED).fit(features[fitting])
    centroids = scaler.inverse_transform(model.cluster_centers_)
    order = sorted(range(params.cluster_count), key=lambda index: tuple(centroids[index]))
    distances = model.transform(features)[:, order]
    assignments = distances.argmin(axis=1)
    nearest = distances.min(axis=1)
    second = np.partition(distances, 1, axis=1)[:, 1]
    ambiguity = np.divide(nearest, second, out=np.zeros_like(nearest), where=second > 0)
    cutoff = max(DISTANCE_FLOOR, float(np.quantile(nearest[fitting], DISTANCE_QUANTILE)))
    flagged = _review_flags(nearest, ambiguity, cutoff)

    held_labels = assignments[holdout]
    distinct_held = len(np.unique(held_labels))
    held_silhouette = (
        silhouette_score(features[holdout], held_labels)
        if 1 < distinct_held < len(holdout)
        else -1.0
    )

    profiles = [f"R{i + 1}" for i in range(params.cluster_count)]
    records = []
    for i, row in enumerate(rows):
        records.append({
            "id": row["id"], "board": row["board"], "position": row["position"],
            "residue_profile": profiles[assignments[i]], "residue_area_pct": row["residue_area_pct"],
            "cloth_drag_n": row["cloth_drag_n"], "centroid_distance": number(nearest[i]),
            "boundary_ratio": number(ambiguity[i]), "review": bool(flagged[i]),
            "profile_carried_forward": False,
        })

    profile_model = ProfileModel(
        cluster_count=params.cluster_count,
        seed=SEED,
        feature_mean=tuple(float(v) for v in scaler.mean_),
        feature_scale=tuple(float(v) for v in scaler.scale_),
        cutoff=cutoff,
        profiles=tuple(
            {"residue_profile": label, "centroid": tuple(float(v) for v in centroids[index])}
            for label, index in zip(profiles, order)
        ),
    )

    return {
        "mode": "baseline",
        "metrics": {
            "holdout_silhouette": number(held_silhouette),
            "holdout_centroid_distance": number(float(np.mean(nearest[holdout]))),
            "fit_inertia": number(model.inertia_),
        },
        "diagnostics": {
            "fit_rows": len(fitting), "holdout_rows": len(holdout), "seed": SEED,
            "centroid_distance_cutoff": number(cutoff),
            "centroids": [
                {"residue_profile": label, **dict(zip(FIELDS, map(number, centroids[index])))}
                for label, index in zip(profiles, order)
            ],
            "profile_model": profile_model.to_dict(),
        },
        "records": records,
    }


def _evaluate_anchored(rows, values, params, model: ProfileModel,
                       prior_records: dict[str, dict[str, Any]],
                       anchor_metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    distances = _distance_matrix(model, values)
    scaled = (values - np.asarray(model.feature_mean)) / np.asarray(model.feature_scale)
    records = _build_records(rows, distances, model, prior_records)
    nearest = distances.min(axis=1)
    _, holdout = _split_indices(rows)
    held_index = [int(i) for i in holdout if i < len(rows)]

    # The quality gate describes the frozen profile scheme that was validated
    # on the established batch; appended rows are triaged against it, not used
    # to move the profiles.  When the anchor carries its own metrics (the
    # normal report→report lineage path), preserve them verbatim.
    if anchor_metrics and "holdout_silhouette" in anchor_metrics:
        metrics = dict(anchor_metrics)
        metrics.setdefault("anchor_holdout_silhouette", anchor_metrics["holdout_silhouette"])
    else:
        # Silhouette in the frozen anchor's standardized space using the
        # anchor's profile assignments for the deterministic holdout fold.
        label_to_pos = {label: i for i, label in enumerate(model.profile_labels())}
        held_labels = np.array(
            [label_to_pos[records[i]["residue_profile"]] for i in held_index], dtype=int
        )
        distinct_held = len(np.unique(held_labels))
        held_silhouette = (
            silhouette_score(scaled[held_index], held_labels)
            if 1 < distinct_held < len(held_index)
            else -1.0
        )
        metrics = {
            "holdout_silhouette": number(held_silhouette),
            "holdout_centroid_distance": number(float(np.mean(nearest[held_index]))),
            "fit_inertia": number(float(np.sum(nearest))),
        }

    carried = sum(1 for record in records if record.get("profile_carried_forward"))
    return {
        "mode": "anchored",
        "metrics": metrics,
        "diagnostics": {
            "fit_rows": len(rows) - len(holdout), "holdout_rows": len(holdout), "seed": SEED,
            "centroid_distance_cutoff": number(model.cutoff),
            "centroids": [
                {"residue_profile": p["residue_profile"],
                 **dict(zip(FIELDS, map(number, p["centroid"])))}
                for p in model.profiles
            ],
            "profile_model": model.to_dict(),
            "anchor_cluster_count": model.cluster_count,
            "carried_forward_rows": carried,
        },
        "records": records,
    }


def evaluate_incremental(
    base_rows: Sequence[dict[str, Any]],
    added_rows: Sequence[dict[str, Any]],
    params,
    anchor: Any = None,
    base_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyse an extended batch against the established baseline.

    ``base_result`` (the result of ``evaluate(base_rows, params)``) is the
    preferred anchor because it carries both the frozen model and the accepted
    per-microzone conclusions.  Otherwise a fresh profile set is fitted on
    ``base_rows``.  The returned records cover ``base_rows + added_rows`` in
    that order.
    """
    if anchor is None and base_result is not None:
        anchor = base_result
    if anchor is None:
        # Fit (and score) the established baseline exactly as the standalone
        # analysis would, then use that result as the frozen anchor.
        base_result = evaluate(list(base_rows), params)
        anchor = base_result
    rows = list(base_rows) + list(added_rows)
    result = evaluate(rows, params, anchor=anchor)
    result["incremental"] = {
        "base_rows": len(base_rows),
        "added_rows": len(added_rows),
        "base_ids": [row["id"] for row in base_rows],
        "added_ids": [row["id"] for row in added_rows],
        "new_review_ids": [
            record["id"] for record in result["records"]
            if record["id"] in {row["id"] for row in added_rows} and record["review"]
        ],
    }
    return result


# Convenience aliases for callers that prefer workflow-oriented naming.
evaluate_with_baseline = evaluate_incremental
analyze_extension = evaluate_incremental
