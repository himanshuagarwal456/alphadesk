"""Batch 2 versioned risk models: storage, the activation gate and on-demand
builds (ensure_risk_model), plus the Batch 1 active-model fix.

Fixture prices only; no test here touches the network.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("alembic.config")

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, select

from tradingagents.dataflows import stockstats_utils
from tradingagents.factor_intelligence import prices, risk_model as risk_models
from tradingagents.factor_intelligence.catalog import (
    MODEL_NAME,
    MODEL_VERSION,
    NEUTRALIZE,
    active_model_version,
)
from tradingagents.factor_intelligence.factor_returns import FIXED_EXPOSURES_DISCLOSURE
from tradingagents.factor_intelligence.schemas import FactorModelVersion, ModelStatus
from tradingagents.factor_intelligence.service import (
    FactorIntelligenceService,
    RiskModelValidationError,
)
from tradingagents.factor_intelligence.universe import ESTIMATION_UNIVERSE
from tradingagents.factor_intelligence.validation import (
    DEFAULT_THRESHOLDS,
    ValidationCheck,
    ValidationReport,
)
from tradingagents.persistence.models import (
    FactorCovarianceRow,
    FactorModelVersionRow,
    FactorReturnRow,
    SecurityResidualRow,
    SecuritySpecificRiskRow,
)
from tradingagents.persistence.repositories.factor_intelligence import (
    FactorIntelligenceRepository,
)
from tradingagents.persistence.session import SessionFactory, create_engine_from_url

REPO_ROOT = Path(__file__).resolve().parents[1]
DAY_1 = "2026-11-26"
DAY_2 = "2026-11-27"
RISK_TABLES = {
    "factor_returns",
    "factor_covariances",
    "security_specific_risks",
    "security_residuals",
    "factor_model_validation_reports",
}

pytestmark = pytest.mark.server


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"test tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)


@pytest.fixture
def db(tmp_path: Path) -> SessionFactory:
    factory = SessionFactory(create_engine_from_url(f"sqlite:///{tmp_path / 'risk.db'}"))
    factory.create_all()
    return factory


@pytest.fixture
def estimate_calls(monkeypatch) -> list[str]:
    """Counts risk-model estimations (the service calls this module function)."""
    calls: list[str] = []
    real = risk_models.estimate_risk_model

    def counting(history, *, as_of):
        calls.append(as_of)
        return real(history, as_of=as_of)

    monkeypatch.setattr(risk_models, "estimate_risk_model", counting)
    return calls


def _service(session) -> FactorIntelligenceService:
    return FactorIntelligenceService(session, workspace_id="ws_risk")


def _failing_report(*_args, **_kwargs) -> ValidationReport:
    return ValidationReport(
        (
            ValidationCheck("covariance", "covariance.condition_number", math.inf, 1e6, "<=",
                            False, "forced failure"),
            ValidationCheck("regression", "regression.mean_r_squared", math.nan, None,
                            "reported", True),
        )
    )


# --------------------------------------------------------------------------
# Migration


def test_migration_adds_the_risk_tables_on_a_copy_of_the_db(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "copy.db"
    shutil.copy(REPO_ROOT / "alphadesk.db", db_path)
    url = f"sqlite:///{db_path}"
    monkeypatch.setenv("ALPHADESK_DATABASE_URL", url)
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)

    assert ScriptDirectory.from_config(cfg).get_heads() == ["20261201_0008"]
    revision = ScriptDirectory.from_config(cfg).get_revision("20261201_0008")
    assert revision.down_revision == "20260721_0007"

    command.upgrade(cfg, "head")
    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    assert tables >= RISK_TABLES
    for table in RISK_TABLES - {"factor_model_validation_reports"}:
        columns = {c["name"] for c in inspect(engine).get_columns(table)}
        assert "model_version_id" in columns, table
    fr_cols = {c["name"] for c in inspect(engine).get_columns("factor_returns")}
    assert {"r_squared", "condition_number", "observation_count", "standard_errors",
            "t_statistics", "clipped_count", "skipped"} <= fr_cols

    command.downgrade(cfg, "-1")
    tables = set(inspect(engine).get_table_names())
    assert not (RISK_TABLES & tables)
    assert "factor_model_versions" in tables
    command.upgrade(cfg, "head")
    assert set(inspect(engine).get_table_names()) >= RISK_TABLES
    engine.dispose()


# --------------------------------------------------------------------------
# The version and its parameters


def test_risk_version_records_its_parameters() -> None:
    version = risk_models.new_risk_model_version(DAY_2, "fixture")
    assert version.name == "alphadesk-us-equity-risk-v1"
    assert version.methodology_version == "factor-intelligence-batch2"
    assert version.status == ModelStatus.BUILDING
    p = version.estimation_parameters
    assert p["history_length_days"] == 504
    assert p["covariance_half_life_days"] == 90
    assert p["specific_half_life_days"] == 180
    assert p["covariance_shrinkage"] == 0.1
    assert p["covariance_shrinkage_target"] == "equal-weighted window covariance"
    assert p["specific_min_observations"] == 60
    assert p["min_names_per_day"] == 40
    assert p["return_clip_mads"] == 5
    assert p["regression_weights"] == "sqrt_market_cap"
    assert p["annualization"] == 252
    assert p["validation_thresholds"] == DEFAULT_THRESHOLDS.as_dict()
    assert p["reconciliation_tolerance"] == 1e-6
    assert p["universe"] == list(ESTIMATION_UNIVERSE)
    assert p["price_source"] == "fixture"
    assert p["illustrative"] is True
    assert p["fixed_fundamentals_disclosure"] == FIXED_EXPOSURES_DISCLOSURE
    assert p["exposure_neutralize"] == {"LIQUIDITY": "SIZE"} == NEUTRALIZE
    assert p["backtest_band"] == [0.85, 1.15]
    assert p["backtest_books"] == [
        "cap_weighted_universe",
        "equal_weighted_universe",
        "top_10_equal_weighted",
    ]
    live = risk_models.new_risk_model_version(DAY_2, "live").estimation_parameters
    assert live["price_source"] == "live" and live["illustrative"] is False
    json.dumps(p, allow_nan=False)


def test_version_id_comes_from_name_methodology_date_source_and_parameters(
    monkeypatch,
) -> None:
    vid = risk_models.risk_model_version_id(DAY_2, "fixture")
    assert vid == risk_models.new_risk_model_version(DAY_2, "fixture").id
    assert vid == risk_models.risk_model_version_id(DAY_2, "fixture")
    assert vid != risk_models.risk_model_version_id(DAY_1, "fixture")
    assert vid != risk_models.risk_model_version_id(DAY_2, "live")
    assert vid != active_model_version(as_of=DAY_2).id
    # Any parameter change names a new version.
    real = risk_models.risk_model_parameters

    def tweaked(price_source, **kw):
        return {**real(price_source, **kw), "covariance_half_life_days": 60.0}

    monkeypatch.setattr(risk_models, "risk_model_parameters", tweaked)
    assert risk_models.risk_model_version_id(DAY_2, "fixture") != vid


def test_the_exposure_neutralization_is_part_of_the_risk_version_id(monkeypatch) -> None:
    vid = risk_models.risk_model_version_id(DAY_2, "fixture")
    real = risk_models.risk_model_parameters

    def before_neutralization(price_source, **kw):
        params = real(price_source, **kw)
        del params["exposure_neutralize"]
        return params

    monkeypatch.setattr(risk_models, "risk_model_parameters", before_neutralization)
    assert risk_models.risk_model_version_id(DAY_2, "fixture") != vid


def test_make_psd_clips_negative_eigenvalues() -> None:
    good = np.array([[0.04, 0.01], [0.01, 0.09]])
    same, info = risk_models.make_psd(good)
    assert not info.repaired and np.allclose(same, good, rtol=0, atol=0)
    bad = np.array([[0.04, 0.05], [0.05, 0.04]])  # eigenvalues 0.09 and -0.01
    fixed, info = risk_models.make_psd(bad)
    assert info.repaired and info.clipped_eigenvalues == 1
    assert info.min_eigenvalue_before == pytest.approx(-0.01)
    assert np.allclose(fixed, fixed.T, rtol=0, atol=0)
    assert np.linalg.eigvalsh(fixed).min() >= -1e-15
    w = np.array([1.0, -1.0])  # the direction that went negative
    assert w @ fixed @ w >= -1e-15


# --------------------------------------------------------------------------
# Insert-only storage and status moves


def test_saving_is_insert_only(db: SessionFactory) -> None:
    first = risk_models.new_risk_model_version(DAY_2, "fixture")
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        stored, inserted = repo.insert_model(first)
        assert inserted and stored.status == ModelStatus.BUILDING
    changed = first.model_copy(update={"data_cutoff": "1999-01-01", "status": ModelStatus.ACTIVE})
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        stored, inserted = repo.insert_model(changed)
        assert not inserted
        assert stored.data_cutoff == first.data_cutoff
        assert stored.status == ModelStatus.BUILDING
        assert repo.save_model(changed).data_cutoff == first.data_cutoff
    with db.session_scope() as session:
        rows = session.scalars(select(FactorModelVersionRow)).all()
        assert len(rows) == 1
        assert rows[0].payload["data_cutoff"] == first.data_cutoff
        assert rows[0].status == "building"


def test_a_concurrent_second_insert_reuses_the_first(db: SessionFactory) -> None:
    version = risk_models.new_risk_model_version(DAY_2, "fixture")
    late = version.model_copy(update={"data_cutoff": "1999-01-01"})
    with db.session_scope() as session_b:
        repo_b = FactorIntelligenceRepository(session_b)
        # B looks first and sees nothing...
        assert repo_b.get_model(version.id) is None
        # ...then A inserts and commits before B inserts.
        with db.session_scope() as session_a:
            FactorIntelligenceRepository(session_a).insert_model(version)
        real_lookup = repo_b._model_row
        lookups: list[str] = []

        def stale_then_real(vid):
            lookups.append(vid)
            return None if len(lookups) == 1 else real_lookup(vid)  # pre-check misses A

        repo_b._model_row = stale_then_real
        stored, inserted = repo_b.insert_model(late)
        assert len(lookups) == 2  # the pre-check, then the read after the insert
        assert not inserted
        assert stored.data_cutoff == version.data_cutoff
    with db.session_scope() as session:
        rows = session.scalars(select(FactorModelVersionRow)).all()
        assert len(rows) == 1 and rows[0].payload["data_cutoff"] == version.data_cutoff


def test_status_moves_only_forward(db: SessionFactory) -> None:
    version = risk_models.new_risk_model_version(DAY_2, "fixture")
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        repo.insert_model(version)
        with pytest.raises(ValueError, match="cannot move"):
            repo.set_model_status(version.id, ModelStatus.BUILDING, ModelStatus.ACTIVE)
        # The activation gate: no passing report, no activation.
        repo.set_model_status(version.id, ModelStatus.BUILDING, ModelStatus.VALIDATING)
        with pytest.raises(ValueError, match="no passing validation report"):
            repo.activate_model(version.id)
        repo.save_validation_report(version.id, _failing_report().to_json_dict())
        with pytest.raises(ValueError, match="no passing validation report"):
            repo.activate_model(version.id)
        with pytest.raises(ValueError, match="already has a validation report"):
            repo.save_validation_report(version.id, {"pass": True, "failed": [], "checks": []})
        failed = repo.set_model_status(version.id, ModelStatus.VALIDATING, ModelStatus.FAILED)
        assert failed.status == ModelStatus.FAILED
        with pytest.raises(ValueError, match="cannot move"):
            repo.set_model_status(version.id, ModelStatus.FAILED, ModelStatus.ACTIVE)
        # A compare-and-set from a status the version is not in is refused.
        with pytest.raises(ValueError, match="is failed"):
            repo.set_model_status(version.id, ModelStatus.VALIDATING, ModelStatus.ACTIVE)
        assert repo.get_active_model(risk_models.RISK_MODEL_NAME) is None
        assert repo.get_validation_report(version.id)["pass"] is False


# --------------------------------------------------------------------------
# ensure_risk_model


def test_ensure_risk_model_builds_validates_and_activates(
    db: SessionFactory, estimate_calls
) -> None:
    with db.session_scope() as session:
        model = _service(session).ensure_risk_model(DAY_2)
    assert estimate_calls == [DAY_2]
    assert model.status == ModelStatus.ACTIVE
    assert model.id == risk_models.risk_model_version_id(DAY_2, "fixture")
    assert model.effective_date == DAY_2 and model.data_cutoff == DAY_2

    with db.session_scope() as session:
        svc = _service(session)
        assert svc.get_active_risk_model().id == model.id
        stored = svc.load_risk_model(model.id)
        assert stored.validation_report["pass"] is True
        assert stored.price_source == "fixture" and stored.illustrative
        assert stored.factor_returns.shape == (504, len(model.factor_definitions))
        assert stored.factor_returns["SECTOR_OTHER"].isna().all()
        assert stored.diagnostics["r_squared"].notna().all()
        assert stored.covariance.shape == (19, 19)
        assert "SECTOR_OTHER" not in stored.covariance.index
        C = stored.covariance.to_numpy()
        assert np.allclose(C, C.T, rtol=0, atol=0)
        assert np.linalg.eigvalsh(C).min() > 0
        assert stored.covariance_record["psd_repair"]["repaired"] is False
        assert len(stored.specific_risk) == len(ESTIMATION_UNIVERSE)
        assert (stored.specific_risk["status"] == "estimated").all()
        residuals = svc.risk_model_residuals(model.id)
        assert residuals.shape == (504, len(ESTIMATION_UNIVERSE))

        # The stored numbers are the estimate's.
        history = prices.load_price_history(as_of=DAY_2, source="fixture")
        est = risk_models.estimate_risk_model(history, as_of=DAY_2)
        assert np.allclose(C, est.covariance_matrix, rtol=1e-12, atol=0)
        assert np.allclose(
            stored.factor_returns.to_numpy(), est.factor_returns.factor_returns,
            rtol=1e-12, atol=0, equal_nan=True,
        )
        assert np.allclose(
            residuals.to_numpy(), est.factor_returns.residuals, rtol=1e-12, atol=0, equal_nan=True
        )

        # Every table is keyed by the version id.
        for row_type in (FactorReturnRow, FactorCovarianceRow, SecuritySpecificRiskRow,
                         SecurityResidualRow):
            ids = set(session.scalars(select(row_type.model_version_id)))
            assert ids == {model.id}, row_type.__tablename__


def test_a_second_call_on_the_same_date_does_no_estimation(
    db: SessionFactory, estimate_calls, monkeypatch
) -> None:
    with db.session_scope() as session:
        first = _service(session).ensure_risk_model(DAY_2)
    loads: list[str] = []
    real_load = prices.load_price_history
    monkeypatch.setattr(
        prices, "load_price_history", lambda *a, **k: loads.append("x") or real_load(*a, **k)
    )
    with db.session_scope() as session:
        again = _service(session).ensure_risk_model(DAY_2)
    with db.session_scope() as session:
        third = _service(session).ensure_risk_model(DAY_2, source="fixture")
    assert estimate_calls == [DAY_2]
    assert loads == []
    assert again.id == first.id == third.id
    assert again.status == ModelStatus.ACTIVE
    with db.session_scope() as session:
        assert len(session.scalars(select(FactorModelVersionRow)).all()) == 1


def test_a_new_date_activates_and_archives_the_previous_risk_version_only(
    db: SessionFactory, estimate_calls
) -> None:
    with db.session_scope() as session:
        svc = _service(session)
        batch1 = svc.ensure_catalog(as_of=DAY_1)
        first = svc.ensure_risk_model(DAY_1)
    with db.session_scope() as session:
        second = _service(session).ensure_risk_model(DAY_2)
    assert estimate_calls == [DAY_1, DAY_2]
    assert second.id != first.id
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        assert repo.get_model(first.id).status == ModelStatus.ARCHIVED
        assert repo.get_model(second.id).status == ModelStatus.ACTIVE
        assert repo.get_active_model(risk_models.RISK_MODEL_NAME).id == second.id
        # Batch 1's model is untouched.
        assert repo.get_model(batch1.id).status == ModelStatus.ACTIVE
        assert repo.get_active_model(MODEL_NAME).id == batch1.id
    # The archived (validated) version is still the one for its date.
    with db.session_scope() as session:
        again = _service(session).ensure_risk_model(DAY_1)
    assert again.id == first.id and again.status == ModelStatus.ARCHIVED
    assert estimate_calls == [DAY_1, DAY_2]


def test_each_version_stores_its_backtest_with_its_validation_report(db: SessionFactory) -> None:
    with db.session_scope() as session:
        model = _service(session).ensure_risk_model(DAY_2)
    with db.session_scope() as session:
        report = FactorIntelligenceRepository(session).get_validation_report(model.id)
    json.dumps(report, allow_nan=False)
    # ``pass`` is the §23 verdict; the backtest sits beside the checks.
    assert report["pass"] is True
    assert {c["name"] for c in report["checks"]} >= {"covariance.min_eigenvalue"}
    backtest = report["backtest"]
    assert backtest["informational"] is True
    assert backtest["band"] == [0.85, 1.15]
    assert backtest["half_life_days"] == 90
    assert backtest["error"] is None
    books = {b["book"]: b for b in backtest["books"]}
    assert list(books) == [
        "cap_weighted_universe",
        "equal_weighted_universe",
        "top_10_equal_weighted",
    ]
    assert books["cap_weighted_universe"]["names"] == len(ESTIMATION_UNIVERSE)
    assert books["equal_weighted_universe"]["names"] == len(ESTIMATION_UNIVERSE)
    assert books["top_10_equal_weighted"]["names"] == 10
    for b in books.values():
        assert b["days_used"] == 504
        assert b["pass"] is (0.85 <= b["ratio"] <= 1.15)
        assert b["realized_volatility_ewma"] > 0 and b["realized_volatility_full"] > 0
    # On the fixture prices the model is planted from, every book passes.
    assert backtest["pass"] is True


def test_a_forced_backtest_miss_still_activates(
    db: SessionFactory, monkeypatch
) -> None:
    with db.session_scope() as session:
        earlier = _service(session).ensure_risk_model(DAY_1)
    real = risk_models.backtest_report

    def unreachable_band(**kwargs):
        return real(**kwargs, band=(5.0, 6.0))

    monkeypatch.setattr(risk_models, "backtest_report", unreachable_band)
    with db.session_scope() as session:
        model = _service(session).ensure_risk_model(DAY_2)
    assert model.status == ModelStatus.ACTIVE
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        report = repo.get_validation_report(model.id)
        assert report["pass"] is True
        assert report["backtest"]["pass"] is False
        assert all(b["pass"] is False for b in report["backtest"]["books"])
        assert repo.get_active_model(risk_models.RISK_MODEL_NAME).id == model.id
        assert repo.get_model(earlier.id).status == ModelStatus.ARCHIVED


def test_a_backtest_that_raises_still_activates(db: SessionFactory, monkeypatch) -> None:
    def broken(**_kwargs):
        raise FloatingPointError("regime change")

    monkeypatch.setattr(risk_models, "backtest_report", broken)
    with db.session_scope() as session:
        model = _service(session).ensure_risk_model(DAY_2)
    assert model.status == ModelStatus.ACTIVE
    with db.session_scope() as session:
        report = FactorIntelligenceRepository(session).get_validation_report(model.id)
    assert report["pass"] is True
    assert report["backtest"]["pass"] is False
    assert report["backtest"]["books"] == []
    assert report["backtest"]["error"] == "FloatingPointError: regime change"


def test_a_forced_validation_failure_leaves_the_previous_version_active(
    db: SessionFactory, estimate_calls, monkeypatch
) -> None:
    with db.session_scope() as session:
        good = _service(session).ensure_risk_model(DAY_1)
    monkeypatch.setattr(risk_models, "validate_estimate", _failing_report)
    with db.session_scope() as session, pytest.raises(RiskModelValidationError) as caught:
        _service(session).ensure_risk_model(DAY_2)
    err = caught.value
    assert err.version.status == ModelStatus.FAILED
    assert err.active is not None and err.active.id == good.id
    assert err.report["failed"] == ["covariance.condition_number"]

    failed_id = risk_models.risk_model_version_id(DAY_2, "fixture")
    with db.session_scope() as session:
        svc = _service(session)
        repo = FactorIntelligenceRepository(session)
        assert svc.get_active_risk_model().id == good.id
        assert repo.get_model(good.id).status == ModelStatus.ACTIVE
        assert repo.get_model(failed_id).status == ModelStatus.FAILED
        # The FAILED version keeps its report, stored as strict JSON.
        report = repo.get_validation_report(failed_id)
        assert report["pass"] is False
        checks = {c["name"]: c for c in report["checks"]}
        assert checks["covariance.condition_number"]["value"] is None  # was inf
        assert checks["regression.mean_r_squared"]["value"] is None  # was NaN
        json.dumps(report, allow_nan=False)
        assert repo.get_active_model(risk_models.RISK_MODEL_NAME).id != failed_id

    # Asking again re-raises from the stored report: no re-estimation, and the
    # FAILED version is never returned.
    monkeypatch.undo()
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")
    with db.session_scope() as session, pytest.raises(RiskModelValidationError) as again:
        _service(session).ensure_risk_model(DAY_2)
    assert again.value.version.id == failed_id
    assert again.value.report == report
    assert estimate_calls == [DAY_1, DAY_2]


def test_an_estimation_error_fails_the_version_with_a_report(
    db: SessionFactory, monkeypatch
) -> None:
    def broken(history, *, as_of):
        raise ValueError("no factor has a return in the window")

    monkeypatch.setattr(risk_models, "estimate_risk_model", broken)
    with db.session_scope() as session, pytest.raises(RiskModelValidationError) as caught:
        _service(session).ensure_risk_model(DAY_2)
    assert caught.value.active is None
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        vid = risk_models.risk_model_version_id(DAY_2, "fixture")
        assert repo.get_model(vid).status == ModelStatus.FAILED
        report = repo.get_validation_report(vid)
        assert report["failed"] == ["estimation.completed"]
        assert "no factor has a return" in report["checks"][0]["detail"]
        assert repo.get_factor_covariance(vid) is None


def test_auto_falls_back_to_fixture_once_and_then_reuses_it(
    db: SessionFactory, estimate_calls, monkeypatch
) -> None:
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "auto")
    fetches: list[str] = []

    def offline(symbol, curr_date):
        fetches.append(symbol)
        raise ConnectionError("offline")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", offline)
    with db.session_scope() as session:
        model = _service(session).ensure_risk_model(DAY_2)
    assert model.estimation_parameters["price_source"] == "fixture"
    assert model.estimation_parameters["illustrative"] is True
    assert fetches
    fetches.clear()
    with db.session_scope() as session:
        again = _service(session).ensure_risk_model(DAY_2)
    assert again.id == model.id
    assert fetches == [] and estimate_calls == [DAY_2]


# --------------------------------------------------------------------------
# Batch 1 keeps its model


def test_batch1_lookup_and_catalog_are_scoped_by_name(db: SessionFactory) -> None:
    with db.session_scope() as session:
        batch1 = _service(session).ensure_catalog(as_of=DAY_1)
    with db.session_scope() as session:
        risk = _service(session).ensure_risk_model(DAY_2)
    with db.session_scope() as session:
        svc = _service(session)
        repo = FactorIntelligenceRepository(session)
        # The risk version is the newest active row, yet Batch 1 keeps its model.
        assert repo.get_active_model(MODEL_NAME).id == batch1.id
        assert svc.ensure_catalog(as_of=DAY_2).id == batch1.id
        assert repo.get_active_model(risk_models.RISK_MODEL_NAME).id == risk.id
        assert {m.id for m in svc.list_models()} == {batch1.id, risk.id}
        assert len(session.scalars(select(FactorModelVersionRow)).all()) == 2


def _batch1_1_0_0(as_of: str) -> FactorModelVersion:
    """The Batch 1 model as stored before 1.1.0: no neutralization."""
    current = active_model_version(as_of=as_of)
    params = {k: v for k, v in current.estimation_parameters.items() if k != "neutralize"}
    return FactorModelVersion(
        name=MODEL_NAME,
        version="1.0.0",
        universe=current.universe,
        effective_date=as_of,
        methodology_version=current.methodology_version,
        data_cutoff=as_of,
        factor_definitions=current.factor_definitions,
        estimation_parameters=params,
        status=ModelStatus.ACTIVE,
    )


def test_ensure_catalog_activates_1_1_0_over_a_stored_1_0_0_and_archives_it(
    db: SessionFactory,
) -> None:
    with db.session_scope() as session:
        old = FactorIntelligenceRepository(session).save_model(_batch1_1_0_0(DAY_1))
    assert old.status == ModelStatus.ACTIVE and old.version == "1.0.0"

    with db.session_scope() as session:
        current = _service(session).ensure_catalog(as_of=DAY_2)
    assert current.id != old.id
    assert current.version == MODEL_VERSION == "1.1.0"
    assert current.estimation_parameters["neutralize"] == {"LIQUIDITY": "SIZE"}
    assert current.status == ModelStatus.ACTIVE
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        # Neither is deleted; the old one is archived.
        assert repo.get_model(old.id).status == ModelStatus.ARCHIVED
        assert repo.get_model(current.id).status == ModelStatus.ACTIVE
        assert repo.get_active_model(MODEL_NAME).id == current.id
        assert {m.id for m in repo.list_models(MODEL_NAME)} == {old.id, current.id}

    # Once current, it is kept: another date or call makes nothing new.
    with db.session_scope() as session:
        svc = _service(session)
        assert svc.ensure_catalog(as_of="2026-11-30").id == current.id
        assert svc.ensure_catalog().id == current.id
        assert len(FactorIntelligenceRepository(session).list_models(MODEL_NAME)) == 2


def test_ensure_catalog_skips_an_old_model_another_request_already_archived(
    db: SessionFactory, monkeypatch
) -> None:
    """Two first requests both see 1.0.0 active: the one that archives it
    second finds it already archived and goes on, instead of failing."""
    with db.session_scope() as session:
        old = FactorIntelligenceRepository(session).save_model(_batch1_1_0_0(DAY_1))
    real = FactorIntelligenceRepository.list_models

    def seen_before_the_other_request_archived_it(self, name=None):
        models = real(self, name)
        if name == MODEL_NAME:
            # The other request archives 1.0.0 between our read and our write.
            self.set_model_status(old.id, ModelStatus.ACTIVE, ModelStatus.ARCHIVED)
        return models

    monkeypatch.setattr(
        FactorIntelligenceRepository, "list_models", seen_before_the_other_request_archived_it
    )
    with db.session_scope() as session:
        current = _service(session).ensure_catalog(as_of=DAY_2)
    assert current.version == MODEL_VERSION and current.status == ModelStatus.ACTIVE
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        assert repo.get_model(old.id).status == ModelStatus.ARCHIVED
        assert repo.get_active_model(MODEL_NAME).id == current.id


def test_factor_exposures_reports_the_1_1_0_model_on_a_db_holding_1_0_0(
    tmp_path: Path,
) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tradingagents.api.app import create_app

    url = f"sqlite:///{tmp_path / 'upgrade.db'}"
    factory = SessionFactory(create_engine_from_url(url))
    factory.create_all()
    with factory.session_scope() as session:
        old = FactorIntelligenceRepository(session).save_model(_batch1_1_0_0(DAY_1))

    client = TestClient(create_app(database_url=url))
    headers = {"X-Workspace-Id": "ws_upgrade"}
    saved = client.post(
        "/v1/portfolios",
        headers=headers,
        json={
            "activate": True,
            "portfolio": {
                "as_of": DAY_2,
                "base_currency": "USD",
                "positions": [
                    {"symbol": "AAPL", "quantity": 10, "current_price": 200},
                    {"symbol": "JPM", "quantity": 5, "current_price": 200},
                ],
            },
        },
    )
    assert saved.status_code in {200, 201}, saved.text
    resp = client.get("/v1/portfolios/current/factor-exposures", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    model = body["model_version"]
    assert model["id"] != old.id
    assert model["version"] == "1.1.0"
    assert model["estimation_parameters"]["neutralize"] == {"LIQUIDITY": "SIZE"}
    assert all(e["model_version_id"] == model["id"] for e in body["exposures"])
    assert all(e["model_version_id"] == model["id"] for e in body["security_exposures"])
    statuses = {m["id"]: m["status"] for m in client.get("/v1/factor-models", headers=headers).json()}
    assert statuses == {old.id: "archived", model["id"]: "active"}
    factory.engine.dispose()


def test_factor_exposures_endpoint_keeps_the_batch1_model_after_a_risk_version_activates(
    tmp_path: Path,
) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tradingagents.api.app import create_app

    url = f"sqlite:///{tmp_path / 'api.db'}"
    client = TestClient(create_app(database_url=url))
    headers = {"X-Workspace-Id": "ws_fi"}
    saved = client.post(
        "/v1/portfolios",
        headers=headers,
        json={
            "activate": True,
            "portfolio": {
                "as_of": DAY_2,
                "base_currency": "USD",
                "positions": [
                    {"symbol": "AAPL", "quantity": 10, "current_price": 200},
                    {"symbol": "JPM", "quantity": 5, "current_price": 200},
                ],
            },
        },
    )
    assert saved.status_code in {200, 201}, saved.text
    before = client.get("/v1/portfolios/current/factor-exposures", headers=headers)
    assert before.status_code == 200, before.text
    batch1_id = before.json()["model_version"]["id"]
    assert before.json()["model_version"]["name"] == MODEL_NAME

    factory = SessionFactory(create_engine_from_url(url))
    with factory.session_scope() as session:
        risk = _service(session).ensure_risk_model(DAY_2)
    assert risk.status == ModelStatus.ACTIVE

    after = client.get("/v1/portfolios/current/factor-exposures", headers=headers)
    assert after.status_code == 200, after.text
    body = after.json()
    assert body["model_version"]["id"] == batch1_id
    assert body["model_version"]["name"] == MODEL_NAME
    assert body["model_version"]["methodology_version"] == "factor-intelligence-batch1"
    assert all(e["model_version_id"] == batch1_id for e in body["exposures"])
    models = client.get("/v1/factor-models", headers=headers).json()
    statuses = {m["id"]: m["status"] for m in models}
    assert statuses == {batch1_id: "active", risk.id: "active"}
    factory.engine.dispose()


def test_a_refused_activation_archives_nothing(db: SessionFactory) -> None:
    with db.session_scope() as session:
        active = _service(session).ensure_risk_model(DAY_1)
    pending = risk_models.new_risk_model_version(DAY_2, "fixture")
    with db.session_scope() as session:
        repo = FactorIntelligenceRepository(session)
        repo.insert_model(pending)  # still BUILDING
        repo.save_validation_report(pending.id, {"pass": True, "failed": [], "checks": []})
        with pytest.raises(ValueError, match="is building"):
            repo.activate_model(pending.id)
        assert repo.get_model(active.id).status == ModelStatus.ACTIVE
        assert repo.get_active_model(risk_models.RISK_MODEL_NAME).id == active.id
