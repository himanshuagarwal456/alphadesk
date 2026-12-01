"""Phase 9 persistent web app is served from the API process."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from fastapi.testclient import TestClient

from tradingagents.api.app import create_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("ALPHADESK_OBJECT_STORE_DIR", str(tmp_path / "objects"))
    return TestClient(create_app(database_url=f"sqlite:///{tmp_path / 'web.db'}"))


@pytest.mark.server
def test_web_app_served(client: TestClient) -> None:
    root = client.get("/", follow_redirects=False)
    assert root.status_code in {307, 302}
    assert root.headers["location"].endswith("/app/")

    page = client.get("/app/")
    assert page.status_code == 200
    assert "AlphaDesk" in page.text
    assert "/app/app.js" in page.text
    assert "Run research" in page.text

    js = client.get("/app/app.js")
    assert js.status_code == 200
    assert "X-Workspace-Id" in js.text
    assert "/v1/runs/start" in js.text
    assert "openDrawerShell" in js.text
    assert "is-open" in js.text
    assert "learn-more" in js.text
    assert "What this card means" in js.text
    assert js.headers.get("cache-control", "").startswith("no-store")

    css = client.get("/app/styles.css")
    assert css.status_code == 200
    assert "--accent" in css.text
    assert "drawer[hidden]" in css.text
    assert ".drawer.is-open" in css.text


@pytest.mark.server
def test_portfolio_view_has_a_risk_panel_that_loads_factor_risk(client: TestClient) -> None:
    js = client.get("/app/app.js").text

    # The panel sits on the Portfolio view, below the book and above the import.
    portfolio = js[js.index("async function renderPortfolio()") :]
    portfolio = portfolio[: portfolio.index("async function renderResearch()")]
    assert portfolio.index('id="portfolio-table"') < portfolio.index('id="risk-panel"')
    assert portfolio.index('id="risk-panel"') < portfolio.index("Import CSV")

    # It loads the route on its own when the view renders, without awaiting it.
    assert '"/v1/portfolios/current/factor-risk"' in js
    assert "api(RISK_ROUTE)" in js
    assert "\n    loadPortfolioRisk(root.querySelector(\"#risk-panel\"));" in portfolio
    assert "await loadPortfolioRisk" not in js
    assert "Estimating risk" in js

    # What it shows.
    for text in (
        "Total modeled volatility",
        "Factor / specific",
        "Coverage",
        'id="risk-factors"',
        'id="risk-holdings"',
        "Marginal",
        "Component",
        "% of risk",
        "Illustrative: synthetic prices",
        "report.illustrative",
        "Unmodeled holdings",
        "Low-confidence holdings",
        "r.unmodeled",
        "r.low_confidence",
        "r.disclosures",
    ):
        assert text in js, text

    # No book, and API errors.
    assert "Import a CSV to see risk." in js
    assert "err.status === 404" in js
    assert "escapeHtml(err.message)" in js

    # Settings keeps its Batch 1 button.
    assert 'id="load-factors">Load factor exposures</button>' in js
    assert '"/v1/portfolios/current/factor-exposures"' in js

    css = client.get("/app/styles.css").text
    assert ".badge-warn" in css
    assert ".risk-disclosures" in css


@pytest.mark.server
def test_risk_panel_disclosures_come_from_the_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The route the panel calls gives it the §30 note, the fixed-fundamentals
    note and the illustrative label on fixture prices."""
    from tradingagents.dataflows import stockstats_utils
    from tradingagents.factor_intelligence import prices
    from tradingagents.factor_intelligence.factor_returns import FIXED_EXPOSURES_DISCLOSURE
    from tradingagents.factor_intelligence.portfolio_risk import (
        ILLUSTRATIVE_DISCLOSURE,
        LIMITATIONS_DISCLOSURES,
    )

    monkeypatch.setenv(prices.PRICE_SOURCE_ENV, "fixture")

    def _no_network(symbol, curr_date):
        raise AssertionError(f"tried a live price fetch for {symbol}")

    monkeypatch.setattr(stockstats_utils, "load_ohlcv", _no_network)
    headers = {"X-Workspace-Id": "ws_web_risk"}

    missing = client.get("/v1/portfolios/current/factor-risk", headers=headers)
    assert missing.status_code == 404  # the panel shows "Import a CSV to see risk."

    csv = "Symbol,Qty,Avg Cost,Last Price\nAAPL,10,150,200\nJPM,5,180,200\n"
    preview = client.post(
        "/v1/portfolios/import/preview",
        headers=headers,
        json={"content": csv, "as_of": "2026-11-27"},
    ).json()
    assert preview["can_confirm"], preview
    confirm = client.post(
        "/v1/portfolios/import/confirm", headers=headers, json={"portfolio": preview["portfolio"]}
    )
    assert confirm.status_code == 201, confirm.text

    report = client.get("/v1/portfolios/current/factor-risk", headers=headers).json()
    assert report["illustrative"] is True
    for note in (*LIMITATIONS_DISCLOSURES, FIXED_EXPOSURES_DISCLOSURE, ILLUSTRATIVE_DISCLOSURE):
        assert note in report["disclosures"]
    assert ILLUSTRATIVE_DISCLOSURE.startswith("Illustrative: synthetic prices.")
