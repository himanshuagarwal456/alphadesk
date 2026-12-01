"""GET /v1/portfolios/current/factor-risk returns what it returned before the
modeled-book step was pulled out of ``portfolio_factor_risk`` (§14, Batch 3).

``tests/fixtures/factor_risk/expected_responses.json`` was written by the
pre-refactor code (commit e8b3cfc) on fixture prices: the route's JSON for the
API test book, and ``portfolio_factor_risk``'s for the one-holding books the
other tests use. Run this module as a script to rewrite it, only when the
factor-risk numbers are meant to change::

    ALPHADESK_FACTOR_PRICE_SOURCE=fixture python -m tests.test_factor_risk_golden

Everything is compared except the risk version's id (a fresh uuid per
database). Floats agree to 1e-9 relative (1e-12 absolute), so a different
BLAS does not fail the test, but any change in what is modeled does.
"""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path
from typing import Any

import pytest

from tradingagents.dataflows import stockstats_utils
from tradingagents.factor_intelligence import prices
from tradingagents.portfolio.schemas import Portfolio, Position

pytestmark = pytest.mark.server

EXPECTED = Path(__file__).parent / "fixtures" / "factor_risk" / "expected_responses.json"
BOOK_DATE = "2026-11-27"

# The API test book (test_factor_risk_api.BOOK_CSV): a universe long and
# short, an ETF, a synthetic outsider, a 40-day listing, and cash.
BOOK_CSV = """Symbol,Qty,Avg Cost,Last Price,Market Value
AAPL,20,150.00,200.00,"$4,000.00"
JPM,15,180.00,200.00,"$3,000.00"
XOM,-10,100.00,110.00,"-$1,100.00"
SPY,5,450.00,500.00,"$2,500.00"
ACMEX,50,35.00,40.00,"$2,000.00"
NEWIPO,30,25.00,30.00,$900.00
SPAXX,,,,"$5,000.00"
"""

# One-holding and small books the function-level tests use.
FUNCTION_BOOKS: dict[str, tuple[list[tuple[str, float, float, str]], float]] = {
    "spy_only": ([("SPY", 10, 500.0, "etf")], 0.0),
    "gld_only": ([("GLD", 10, 100.0, "etf")], 0.0),
    "acmex_only": ([("ACMEX", 10, 100.0, "stock")], 0.0),
    "universe_long_short": (
        [("AAPL", 10, 200.0, "stock"), ("NVDA", 5, 400.0, "stock"), ("XOM", -8, 110.0, "stock")],
        1000.0,
    ),
}


def _book(spec: list[tuple[str, float, float, str]], cash: float) -> Portfolio:
    return Portfolio(
        as_of=BOOK_DATE,
        cash=cash,
        positions=[
            Position(symbol=s, quantity=q, current_price=p, asset_type=a) for s, q, p, a in spec
        ],
    )


def _strip(report: dict[str, Any]) -> dict[str, Any]:
    report = json.loads(json.dumps(report))
    report["model_version"].pop("id", None)
    return report


def build_responses(tmp: Path) -> dict[str, Any]:
    """The route's JSON for the API test book and the function's for the
    small books, on a fresh database under ``tmp``."""
    from fastapi.testclient import TestClient

    from tradingagents.api.app import create_app
    from tradingagents.factor_intelligence.portfolio_risk import portfolio_factor_risk
    from tradingagents.factor_intelligence.service import FactorIntelligenceService
    from tradingagents.persistence.session import SessionFactory, create_engine_from_url

    url = f"sqlite:///{tmp / 'golden.db'}"
    client = TestClient(create_app(database_url=url))
    headers = {"X-Workspace-Id": "ws_golden"}
    preview = client.post(
        "/v1/portfolios/import/preview",
        headers=headers,
        json={"content": BOOK_CSV, "as_of": BOOK_DATE},
    ).json()
    confirm = client.post(
        "/v1/portfolios/import/confirm",
        headers=headers,
        json={"portfolio": preview["portfolio"], "snapshot_id": "current"},
    )
    assert confirm.status_code == 201, confirm.text
    resp = client.get("/v1/portfolios/current/factor-risk", headers=headers)
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = {"route:api_test_book": _strip(resp.json())}

    factory = SessionFactory(create_engine_from_url(url))
    with factory.session_scope() as session:
        svc = FactorIntelligenceService(session, workspace_id="ws_golden")
        version = svc.ensure_risk_model(BOOK_DATE)
        model = svc.load_risk_model(version.id or "")
    factory.engine.dispose()
    for name, (spec, cash) in FUNCTION_BOOKS.items():
        report = portfolio_factor_risk(
            _book(spec, cash), model, workspace_id="ws_golden", portfolio_id="current"
        )
        out[f"function:{name}"] = _strip(report.model_dump(mode="json"))
    return out


def _diff(want: Any, have: Any, path: str, out: list[str]) -> None:
    if isinstance(want, dict) and isinstance(have, dict):
        if set(want) != set(have):
            out.append(f"{path}: keys {sorted(set(want) ^ set(have))} differ")
        for key in want.keys() & have.keys():
            _diff(want[key], have[key], f"{path}.{key}", out)
    elif isinstance(want, list) and isinstance(have, list):
        if len(want) != len(have):
            out.append(f"{path}: {len(want)} items expected, {len(have)} returned")
        for i, (a, b) in enumerate(zip(want, have, strict=False)):
            _diff(a, b, f"{path}[{i}]", out)
    elif (
        isinstance(want, float)
        and isinstance(have, (int, float))
        and not isinstance(have, bool)
    ):
        if not math.isclose(want, have, rel_tol=1e-9, abs_tol=1e-12):
            out.append(f"{path}: expected {want!r}, returned {have!r}")
    elif want != have:
        out.append(f"{path}: expected {want!r}, returned {have!r}")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"test tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)


def test_factor_risk_responses_match_the_pre_refactor_responses(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    expected = json.loads(EXPECTED.read_text())
    returned = build_responses(tmp_path)
    assert set(returned) == set(expected)
    for name in expected:
        problems: list[str] = []
        _diff(expected[name], returned[name], name, problems)
        assert not problems, "\n".join(problems[:20])


if __name__ == "__main__":  # rewrite the stored responses
    import os

    os.environ[prices.PRICE_SOURCE_ENV] = "fixture"
    with tempfile.TemporaryDirectory() as tmp:
        responses = build_responses(Path(tmp))
    EXPECTED.parent.mkdir(parents=True, exist_ok=True)
    EXPECTED.write_text(json.dumps(responses, indent=1, sort_keys=True) + "\n")
    print(f"wrote {EXPECTED}")
