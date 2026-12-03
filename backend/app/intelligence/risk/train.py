"""Train and evaluate the risk model:  `python -m app.intelligence.risk.train`

1. Generate (or reuse) the synthetic cohort in `ml_synth.db`.
2. Turn every patient/date into a feature vector with **the same**
   `features.features_at` the live scorer uses, labelled by whether a
   warning-or-worse alert follows within the horizon.
3. Split **by patient and by time**: held-out patients, and for them only dates
   after a cut-off the training rows never reach. Nothing leaks either way.
4. Fit a logistic-regression baseline and LightGBM; evaluate both, plus two
   simple heuristics and the shipped rules scorer, on the held-out rows.
5. Write `artifacts/model-v1.txt` and `artifacts/model-card.json`.

Metrics: AUROC, Brier score with a reliability table, and **precision@k at the
admin team's capacity** -- the number that matters: if they can act on k
patients today, how many of those k really had an event?

Synthetic results show the method works and the system is built correctly. They
do not show that the model predicts real patients.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ...core.intelligence import (
    EVAL_CAPACITY_SHARE,
    RISK_HORIZON_DAYS,
    RISK_LONG_DAYS,
    RISK_MODEL_CARD_FILENAME,
    RISK_MODEL_FILENAME,
    RISK_MODEL_VERSION,
    SYNTH_DAYS,
    SYNTH_PATIENTS,
    SYNTH_SEED,
    TRAIN_SAMPLE_EVERY_DAYS,
    TRAIN_TEST_DAY_SHARE,
    TRAIN_TEST_PATIENT_SHARE,
)
from ...models import Patient
from . import rules, synth
from .features import FEATURE_NAMES, features_at, label_at, load_bundle
from .scorer import ARTIFACTS

LGB_PARAMS: dict[str, Any] = {
    "objective": "binary",
    "learning_rate": 0.05,
    "num_leaves": 15,
    "min_data_in_leaf": 60,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 1.0,
    "verbose": -1,
    "seed": SYNTH_SEED,
}
LGB_ROUNDS = 400
LGB_EARLY_STOP = 30


def build_rows(path: Path, *, days: int) -> list[dict[str, Any]]:
    """One row per (patient, scoring date): features, label, day index."""
    db = synth.make_session(path)
    start = synth.ANCHOR - timedelta(days=days)
    rows: list[dict[str, Any]] = []
    for patient in db.scalars(select(Patient).order_by(Patient.id)):
        bundle = load_bundle(db, patient)
        for day in range(RISK_LONG_DAYS, days - RISK_HORIZON_DAYS, TRAIN_SAMPLE_EVERY_DAYS):
            as_of = start + timedelta(days=day)
            rows.append(
                {
                    "patient": patient.id,
                    "day": day,
                    "x": features_at(bundle, as_of),
                    "y": label_at(bundle, as_of, RISK_HORIZON_DAYS),
                }
            )
    db.close()
    return rows


def split(rows: list[dict[str, Any]], *, days: int, seed: int):
    ids = sorted({r["patient"] for r in rows})
    rng = random.Random(seed)
    test_ids = set(rng.sample(ids, round(len(ids) * TRAIN_TEST_PATIENT_SHARE)))
    cut = round(days * (1 - TRAIN_TEST_DAY_SHARE))
    train = [r for r in rows if r["patient"] not in test_ids and r["day"] < cut]
    test = [r for r in rows if r["patient"] in test_ids and r["day"] >= cut]
    return train, test, sorted(test_ids), cut


def _matrix(rows: list[dict[str, Any]]):
    import numpy as np

    return (
        np.array([[r["x"][name] for name in FEATURE_NAMES] for r in rows], dtype=float),
        np.array([r["y"] for r in rows], dtype=int),
    )


def precision_at_capacity(rows: list[dict[str, Any]], scores: list[float]) -> dict[str, float]:
    """Per scoring date, take the top share of patients and count real events."""
    import math

    by_day: dict[int, list[tuple[float, int]]] = {}
    for row, s in zip(rows, scores):
        by_day.setdefault(row["day"], []).append((s, row["y"]))
    precisions, base = [], []
    for items in by_day.values():
        k = max(1, math.ceil(len(items) * EVAL_CAPACITY_SHARE))
        top = sorted(items, key=lambda it: -it[0])[:k]
        precisions.append(sum(y for _, y in top) / k)
        base.append(sum(y for _, y in items) / len(items))
    return {
        "precision_at_k": round(sum(precisions) / len(precisions), 4),
        "prevalence": round(sum(base) / len(base), 4),
        "k_share": EVAL_CAPACITY_SHARE,
    }


def reliability(y, p, bins: int = 10) -> list[dict[str, float]]:
    import numpy as np

    out = []
    edges = np.linspace(0, 1, bins + 1)
    for i in range(bins):
        mask = (p >= edges[i]) & ((p < edges[i + 1]) if i < bins - 1 else (p <= edges[i + 1]))
        if mask.sum():
            out.append(
                {
                    "bin": f"{edges[i]:.1f}-{edges[i + 1]:.1f}",
                    "n": int(mask.sum()),
                    "mean_predicted": round(float(p[mask].mean()), 4),
                    "observed_rate": round(float(y[mask].mean()), 4),
                }
            )
    return out


def evaluate(name: str, rows: list[dict[str, Any]], y, p) -> dict[str, Any]:
    import numpy as np
    from sklearn.metrics import brier_score_loss, roc_auc_score

    p = np.asarray(p, dtype=float)
    return {
        "name": name,
        "auroc": round(float(roc_auc_score(y, p)), 4),
        "brier": round(float(brier_score_loss(y, np.clip(p, 0, 1))), 4),
        **precision_at_capacity(rows, list(p)),
    }


def run(*, path: Path = synth.DEFAULT_PATH, regenerate: bool = False, patients: int = SYNTH_PATIENTS,
        days: int = SYNTH_DAYS, out_dir: Path = ARTIFACTS, seed: int = SYNTH_SEED) -> dict[str, Any]:
    import lightgbm as lgb
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    cohort = None
    if regenerate or not path.exists():
        cohort = synth.generate(path, patients=patients, days=days, seed=seed)
    rows = build_rows(path, days=days)
    train, test, test_ids, cut = split(rows, days=days, seed=seed)
    x_tr, y_tr = _matrix(train)
    x_te, y_te = _matrix(test)

    # Validation for early stopping is a patient-level slice of the *training*
    # rows, so the test patients are never seen while choosing the round count.
    train_ids = sorted({r["patient"] for r in train})
    val_ids = set(random.Random(seed + 1).sample(train_ids, round(len(train_ids) * 0.2)))
    fit_idx = [i for i, r in enumerate(train) if r["patient"] not in val_ids]
    val_idx = [i for i, r in enumerate(train) if r["patient"] in val_ids]

    booster = lgb.train(
        LGB_PARAMS,
        lgb.Dataset(x_tr[fit_idx], y_tr[fit_idx], feature_name=list(FEATURE_NAMES)),
        num_boost_round=LGB_ROUNDS,
        valid_sets=[lgb.Dataset(x_tr[val_idx], y_tr[val_idx], feature_name=list(FEATURE_NAMES))],
        callbacks=[lgb.early_stopping(LGB_EARLY_STOP, verbose=False)],
    )
    logreg = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000, C=0.5))
    logreg.fit(x_tr, y_tr)

    lgb_p = booster.predict(x_te, num_iteration=booster.best_iteration)
    lr_p = logreg.predict_proba(x_te)[:, 1]
    rules_p = np.array([rules.score(r["x"])[0] for r in test])
    recent = np.array([r["x"]["alerts_7"] for r in test], dtype=float)
    oor = np.array([r["x"]["out_of_range_share_7"] for r in test], dtype=float)

    results = [
        evaluate("LightGBM (shipped)", test, y_te, lgb_p),
        evaluate("Logistic regression", test, y_te, lr_p),
        evaluate("Rules scorer (rules-v1, the fallback)", test, y_te, rules_p),
        evaluate("Heuristic: alerts in last 7 days", test, y_te, recent / (recent.max() or 1.0)),
        evaluate("Heuristic: share of out-of-range readings, 7 days", test, y_te, oor),
    ]

    # The honest slice: patients with no warning-or-worse alert in the previous
    # 30 days. Here "she is already alerting" cannot be the answer, so a score
    # that does well is reading the *precursors*.
    fresh = [i for i, r in enumerate(test) if r["x"]["alerts_30"] == 0]
    fresh_rows = [test[i] for i in fresh]
    fresh_y = y_te[fresh]
    first_event: list[dict[str, Any]] = []
    if len(set(fresh_y)) == 2:
        for label, scores in (
            ("LightGBM (shipped)", np.asarray(lgb_p)[fresh]),
            ("Logistic regression", lr_p[fresh]),
            ("Rules scorer (rules-v1, the fallback)", rules_p[fresh]),
            ("Heuristic: share of out-of-range readings, 7 days", oor[fresh]),
        ):
            first_event.append(evaluate(label, fresh_rows, fresh_y, scores))

    out_dir.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(out_dir / RISK_MODEL_FILENAME), num_iteration=booster.best_iteration)
    gain = booster.feature_importance(importance_type="gain")
    importance = sorted(zip(FEATURE_NAMES, gain), key=lambda kv: -kv[1])
    card = {
        "model_version": RISK_MODEL_VERSION,
        "trained_on": datetime.now().strftime("%Y-%m-%d"),
        "question": f"Will this patient raise a warning-or-worse alert in the next {RISK_HORIZON_DAYS} days?",
        "data": {
            "kind": "SYNTHETIC. Generated by app.intelligence.risk.synth; no real patient is in it.",
            "cohort": cohort,
            "patients": len({r["patient"] for r in rows}),
            "scoring_dates_per_patient_step_days": TRAIN_SAMPLE_EVERY_DAYS,
            "rows_train": len(train),
            "rows_test": len(test),
            "positive_rate_train": round(float(y_tr.mean()), 4),
            "positive_rate_test": round(float(y_te.mean()), 4),
            "seed": seed,
        },
        "split": {
            "method": "held-out patients AND later dates only: no patient and no day is in both sets",
            "test_patients": test_ids,
            "test_from_day": cut,
        },
        "features": list(FEATURE_NAMES),
        "feature_notes": (
            "Safety Score is not computed in the synthetic cohort, so that column is -1 in training and the "
            "model has learned nothing about it; the rules scorer does use it."
        ),
        "best_iteration": booster.best_iteration,
        "results": results,
        "first_event_results": first_event,
        "first_event_note": (
            "Held-out rows where the patient had no warning-or-worse alert in the previous 30 days: "
            "the question is then whether the earlier readings and doses warned of the first event."
        ),
        "first_event_rows": len(fresh),
        "reliability_lightgbm": reliability(y_te, np.asarray(lgb_p)),
        "top_features_by_gain": [{"feature": n, "gain": round(float(g), 1)} for n, g in importance[:12]],
        "honesty": (
            "These results are on synthetic data. They show the method works and the system is built "
            "correctly, not that it predicts real patients. Real validation needs real, consented data."
        ),
    }
    (out_dir / RISK_MODEL_CARD_FILENAME).write_text(json.dumps(card, indent=2), encoding="utf-8")
    return card


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the deterioration-risk model on synthetic data")
    parser.add_argument("--regenerate", action="store_true", help="rebuild ml_synth.db first")
    parser.add_argument("--patients", type=int, default=SYNTH_PATIENTS)
    parser.add_argument("--days", type=int, default=SYNTH_DAYS)
    parser.add_argument("--out", type=Path, default=ARTIFACTS)
    args = parser.parse_args()
    card = run(regenerate=args.regenerate, patients=args.patients, days=args.days, out_dir=args.out)
    print(json.dumps({"results": card["results"], "data": card["data"]}, indent=2))


if __name__ == "__main__":
    main()
