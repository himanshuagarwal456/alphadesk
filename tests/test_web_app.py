"""Phase 9 persistent web app is served from the API process."""

from __future__ import annotations

import re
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


@pytest.mark.server
def test_portfolio_view_loads_active_risk_and_attribution_sections(client: TestClient) -> None:
    """Task 24: below the Risk panel, an active-risk section and a realized
    attribution section, each loading its own route on its own."""
    js = client.get("/app/app.js").text

    portfolio = js[js.index("async function renderPortfolio()") :]
    portfolio = portfolio[: portfolio.index("async function renderResearch()")]
    risk = portfolio.index('id="risk-panel"')
    active = portfolio.index('id="active-risk-panel"')
    attribution = portfolio.index('id="attribution-panel"')
    assert risk < active < attribution < portfolio.index("Import CSV")
    assert "Active risk vs US large-cap proxy (50 stocks)" in portfolio
    assert "Attribution (realized)" in portfolio

    # The served script calls both routes, each started without awaiting it.
    assert '"/v1/portfolios/current/active-risk"' in js
    assert '"/v1/portfolios/current/factor-attribution"' in js
    assert "fetchRiskRoute(ACTIVE_RISK_ROUTE" in js
    assert "fetchRiskRoute(`${ATTRIBUTION_ROUTE}?${new URLSearchParams(params)}`" in js
    assert '\n    loadActiveRisk(root.querySelector("#active-risk-panel"));' in portfolio
    assert '\n    setUpAttribution(root.querySelector("#attribution-panel"));' in portfolio
    assert "await loadActiveRisk" not in js and "await setUpAttribution" not in js
    assert "await loadAttribution" not in js

    # A model another request is still building (503 + Retry-After) is waited out.
    assert 'error.retryAfter = res.headers.get("Retry-After");' in js
    assert "err.status !== 503" in js

    # Each section: a loading line, no book, the API's own error message.
    for text in (
        "Loading active risk…",
        "Loading attribution…",
        'body.innerHTML = empty("Import a CSV to see risk.");',
        "escapeHtml(err.message)",
        'sectionErrorHtml(err, "active-risk-retry")',
        'sectionErrorHtml(err, "attribution-retry")',
    ):
        assert text in js, text
    assert js.count('body.innerHTML = empty("Import a CSV to see risk.");') >= 3

    # Active risk: tracking error, factor/specific split, paired exposure bars
    # with the active value, top holdings and the benchmark's own disclosure.
    for text in (
        "Tracking error",
        "share of tracking variance",
        "r.factor_variance_share",
        "r.specific_variance_share",
        'id="active-exposure-bars"',
        'barSpan("xbar-book", c.book_exposure, max)',
        'barSpan("xbar-bench", c.benchmark_exposure, max)',
        "fmtSigned(c.active_exposure)",
        'id="active-top-holdings"',
        "r.top_contributors",
        "bench.disclosure",
        'id="active-benchmark"',
    ):
        assert text in js, text

    # Attribution: the period picker, the book/benchmark/active table, the
    # over-time chart drawn inline, the label and the weights disclosure.
    for text in (
        'data-period="mtd"',
        'data-period="qtd"',
        'data-period="ytd"',
        'data-period="custom"',
        'type="date" id="attr-start"',
        'type="date" id="attr-end"',
        "start_date",
        "end_date",
        'id="attribution-table"',
        '<th colspan="2" class="attr-group">Book</th>',
        '<th colspan="2" class="attr-group">Benchmark</th>',
        '<th colspan="2" class="attr-group">Active</th>',
        "Exposure</th>",
        "Contribution</th>",
        '"Specific (stock-specific)", "specific"',
        '"Explained", "explained"',
        '"Residual (unexplained)", "residual"',
        '"Realized", "realized"',
        "r.benchmark_attribution",
        'cumulativeAttribution(r.daily || [], "book")',
        '<svg class="attr-chart" id="attribution-chart"',
        "r.label",
        'id="attribution-label"',
        'id="attribution-weights-note"',
        'id="attribution-snapshots"',
        "r.disclosures",
    ):
        assert text in js, text
    # No chart library: plain bars and an inline SVG.
    page = client.get("/app/").text
    assert page.count("<script") == 1

    css = client.get("/app/styles.css").text
    for selector in (".xbar-track", ".xbar-book", ".xbar-bench", ".attr-chart", ".attr-custom[hidden]"):
        assert selector in css, selector


