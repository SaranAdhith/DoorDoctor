"""Phase 12, Stage 4 -- deterioration risk.

What has to be true:

- features never read the future (one function serves training and scoring);
- tiers are set by capacity, with a probability floor;
- no model file -> the rules scorer, stamped `rules-v1`;
- admins only; a nurse sees the tier and nothing else; erasure covers scores.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.config import settings
from app.intelligence.risk import explain, features, rules, scorer, service, tiers
from app.models import AlertSeverity, Patient, RiskScore, RiskTier, Vital
from app.services import alert_service, privacy_service


@pytest.fixture(autouse=True)
def fresh_model_cache():
    scorer.reset()
    yield
    scorer.reset()


@pytest.fixture
def patient(db) -> Patient:
    return db.scalars(select(Patient).order_by(Patient.id)).first()


def _vector(**overrides) -> dict[str, float]:
    base = {name: 0.0 for name in features.FEATURE_NAMES}
    base.update(adherence_7=1.0, adherence_30=1.0, days_since_alert=90.0, days_since_visit=90.0,
                mood_screen=-1.0, safety_score=-1.0)
    base.update(overrides)
    return base


def test_features_ignore_the_future(db, patient):
    moment = datetime.now()
    before = features.features_at(features.load_bundle(db, patient), moment)
    db.add(
        Vital(patient_id=patient.id, systolic_bp=200, diastolic_bp=120, heart_rate=130,
              blood_glucose=400, spo2=80, temperature=100, weight=60,
              recorded_at=moment + timedelta(hours=1))
    )
    alert_service.create_alert(
        db, patient=patient, alert_type="x", severity=AlertSeverity.CRITICAL, title="t",
        message="m", notify=False, as_of=moment + timedelta(hours=2),
    )
    db.commit()
    after = features.features_at(features.load_bundle(db, patient), moment)
    assert before == after


def test_label_looks_only_forward(db, patient):
    moment = datetime.now()
    alert_service.create_alert(
        db, patient=patient, alert_type="x", severity=AlertSeverity.WARNING, title="t",
        message="m", notify=False, as_of=moment + timedelta(days=2),
    )
    db.commit()
    bundle = features.load_bundle(db, patient)
    assert features.label_at(bundle, moment, 7) == 1
    assert features.label_at(bundle, moment, 1) == 0
    assert features.label_at(bundle, moment + timedelta(days=3), 7) == 0


def test_info_alerts_are_not_events(db, patient):
    moment = datetime.now()
    alert_service.create_alert(
        db, patient=patient, alert_type="x", severity=AlertSeverity.INFO, title="t",
        message="m", notify=False, as_of=moment + timedelta(days=1),
    )
    db.commit()
    assert features.label_at(features.load_bundle(db, patient), moment, 7) == 0


def test_vector_has_exactly_the_declared_columns(db, patient):
    vector = features.features_at(features.load_bundle(db, patient), datetime.now())
    assert tuple(vector) == features.FEATURE_NAMES


def test_tiers_are_by_capacity_with_a_floor():
    probs = {i: 0.5 - i * 0.004 for i in range(1, 51)}  # 50 patients, all above both floors
    result = tiers.assign(probs)
    assert sum(t == RiskTier.HIGH for t in result.values()) == 5
    assert sum(t == RiskTier.MEDIUM for t in result.values()) == 10
    assert result[1] == RiskTier.HIGH


def test_a_healthy_population_has_no_high_tier():
    assert set(tiers.assign({i: 0.02 for i in range(1, 30)}).values()) == {RiskTier.LOW}


def test_at_least_one_high_for_a_tiny_population():
    assert tiers.assign({1: 0.6, 2: 0.01})[1] == RiskTier.HIGH


def test_rules_scorer_rises_with_trouble_and_explains_it():
    calm, _ = rules.score(_vector())
    troubled_vec = _vector(out_of_range_share_7=0.8, alerts_7=2.0, adherence_change=-0.4)
    troubled, contributions = rules.score(troubled_vec)
    assert troubled > calm
    factors = explain.top_factors(contributions, troubled_vec)
    assert factors and all(f["contribution"] > 0 for f in factors)
    assert "outside the watched range" in factors[0]["text"]


def test_no_model_file_falls_back_to_rules(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "risk_model_path", str(tmp_path / "missing.txt"))
    scorer.reset()
    assert scorer.active_version() == "rules-v1"
    assert scorer.score(_vector()).model_version == "rules-v1"


def test_corrupt_model_file_falls_back_to_rules(monkeypatch, tmp_path):
    bad = tmp_path / "model.txt"
    bad.write_text("not a model")
    monkeypatch.setattr(settings, "risk_model_path", str(bad))
    scorer.reset()
    assert scorer.score(_vector()).model_version == "rules-v1"


def test_the_committed_model_loads_and_scores():
    result = scorer.score(_vector(out_of_range_share_30=0.7, alerts_30=3.0, days_since_alert=1.0))
    assert result.model_version == "lgbm-v1"
    assert 0.0 <= result.probability <= 1.0


def test_recompute_writes_one_row_per_active_patient(db):
    rows = service.recompute(db)
    db.commit()
    active = db.scalars(select(Patient).where(Patient.status == "active")).all()
    assert len(rows) == len(active)
    assert {r.patient_id for r in rows} == {p.id for p in active}
    assert all(r.horizon_days == 7 and 0 <= r.probability <= 1 for r in rows)


def test_admin_endpoints(client, admin_headers, db):
    assert client.post("/api/v1/admin/risk/recompute", headers=admin_headers).status_code == 200
    listing = client.get("/api/v1/admin/risk", headers=admin_headers).json()
    assert listing["items"]
    probs = [i["probability"] for i in listing["items"]]
    assert probs == sorted(probs, reverse=True)
    pid = listing["items"][0]["patient_id"]
    one = client.get(f"/api/v1/admin/risk/patients/{pid}", headers=admin_headers).json()
    assert one["latest"]["patient_id"] == pid and one["history"]
    card = client.get("/api/v1/admin/risk/model", headers=admin_headers).json()
    assert card["trained_model_loaded"] is True
    assert card["card"]["honesty"]


@pytest.mark.parametrize("path", ["/admin/risk", "/admin/risk/model"])
def test_only_admins_read_risk(client, family_headers, nurse_headers, path):
    assert client.get(f"/api/v1{path}", headers=family_headers).status_code == 403
    assert client.get(f"/api/v1{path}", headers=nurse_headers).status_code == 403
    assert client.post("/api/v1/admin/risk/recompute", headers=nurse_headers).status_code == 403
    assert client.get(f"/api/v1{path}").status_code == 401


def test_nurse_brief_carries_only_the_tier(client, admin_headers, nurse_headers, scheduled_visit_id):
    client.post("/api/v1/admin/risk/recompute", headers=admin_headers)
    body = client.get(f"/api/v1/visits/{scheduled_visit_id}/ai-brief", headers=nurse_headers).json()
    assert body["risk_tier"] in {"low", "medium", "high"}
    assert "probability" not in str(body) and "risk_score" not in body


def test_erasing_a_patient_removes_their_scores(db, patient):
    service.recompute(db)
    db.commit()
    assert db.scalars(select(RiskScore).where(RiskScore.patient_id == patient.id)).first()
    assert privacy_service.REGISTRY_BY_KEY["risk"].erase(db, patient.id) >= 1
    db.commit()
    assert db.scalars(select(RiskScore).where(RiskScore.patient_id == patient.id)).first() is None


def test_synthetic_generator_is_reproducible_and_trains(tmp_path):
    from app.intelligence.risk import synth, train

    a = synth.generate(tmp_path / "a.db", patients=12, days=80, seed=3)
    b = synth.generate(tmp_path / "b.db", patients=12, days=80, seed=3)
    assert (a["vitals"], a["alerts"], a["doses"]) == (b["vitals"], b["alerts"], b["doses"])
    rows = train.build_rows(tmp_path / "a.db", days=80)
    assert rows and {"x", "y", "patient", "day"} <= set(rows[0])
    tr, te, test_ids, cut = train.split(rows, days=80, seed=3)
    assert not {r["patient"] for r in tr} & set(test_ids)
    assert all(r["day"] >= cut for r in te) and all(r["day"] < cut for r in tr)


def test_model_with_windows_line_endings_still_loads(monkeypatch, tmp_path):
    """A Windows checkout with core.autocrlf rewrites the model file to CRLF.
    LightGBM's parser aborts the whole process on that, so the scorer must
    normalise line endings itself rather than hand LightGBM the path."""
    crlf = tmp_path / "model-v1.txt"
    crlf.write_bytes(scorer.model_path().read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    monkeypatch.setattr(settings, "risk_model_path", str(crlf))
    scorer.reset()
    assert scorer.score(_vector()).model_version == "lgbm-v1"