def test_attribution_section_texts_match_the_routes() -> None:
    """The web sections lean on the routes' own texts: the benchmark label is
    the heading, its disclosure says it is not SPY, and the held-weights
    disclosure the section lifts out opens with the prefix it looks for."""
    from tradingagents.factor_intelligence.active_risk import (
        US_LARGE_CAP_PROXY_DISCLOSURE,
        US_LARGE_CAP_PROXY_LABEL,
    )
    from tradingagents.factor_intelligence.attribution import (
        ATTRIBUTION_LABEL,
        HELD_WEIGHTS_DISCLOSURE,
    )

    js = (Path(__file__).parents[1] / "tradingagents/web/static/app.js").read_text()
    assert f"Active risk vs {US_LARGE_CAP_PROXY_LABEL}" in js
    assert "not SPY" in US_LARGE_CAP_PROXY_DISCLOSURE
    assert "not predicted" in ATTRIBUTION_LABEL
    prefix = re.search(r'const WEIGHTS_DISCLOSURE_PREFIX = "([^"]+)";', js).group(1)
    assert HELD_WEIGHTS_DISCLOSURE.startswith(prefix)


def _css_rules(css: str, selector: str) -> list[str]:
    """Bodies of every rule whose selector is exactly ``selector``."""
    pattern = r"(?:^|[}\s])" + re.escape(selector) + r"\s*\{([^}]*)\}"
    return re.findall(pattern, css)


@pytest.mark.server
def test_web_app_fits_the_screen_at_every_width(client: TestClient) -> None:
    """Task 18: the page never grows wider than the window. The main column
    can shrink below its content, mono text wraps, and every table scrolls
    sideways inside its own panel instead of widening the page."""
    css = client.get("/app/styles.css").text

    shell_columns = [
        m.group(1).strip()
        for body in _css_rules(css, ".shell")
        for m in re.finditer(r"grid-template-columns:\s*([^;]+);", body)
    ]
    # Desktop two-column grid and the stacked one under 920px. A bare `1fr` is
    # minmax(auto, 1fr), which lets the column grow to its widest content.
    assert shell_columns == ["260px minmax(0, 1fr)", "minmax(0, 1fr)"], shell_columns

    (main,) = _css_rules(css, ".main")
    assert re.search(r"min-width:\s*0\s*;", main)

    # The views' own grid wrapper (Portfolio, Settings) gets the same column,
    # or its implicit `auto` track widens to the widest table.
    (stack,) = _css_rules(css, ".stack")
    assert re.search(r"grid-template-columns:\s*minmax\(0,\s*1fr\)\s*;", stack)

    (mono,) = _css_rules(css, ".mono")
    assert re.search(r"overflow-wrap:\s*anywhere\s*;", mono)

    (table_scroll,) = _css_rules(css, ".table-scroll")
    assert re.search(r"overflow-x:\s*auto\s*;", table_scroll)
    assert re.search(r"max-width:\s*100%\s*;", table_scroll)

    # Every table the app renders sits directly inside the scroll wrapper.
    js = client.get("/app/app.js").text
    tables = len(re.findall(r"<table\b", js))
    wrapped = len(re.findall(r'<div class="table-scroll">\s*<table\b', js))
    assert tables >= 5
    assert wrapped == tables, f"{tables - wrapped} <table> not inside <div class=\"table-scroll\">"
