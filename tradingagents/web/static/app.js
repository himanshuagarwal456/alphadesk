(() => {
  const STORAGE_KEY = "alphadesk.workspaceId";
  const META = {
    workbench: ["Run research", "Start a multi-agent analysis and turn it into a thesis."],
    portfolio: ["Portfolio", "Current book, coverage, and import workflow."],
    research: ["Documents", "Private uploads that stay inside this workspace."],
    intelligence: ["Intelligence", "Material changes and saved intelligence cards."],
    journal: ["Journal", "Decision journal and outcome reviews."],
    settings: ["Settings", "Workspace defaults and API connectivity."],
  };

  const els = {
    workspace: document.getElementById("workspace"),
    status: document.getElementById("status"),
    title: document.getElementById("view-title"),
    sub: document.getElementById("view-sub"),
    refresh: document.getElementById("refresh"),
    nav: document.getElementById("nav"),
  };

  let view = "intelligence";

  function workspaceId() {
    return (els.workspace.value || "ws_local").trim() || "ws_local";
  }

  function setStatus(message, kind = "") {
    els.status.textContent = message || "";
    els.status.className = `status ${kind}`.trim();
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("X-Workspace-Id", workspaceId());
    if (options.json !== undefined) {
      headers.set("Content-Type", "application/json");
    }
    const res = await fetch(path, {
      ...options,
      headers,
      body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
    });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const body = await res.json();
        detail = body.detail ? JSON.stringify(body.detail) : detail;
      } catch (_) {
        /* ignore */
      }
      const error = new Error(`${res.status}: ${detail}`);
      error.status = res.status;
      error.retryAfter = res.headers.get("Retry-After");
      throw error;
    }
    if (res.status === 204) return null;
    const text = await res.text();
    return text ? JSON.parse(text) : null;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function empty(message) {
    return `<div class="empty">${escapeHtml(message)}</div>`;
  }

  async function renderIntelligence() {
    const root = document.getElementById("view-intelligence");
    const cards = await api("/v1/cards?limit=50");
    if (!cards.length) {
      root.innerHTML = `<div class="panel stack">
        <h2 style="margin:0;font-family:var(--font-display);font-size:1.35rem;">Learn More</h2>
        ${empty("No intelligence cards yet. Create a demo card, then open Learn More on it.")}
        <div class="actions">
          <button type="button" class="btn-primary" id="demo-card">Create demo card</button>
          <button type="button" class="btn" id="browse-concepts">Browse concepts</button>
          <button type="button" class="btn" id="empty-monitor-tick">Run monitor tick</button>
        </div>
      </div>`;
      root.querySelector("#demo-card")?.addEventListener("click", async () => {
        try {
          setStatus("Creating demo card…");
          await api("/v1/knowledge/demo-card", { method: "POST", json: {} });
          setStatus("Demo card ready", "ok");
          await renderIntelligence();
        } catch (err) {
          setStatus(err.message, "error");
        }
      });
      root.querySelector("#browse-concepts")?.addEventListener("click", () => openConceptBrowser());
      root.querySelector("#empty-monitor-tick")?.addEventListener("click", async () => {
        try {
          setStatus("Running monitor…");
          await api("/v1/monitoring/tick", { method: "POST", json: {} });
          setStatus("Monitor tick complete", "ok");
          await renderIntelligence();
        } catch (err) {
          setStatus(err.message, "error");
        }
      });
      return;
    }
    root.innerHTML = `<div class="panel list">${cards
      .map(
        (c) => `<article class="row" data-card-id="${escapeHtml(c.id)}">
          <strong>${escapeHtml(c.title || c.id)}</strong>
          <div class="meta">${escapeHtml(c.symbol || "—")} · ${escapeHtml(c.card_type || "card")} · ${escapeHtml(c.status || "new")}</div>
          <div>${escapeHtml(c.headline || c.body || "")}</div>
          <div class="actions">
            <button type="button" class="btn learn-more" data-card-id="${escapeHtml(c.id)}">Learn More</button>
            <button type="button" class="btn card-status" data-card-id="${escapeHtml(c.id)}" data-status="reviewed">Mark reviewed</button>
            <button type="button" class="btn card-status" data-card-id="${escapeHtml(c.id)}" data-status="saved">Save</button>
            <button type="button" class="btn card-status" data-card-id="${escapeHtml(c.id)}" data-status="dismissed">Dismiss</button>
          </div>
        </article>`
      )
      .join("")}</div>
      <div class="panel" style="margin-top:1rem;">
        <div class="actions">
          <button type="button" class="btn" id="run-monitor-tick">Run monitor tick</button>
          <button type="button" class="btn" id="browse-concepts-intel">Browse concepts</button>
        </div>
        <div id="monitor-health" class="meta" style="margin-top:.75rem;"></div>
      </div>`;
    root.querySelectorAll("button.learn-more").forEach((btn) => {
      btn.addEventListener("click", () => openLearnMore(btn.dataset.cardId));
    });
    root.querySelectorAll("button.card-status").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/v1/cards/${encodeURIComponent(btn.dataset.cardId)}/status`, {
            method: "POST",
            json: { status: btn.dataset.status },
          });
          await renderIntelligence();
        } catch (err) {
          setStatus(err.message, "error");
        }
      });
    });
    root.querySelector("#browse-concepts-intel")?.addEventListener("click", () => openConceptBrowser());
    root.querySelector("#run-monitor-tick")?.addEventListener("click", async () => {
      try {
        setStatus("Running monitor…");
        const run = await api("/v1/monitoring/tick", { method: "POST", json: {} });
        const health = await api("/v1/monitoring/health");
        root.querySelector("#monitor-health").textContent =
          `Tick ${run.status}: ${run.cards_created} cards · unread ${health.unread_notifications}`;
        setStatus("Monitor tick complete", "ok");
        await renderIntelligence();
      } catch (err) {
        setStatus(err.message, "error");
      }
    });
  }

  function ensureDrawer() {
    let host = document.getElementById("learn-drawer-host");
    if (host) return host;
    host = document.createElement("div");
    host.id = "learn-drawer-host";
    host.innerHTML = `
      <div class="drawer-backdrop" id="learn-backdrop" hidden></div>
      <aside class="drawer" id="learn-drawer" hidden aria-hidden="true">
        <div class="drawer-head">
          <div>
            <p class="drawer-kicker">Learn More</p>
            <h2 id="learn-title">Concept</h2>
          </div>
          <button type="button" class="btn" id="learn-close" aria-label="Close">Close</button>
        </div>
        <div class="drawer-body" id="learn-body"></div>
      </aside>`;
    document.body.appendChild(host);
    host.querySelector("#learn-close").addEventListener("click", closeLearnMore);
    host.querySelector("#learn-backdrop").addEventListener("click", closeLearnMore);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeLearnMore();
    });
    return host;
  }

  function closeLearnMore() {
    const backdrop = document.getElementById("learn-backdrop");
    const drawer = document.getElementById("learn-drawer");
    if (!backdrop || !drawer) return;
    backdrop.hidden = true;
    drawer.hidden = true;
    backdrop.classList.remove("is-open");
    drawer.classList.remove("is-open");
    drawer.setAttribute("aria-hidden", "true");
    document.body.classList.remove("drawer-open");
  }

  function openDrawerShell() {
    ensureDrawer();
    const drawer = document.getElementById("learn-drawer");
    const backdrop = document.getElementById("learn-backdrop");
    backdrop.hidden = false;
    drawer.hidden = false;
    backdrop.classList.add("is-open");
    drawer.classList.add("is-open");
    drawer.setAttribute("aria-hidden", "false");
    document.body.classList.add("drawer-open");
    return { drawer, backdrop, body: document.getElementById("learn-body") };
  }

  async function openConceptBrowser() {
    const { body } = openDrawerShell();
    document.getElementById("learn-title").textContent = "Concept catalog";
    body.innerHTML = `<p class="meta">Loading…</p>`;
    try {
      const concepts = await api("/v1/knowledge/concepts");
      body.innerHTML = `<div class="list">${concepts
        .map(
          (c) => `<button type="button" class="row concept-pick" data-concept-id="${escapeHtml(c.id)}">
            <strong>${escapeHtml(c.title)}</strong>
            <div class="meta">${escapeHtml(c.difficulty)} · ~${escapeHtml(c.estimated_read_time)} min</div>
            <div>${escapeHtml(c.short_definition)}</div>
          </button>`
        )
        .join("")}</div>`;
      body.querySelectorAll(".concept-pick").forEach((btn) => {
        btn.addEventListener("click", () => openLearnMoreContext(btn.dataset.conceptId));
      });
    } catch (err) {
      body.innerHTML = empty(err.message);
    }
  }

  async function openLearnMore(cardId) {
    const { body } = openDrawerShell();
    document.getElementById("learn-title").textContent = "Learn More";
    body.innerHTML = `<p class="meta">Unpacking this card…</p>`;
    try {
      const brief = await api(`/v1/knowledge/cards/${encodeURIComponent(cardId)}/learn-more`);
      renderCardLearnBrief(brief, cardId);
    } catch (err) {
      body.innerHTML = empty(err.message);
    }
  }

  function renderCardLearnBrief(brief, cardId) {
    const body = document.getElementById("learn-body");
    document.getElementById("learn-title").textContent = brief.title || "Learn More";
    const concepts = brief.concepts || [];
    const resources = (brief.external_resources || [])
      .map(
        (r) => `<li>
          <a href="${escapeHtml(r.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(r.title)}</a>
          <span class="meta"> · ${escapeHtml(r.provider)}</span>
        </li>`
      )
      .join("");
    const conceptRows = concepts
      .map(
        (c) => `<button type="button" class="row concept-pick" data-concept-id="${escapeHtml(c.id)}">
          <strong>${escapeHtml(c.title)}</strong>
          <div class="meta">${escapeHtml(c.difficulty)} · ~${escapeHtml(c.estimated_read_time)} min</div>
          <div>${escapeHtml(c.short_definition)}</div>
        </button>`
      )
      .join("");
    body.innerHTML = `
      ${brief.headline ? `<p class="lede learn-tldr">${escapeHtml(brief.headline)}</p>` : ""}
      <section class="learn-block">
        <h3>What this card means</h3>
        <p>${escapeHtml(brief.what_this_means || "")}</p>
      </section>
      <section class="learn-block">
        <h3>Why it matters here</h3>
        <p>${escapeHtml(brief.why_it_matters || "")}</p>
      </section>
      ${brief.what_to_check ? `<section class="learn-block"><h3>What to check next</h3><p>${escapeHtml(brief.what_to_check)}</p></section>` : ""}
      ${conceptRows ? `<section class="learn-block"><h3>Key terms on this card</h3><p class="meta">Optional glossary — tap a term for a deeper definition.</p><div class="list">${conceptRows}</div></section>` : ""}
      ${resources ? `<section class="learn-block"><h3>Further reading</h3><ul class="resource-list">${resources}</ul></section>` : ""}
    `;
    body.querySelectorAll(".concept-pick").forEach((btn) => {
      btn.addEventListener("click", () =>
        openLearnMoreContext(btn.dataset.conceptId, cardId)
      );
    });
  }

  async function openLearnMoreContext(conceptId, cardId = null) {
    const { body } = openDrawerShell();
    document.getElementById("learn-title").textContent = "Loading…";
    body.innerHTML = `<p class="meta">Building context…</p>`;
    try {
      const params = new URLSearchParams({ concept_id: conceptId });
      if (cardId) params.set("intelligence_card_id", cardId);
      const ctx = await api(`/v1/knowledge/context?${params.toString()}`);
      document.getElementById("learn-title").textContent = ctx.concept.title;
      const progress = ctx.user_progress || {};
      const resources = (ctx.external_resources || [])
        .map(
          (r) => `<li>
            <a href="${escapeHtml(r.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(r.title)}</a>
            <span class="meta"> · ${escapeHtml(r.provider)} · ${escapeHtml(r.access_type)}</span>
          </li>`
        )
        .join("");
      const related = (ctx.related_concepts || [])
        .map(
          (c) => `<button type="button" class="chip related-concept" data-concept-id="${escapeHtml(c.id)}">${escapeHtml(c.title)}</button>`
        )
        .join("");
      body.innerHTML = `
        <p class="lede learn-tldr">${escapeHtml(ctx.concept.short_definition)}</p>
        <section class="learn-block">
          <h3>Why it matters on this card</h3>
          <p>${escapeHtml(ctx.why_it_matters)}</p>
        </section>
        <section class="learn-block">
          <h3>Explanation <span class="meta">(${escapeHtml(ctx.explanation_level)})</span></h3>
          <p>${escapeHtml(ctx.personalized_explanation)}</p>
        </section>
        <section class="learn-block">
          <h3>Portfolio example</h3>
          <p>${escapeHtml(ctx.portfolio_example)}</p>
        </section>
        ${related ? `<section class="learn-block"><h3>Related</h3><div class="chip-row">${related}</div></section>` : ""}
        ${resources ? `<section class="learn-block"><h3>Further reading</h3><ul class="resource-list">${resources}</ul></section>` : ""}
        <div class="actions learn-actions">
          ${cardId ? `<button type="button" class="btn" id="learn-back-card">← Back to this card</button>` : ""}
          <button type="button" class="btn" id="learn-save">${progress.saved ? "Unsave" : "Save"}</button>
          <button type="button" class="btn-primary" id="learn-complete">${progress.status === "completed" ? "Completed" : "Mark complete"}</button>
        </div>
        <p class="meta" id="learn-progress">Views: ${escapeHtml(progress.view_count ?? 0)} · Status: ${escapeHtml(progress.status || "not_started")}</p>
      `;
      body.querySelectorAll(".related-concept").forEach((btn) => {
        btn.addEventListener("click", () => openLearnMoreContext(btn.dataset.conceptId, cardId));
      });
      body.querySelector("#learn-back-card")?.addEventListener("click", () => openLearnMore(cardId));
      body.querySelector("#learn-save")?.addEventListener("click", async () => {
        try {
          await api(`/v1/knowledge/concepts/${encodeURIComponent(conceptId)}/progress`, {
            method: "POST",
            json: { saved: !progress.saved },
          });
          await openLearnMoreContext(conceptId, cardId);
        } catch (err) {
          setStatus(err.message, "error");
        }
      });
      body.querySelector("#learn-complete")?.addEventListener("click", async () => {
        try {
          await api(`/v1/knowledge/concepts/${encodeURIComponent(conceptId)}/progress`, {
            method: "POST",
            json: { status: "completed" },
          });
          await openLearnMoreContext(conceptId, cardId);
        } catch (err) {
          setStatus(err.message, "error");
        }
      });
    } catch (err) {
      body.innerHTML = empty(err.message);
    }
  }

  async function renderPortfolio() {
    const root = document.getElementById("view-portfolio");
    root.innerHTML = `<div class="stack">
      <div class="panel">
        <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Current book</h2>
        <div id="portfolio-summary" class="grid-3"></div>
        <div id="portfolio-table" style="margin-top:1rem;"></div>
      </div>
      <div class="panel" id="risk-panel">
        <div class="risk-head">
          <h2 style="margin:0;font-family:var(--font-display);font-size:1.25rem;">Risk</h2>
          <span id="risk-badge"></span>
        </div>
        <div id="risk-body" style="margin-top:.75rem;"></div>
      </div>
      <div class="panel" id="active-risk-panel">
        <div class="risk-head">
          <h2 style="margin:0;font-family:var(--font-display);font-size:1.25rem;">Active risk vs US large-cap proxy (50 stocks)</h2>
          <span id="active-risk-badge"></span>
        </div>
        <div id="active-risk-body" style="margin-top:.75rem;"></div>
      </div>
      <div class="panel" id="attribution-panel">
        <div class="risk-head">
          <h2 style="margin:0;font-family:var(--font-display);font-size:1.25rem;">Attribution (realized)</h2>
          <span id="attribution-badge"></span>
        </div>
        <p class="meta" style="margin:.35rem 0 0;">What explained the book's past returns, not predicted risk.</p>
        <div class="attr-picker" id="attribution-picker" role="group" aria-label="Attribution period">
          <button type="button" class="btn is-active" data-period="mtd" aria-pressed="true">MTD</button>
          <button type="button" class="btn" data-period="qtd" aria-pressed="false">QTD</button>
          <button type="button" class="btn" data-period="ytd" aria-pressed="false">YTD</button>
          <button type="button" class="btn" data-period="custom" aria-pressed="false">Custom</button>
        </div>
        <form class="attr-custom" id="attribution-custom" hidden>
          <div class="field"><label for="attr-start">Start</label><input type="date" id="attr-start" required /></div>
          <div class="field"><label for="attr-end">End</label><input type="date" id="attr-end" /></div>
          <button type="submit" class="btn-primary">Apply</button>
        </form>
        <div id="attribution-body" style="margin-top:.75rem;"></div>
      </div>
      <div class="panel">
        <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Import CSV</h2>
        <div class="form-row field">
          <label for="csv">Broker export</label>
          <textarea id="csv" placeholder="Paste CSV contents…"></textarea>
        </div>
        <div class="actions">
          <button type="button" class="btn-primary" id="import-confirm">Preview &amp; confirm import</button>
        </div>
        <div id="import-result" class="meta" style="margin-top:.75rem;"></div>
      </div>
    </div>`;

    const summaryEl = root.querySelector("#portfolio-summary");
    const tableEl = root.querySelector("#portfolio-table");
    // Started, not awaited: estimating a risk model can take a while, and the
    // rest of the view should not wait for it.
    loadPortfolioRisk(root.querySelector("#risk-panel"));
    // Each section below loads its own route, also not awaited, so one slow
    // or failing section never holds up another.
    loadActiveRisk(root.querySelector("#active-risk-panel"));
    setUpAttribution(root.querySelector("#attribution-panel"));
    try {
      const summary = await api("/v1/portfolios/current/summary");
      summaryEl.innerHTML = `
        <div class="stat"><div class="label">Positions</div><div class="value">${escapeHtml(summary.open_positions ?? "—")}</div></div>
        <div class="stat"><div class="label">Total value</div><div class="value">${escapeHtml(fmtMoney(summary.total_value))}</div></div>
        <div class="stat"><div class="label">Concentration</div><div class="value">${escapeHtml(fmtPct(summary.concentration))}</div></div>`;
    } catch (err) {
      summaryEl.innerHTML = empty(err.message.includes("404") ? "No current portfolio yet." : err.message);
    }

    try {
      const current = await api("/v1/portfolios/current");
      const positions = current.portfolio?.positions || current.positions || [];
      if (!positions.length) {
        tableEl.innerHTML = empty("Book is empty.");
      } else {
        tableEl.innerHTML = `<div class="table-scroll"><table class="table"><thead><tr><th>Symbol</th><th>Qty</th><th>Avg cost</th><th>Price</th></tr></thead><tbody>
          ${positions
            .map(
              (p) => `<tr>
                <td><strong>${escapeHtml(p.symbol)}</strong></td>
                <td>${escapeHtml(p.quantity)}</td>
                <td>${escapeHtml(p.avg_cost ?? p.average_cost ?? "—")}</td>
                <td>${escapeHtml(p.current_price ?? "—")}</td>
              </tr>`
            )
            .join("")}
        </tbody></table></div>`;
      }
    } catch (_) {
      tableEl.innerHTML = empty("Import a CSV to create the current book.");
    }

    root.querySelector("#import-confirm").onclick = async () => {
      const content = root.querySelector("#csv").value;
      const out = root.querySelector("#import-result");
      try {
        setStatus("Importing…");
        const preview = await api("/v1/portfolios/import/preview", {
          method: "POST",
          json: { content, as_of: new Date().toISOString().slice(0, 10) },
        });
        if (!preview.can_confirm) {
          out.textContent = `Preview blocked: ${(preview.errors || []).join("; ") || "fix columns"}`;
          setStatus("Import needs mapping", "error");
          return;
        }
        const confirmed = await api("/v1/portfolios/import/confirm", {
          method: "POST",
          json: { portfolio: preview.portfolio },
        });
        out.textContent = `Imported snapshot ${confirmed.id || "current"}.`;
        setStatus("Portfolio imported", "ok");
        await renderPortfolio();
      } catch (err) {
        out.textContent = err.message;
        setStatus(err.message, "error");
      }
    };
  }

  const RISK_ROUTE = "/v1/portfolios/current/factor-risk";

  async function loadPortfolioRisk(panel) {
    const body = panel.querySelector("#risk-body");
    const badge = panel.querySelector("#risk-badge");
    badge.innerHTML = "";
    body.innerHTML = `<div class="meta">Estimating risk… The first request for a date builds its risk model, which can take a little while.</div>`;
    let report;
    try {
      report = await api(RISK_ROUTE);
    } catch (err) {
      if (err.status === 404) {
        body.innerHTML = empty("Import a CSV to see risk.");
        return;
      }
      body.innerHTML = `<div class="risk-error">${escapeHtml(err.message)}</div>
        <div class="actions"><button type="button" class="btn" id="risk-retry">Retry</button></div>`;
      body.querySelector("#risk-retry").onclick = () => loadPortfolioRisk(panel);
      return;
    }
    if (report.illustrative) {
      badge.innerHTML = `<span class="badge badge-warn">Illustrative: synthetic prices</span>`;
    }
    body.innerHTML = riskReportHtml(report);
  }

  function fmtRiskPct(value, digits = 1) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    return `${(Number(value) * 100).toFixed(digits)}%`;
  }

  function fmtNum(value, digits = 2) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    return Number(value).toFixed(digits);
  }

  function riskReportHtml(r) {
    const version = r.model_version || {};
    const factorRows = [...(r.factor_contributions || [])].sort(
      (a, b) => Math.abs(b.component_risk) - Math.abs(a.component_risk)
    );
    const holdingRows = [...(r.holding_contributions || [])].sort(
      (a, b) => Math.abs(b.component_risk) - Math.abs(a.component_risk)
    );
    const specific = r.specific_contribution || {};
    const factorTotal = factorRows.reduce((sum, c) => sum + Number(c.component_risk || 0), 0);
    const holdingTotal = holdingRows.reduce((sum, c) => sum + Number(c.component_risk || 0), 0);
    const unmodeled = r.unmodeled || [];
    const lowConfidence = r.low_confidence || [];

    const stats = `<div class="grid-3">
      <div class="stat"><div class="label">Total modeled volatility</div><div class="value">${escapeHtml(fmtRiskPct(r.total_volatility))}</div><div class="meta">annualized</div></div>
      <div class="stat"><div class="label">Factor / specific</div><div class="value">${escapeHtml(fmtRiskPct(r.factor_variance_share, 0))} / ${escapeHtml(fmtRiskPct(r.specific_variance_share, 0))}</div><div class="meta">share of variance</div></div>
      <div class="stat"><div class="label">Coverage</div><div class="value">${escapeHtml(fmtRiskPct(r.coverage, 0))}</div><div class="meta">of gross holdings weight modeled</div></div>
    </div>`;

    const modelLine = `<div class="meta" style="margin-top:.6rem;">
      Model ${escapeHtml(version.name || "—")} for ${escapeHtml(r.effective_date || version.effective_date || "—")}
      · ${escapeHtml(r.price_source || "—")} prices
      · cash ${escapeHtml(fmtRiskPct(r.cash_weight))} of NAV, carrying no risk
      · contributions ${r.reconciled ? "reconcile" : "do not reconcile"} to the total
      (residual ${escapeHtml(Number(r.reconciliation_residual ?? NaN).toExponential(1))}, tolerance ${escapeHtml(r.reconciliation_tolerance == null ? "—" : Number(r.reconciliation_tolerance).toExponential(0))})
    </div>`;

    const factorTable = `<h3 class="risk-sub">By factor</h3>
      <div class="table-scroll"><table class="table risk-table" id="risk-factors"><thead><tr>
        <th>Factor</th><th class="num">Exposure</th><th class="num">Marginal</th><th class="num">Component</th><th class="num">% of risk</th>
      </tr></thead><tbody>
        ${factorRows
          .map(
            (c) => `<tr>
              <td>${escapeHtml(c.factor_name || c.factor_code)}</td>
              <td class="num">${escapeHtml(fmtNum(c.exposure))}</td>
              <td class="num">${escapeHtml(fmtNum(c.marginal_risk, 3))}</td>
              <td class="num">${escapeHtml(fmtRiskPct(c.component_risk, 2))}</td>
              <td class="num">${escapeHtml(fmtRiskPct(c.percentage_of_total_risk))}</td>
            </tr>`
          )
          .join("")}
        <tr class="risk-subtotal"><td>All factors</td><td></td><td></td>
          <td class="num">${escapeHtml(fmtRiskPct(factorTotal, 2))}</td>
          <td class="num">${escapeHtml(fmtRiskPct(r.factor_variance_share))}</td></tr>
        <tr><td>Specific (stock-specific)</td><td class="num">—</td><td class="num">—</td>
          <td class="num">${escapeHtml(fmtRiskPct(specific.component_risk, 2))}</td>
          <td class="num">${escapeHtml(fmtRiskPct(specific.percentage_of_total_risk))}</td></tr>
        <tr class="risk-total"><td>Total</td><td></td><td></td>
          <td class="num">${escapeHtml(fmtRiskPct(r.total_volatility, 2))}</td><td class="num">100.0%</td></tr>
      </tbody></table></div>`;

    const holdingTable = `<h3 class="risk-sub">By holding</h3>
      <div class="table-scroll"><table class="table risk-table" id="risk-holdings"><thead><tr>
        <th>Symbol</th><th class="num">Weight</th><th class="num">Marginal</th><th class="num">Component</th><th class="num">% of risk</th><th class="num">Specific vol</th>
      </tr></thead><tbody>
        ${
          holdingRows.length
            ? holdingRows
                .map(
                  (c) => `<tr>
                    <td><strong>${escapeHtml(c.symbol)}</strong></td>
                    <td class="num">${escapeHtml(fmtRiskPct(c.portfolio_weight))}</td>
                    <td class="num">${escapeHtml(fmtNum(c.marginal_risk, 3))}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(c.component_risk, 2))}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(c.percentage_of_total_risk))}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(c.specific_volatility))}</td>
                  </tr>`
                )
                .join("")
            : `<tr><td colspan="6" class="meta">No holding could be modeled.</td></tr>`
        }
        <tr class="risk-total"><td>Total</td><td></td><td></td>
          <td class="num">${escapeHtml(fmtRiskPct(holdingTotal, 2))}</td><td class="num">100.0%</td><td></td></tr>
      </tbody></table></div>
      <p class="hint">Weights are market value over NAV including cash; shorts are negative. Marginal is the change in total volatility per unit of weight (or exposure); component is its contribution in volatility points. Closed (zero-quantity) positions are not part of the book's risk.</p>`;

    const unmodeledHtml = `<h3 class="risk-sub">Unmodeled holdings</h3>
      ${
        unmodeled.length
          ? `<div class="table-scroll"><table class="table" id="risk-unmodeled"><thead><tr><th>Symbol</th><th class="num">Weight</th><th>Reason</th></tr></thead><tbody>
              ${unmodeled
                .map(
                  (u) => `<tr>
                    <td><strong>${escapeHtml(u.symbol)}</strong></td>
                    <td class="num">${escapeHtml(u.weight == null ? "unknown" : fmtRiskPct(u.weight))}</td>
                    <td>${escapeHtml(u.reason)}${u.detail ? `<div class="meta">${escapeHtml(u.detail)}</div>` : ""}</td>
                  </tr>`
                )
                .join("")}
            </tbody></table></div>
            <p class="hint">These holdings are outside the risk numbers above; coverage counts their weight as unmodeled.</p>`
          : `<div class="meta">None: every open holding is modeled.</div>`
      }`;

    const lowConfidenceHtml = `<h3 class="risk-sub">Low-confidence holdings</h3>
      ${
        lowConfidence.length
          ? `<div class="table-scroll"><table class="table" id="risk-low-confidence"><thead><tr><th>Symbol</th><th>Reason</th></tr></thead><tbody>
              ${lowConfidence
                .map(
                  (l) => `<tr>
                    <td><strong>${escapeHtml(l.symbol)}</strong></td>
                    <td>${escapeHtml(l.reason)}${l.detail ? `<div class="meta">${escapeHtml(l.detail)}</div>` : ""}</td>
                  </tr>`
                )
                .join("")}
            </tbody></table></div>
            <p class="hint">These holdings are modeled and included above, but their numbers rest on weaker inputs.</p>`
          : `<div class="meta">None.</div>`
      }`;

    const disclosures = `<h3 class="risk-sub">Disclosures and limitations</h3>
      <ul class="risk-disclosures" id="risk-disclosures">
        ${(r.disclosures || []).map((d) => `<li>${escapeHtml(d)}</li>`).join("")}
      </ul>`;

    return `${stats}${modelLine}${factorTable}${holdingTable}${unmodeledHtml}${lowConfidenceHtml}${disclosures}`;
  }

  // Batch 3 sections below the Risk panel: active risk against the benchmark
  // and realized attribution. Each loads its own route when the view renders.
  const ACTIVE_RISK_ROUTE = "/v1/portfolios/current/active-risk";
  const ATTRIBUTION_ROUTE = "/v1/portfolios/current/factor-attribution";
  const MAX_BUILD_WAITS = 60;

  // While another request (often the Risk panel's) is still estimating the
  // risk model for the book's date, these routes answer 503 with Retry-After.
  // Wait as told and ask again, while the panel is still on screen.
  async function fetchRiskRoute(path, panel, onWait) {
    for (let attempt = 0; ; attempt += 1) {
      try {
        return await api(path);
      } catch (err) {
        const wait = Number(err.retryAfter);
        if (err.status !== 503 || !(wait > 0) || attempt >= MAX_BUILD_WAITS || !panel.isConnected) {
          throw err;
        }
        onWait(wait);
        await new Promise((resolve) => setTimeout(resolve, wait * 1000));
      }
    }
  }

  function buildWaitLine(what, wait) {
    return `<div class="meta">${escapeHtml(what)} The risk model for this date is still being estimated; asking again in ${escapeHtml(wait)} s.</div>`;
  }

  function sectionErrorHtml(err, retryId) {
    return `<div class="risk-error">${escapeHtml(err.message)}</div>
      <div class="actions"><button type="button" class="btn" id="${retryId}">Retry</button></div>`;
  }

  const ILLUSTRATIVE_BADGE = `<span class="badge badge-warn">Illustrative: synthetic prices</span>`;

  async function loadActiveRisk(panel) {
    const body = panel.querySelector("#active-risk-body");
    const badge = panel.querySelector("#active-risk-badge");
    const loading = "Loading active risk…";
    badge.innerHTML = "";
    body.innerHTML = `<div class="meta">${loading}</div>`;
    let report;
    try {
      report = await fetchRiskRoute(ACTIVE_RISK_ROUTE, panel, (wait) => {
        body.innerHTML = buildWaitLine(loading, wait);
      });
    } catch (err) {
      if (err.status === 404) {
        body.innerHTML = empty("Import a CSV to see risk.");
        return;
      }
      body.innerHTML = sectionErrorHtml(err, "active-risk-retry");
      body.querySelector("#active-risk-retry").onclick = () => loadActiveRisk(panel);
      return;
    }
    if (report.illustrative) badge.innerHTML = ILLUSTRATIVE_BADGE;
    body.innerHTML = activeRiskHtml(report);
  }

  // Left offset and width, in % of the track, of a bar from zero (the
  // track's middle) to `value`, on a scale where `max` fills half the track.
  function barGeometry(value, max) {
    const half = (Math.min(Math.abs(Number(value) || 0), max) / max) * 50;
    return Number(value) < 0 ? { left: 50 - half, width: half } : { left: 50, width: half };
  }

  function barSpan(cls, value, max) {
    const { left, width } = barGeometry(value, max);
    return `<span class="xbar ${cls}" style="left:${left.toFixed(2)}%;width:${width.toFixed(2)}%;"></span>`;
  }

  function exposureBarsHtml(rows) {
    const max = Math.max(
      1e-9,
      ...rows.flatMap((c) => [Math.abs(Number(c.book_exposure) || 0), Math.abs(Number(c.benchmark_exposure) || 0)])
    );
    return `<div class="xbars" id="active-exposure-bars">
      <div class="xbar-row xbar-head">
        <div>Factor</div>
        <div class="xbar-legend"><span><i class="xbar-key xbar-book"></i>Book</span><span><i class="xbar-key xbar-bench"></i>Benchmark</span></div>
        <div class="num">Active</div>
      </div>
      ${rows
        .map(
          (c) => `<div class="xbar-row" title="${escapeHtml(
            `${c.factor_name || c.factor_code}: book ${fmtNum(c.book_exposure)}, benchmark ${fmtNum(c.benchmark_exposure)}, active ${fmtNum(c.active_exposure)}; ${fmtRiskPct(c.percentage_of_tracking_error)} of tracking error`
          )}">
            <div class="xbar-name">${escapeHtml(c.factor_name || c.factor_code)}
              <div class="meta">${escapeHtml(fmtNum(c.book_exposure))} vs ${escapeHtml(fmtNum(c.benchmark_exposure))}</div></div>
            <div class="xbar-track" aria-hidden="true">
              ${barSpan("xbar-book", c.book_exposure, max)}
              ${barSpan("xbar-bench", c.benchmark_exposure, max)}
            </div>
            <div class="num xbar-active">${escapeHtml(fmtSigned(c.active_exposure))}</div>
          </div>`
        )
        .join("")}
    </div>
    <p class="hint">Standardized exposures; bars run left (negative) or right (positive) from zero, on a scale where ±${escapeHtml(fmtNum(max))} fills the track. Active is book minus benchmark. Sorted by size of active exposure.</p>`;
  }

  // A return as a percentage, without a "-0.00%" for a tiny negative.
  function fmtRet(value, digits = 2) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    const n = Number(value);
    return fmtRiskPct(Math.abs(n) < 0.5 * 10 ** -(digits + 2) ? 0 : n, digits);
  }

  function fmtSigned(value, digits = 2) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    const n = Number(value);
    return `${n > 0 ? "+" : ""}${n.toFixed(digits)}`;
  }

  function unmodeledRowsHtml(rows, side) {
    return rows
      .map(
        (u) => `<tr>
          <td><strong>${escapeHtml(u.symbol)}</strong></td>
          <td>${escapeHtml(side)}</td>
          <td class="num">${escapeHtml(u.weight == null ? "unknown" : fmtRiskPct(u.weight))}</td>
          <td>${escapeHtml(u.reason)}${u.detail ? `<div class="meta">${escapeHtml(u.detail)}</div>` : ""}</td>
        </tr>`
      )
      .join("");
  }

  function coverageGapsHtml(prefix, unmodeled, benchmarkUnmodeled, lowConfidence) {
    const gaps = unmodeled.length + benchmarkUnmodeled.length;
    const unmodeledHtml = gaps
      ? `<div class="table-scroll"><table class="table" id="${prefix}-unmodeled"><thead><tr><th>Symbol</th><th>Side</th><th class="num">Weight</th><th>Reason</th></tr></thead><tbody>
          ${unmodeledRowsHtml(unmodeled, "Book")}${unmodeledRowsHtml(benchmarkUnmodeled, "Benchmark")}
        </tbody></table></div>`
      : `<div class="meta">None: every holding and benchmark name is modeled.</div>`;
    const lowHtml = lowConfidence.length
      ? `<div class="meta" id="${prefix}-low-confidence" style="margin-top:.4rem;">Low confidence: ${lowConfidence
          .map((l) => `<strong>${escapeHtml(l.symbol)}</strong> (${escapeHtml(l.reason)})`)
          .join(", ")}</div>`
      : "";
    return `<h3 class="risk-sub">Unmodeled holdings</h3>${unmodeledHtml}${lowHtml}`;
  }

  function disclosureListHtml(id, notes) {
    return `<h3 class="risk-sub">Disclosures and limitations</h3>
      <ul class="risk-disclosures" id="${id}">
        ${notes.map((d) => `<li>${escapeHtml(d)}</li>`).join("")}
      </ul>`;
  }

  function activeRiskHtml(r) {
    const version = r.model_version || {};
    const bench = r.benchmark || {};
    const factorRows = [...(r.factor_contributions || [])].sort(
      (a, b) => Math.abs(b.active_exposure) - Math.abs(a.active_exposure)
    );
    const top = r.top_contributors || [];

    const stats = `<div class="grid-3">
      <div class="stat"><div class="label">Tracking error</div><div class="value">${escapeHtml(fmtRiskPct(r.tracking_error))}</div><div class="meta">predicted, annualized</div></div>
      <div class="stat"><div class="label">Factor / specific</div><div class="value">${escapeHtml(fmtRiskPct(r.factor_variance_share, 0))} / ${escapeHtml(fmtRiskPct(r.specific_variance_share, 0))}</div><div class="meta">share of tracking variance</div></div>
      <div class="stat"><div class="label">Active coverage</div><div class="value">${escapeHtml(fmtRiskPct(r.active_coverage, 0))}</div><div class="meta">of gross active weight modeled</div></div>
    </div>`;

    const benchmarkNote = `<p class="callout" id="active-benchmark">
      <strong>${escapeHtml(bench.label || "Benchmark")}</strong>
      (${escapeHtml(bench.constituent_count ?? "—")} names, ${escapeHtml(bench.weighting === "market_cap" ? "cap-weighted" : bench.weighting || "—")}).
      ${escapeHtml(bench.disclosure || "")}
    </p>`;

    const modelLine = `<div class="meta" style="margin-top:.6rem;">
      Model ${escapeHtml(version.name || "—")} for ${escapeHtml(r.effective_date || version.effective_date || "—")}
      · ${escapeHtml(r.price_source || "—")} prices
      · cash ${escapeHtml(fmtRiskPct(r.cash_weight))} of NAV, an underweight against the fully invested benchmark
      · contributions ${r.reconciled ? "reconcile" : "do not reconcile"} to tracking error
    </div>`;

    const bars = `<h3 class="risk-sub">Exposure: book vs benchmark</h3>${
      factorRows.length ? exposureBarsHtml(factorRows) : `<div class="meta">No factor exposures.</div>`
    }`;

    const topTable = `<h3 class="risk-sub">Holdings driving active risk</h3>
      <div class="table-scroll"><table class="table risk-table" id="active-top-holdings"><thead><tr>
        <th>Symbol</th><th class="num">Book</th><th class="num">Benchmark</th><th class="num">Active</th><th class="num">Component</th><th class="num">% of TE</th>
      </tr></thead><tbody>
        ${
          top.length
            ? top
                .map(
                  (h) => `<tr>
                    <td><strong>${escapeHtml(h.symbol)}</strong>${
                      !h.held ? `<div class="meta">not held</div>` : !h.in_benchmark ? `<div class="meta">not in benchmark</div>` : ""
                    }</td>
                    <td class="num">${escapeHtml(fmtRiskPct(h.portfolio_weight))}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(h.benchmark_weight))}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(h.active_weight))}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(h.component_risk, 2))}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(h.percentage_of_tracking_error))}</td>
                  </tr>`
                )
                .join("")
            : `<tr><td colspan="6" class="meta">No holding could be modeled.</td></tr>`
        }
      </tbody></table></div>
      <p class="hint">Largest contributions to tracking error first. Active weight is the book's weight minus the benchmark's; a benchmark name the book doesn't hold is an underweight. Component is the contribution to tracking error in volatility points.</p>`;

    return `${stats}${benchmarkNote}${modelLine}${bars}${topTable}${coverageGapsHtml(
      "active",
      r.unmodeled || [],
      r.benchmark_unmodeled || [],
      r.low_confidence || []
    )}${disclosureListHtml("active-disclosures", r.disclosures || [])}`;
  }

  function setUpAttribution(panel) {
    const picker = panel.querySelector("#attribution-picker");
    const form = panel.querySelector("#attribution-custom");
    const choose = (period) => {
      picker.querySelectorAll("[data-period]").forEach((btn) => {
        const on = btn.dataset.period === period;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", String(on));
      });
      form.hidden = period !== "custom";
    };
    picker.querySelectorAll("[data-period]").forEach((btn) => {
      btn.onclick = () => {
        choose(btn.dataset.period);
        if (btn.dataset.period === "custom") {
          form.querySelector("#attr-start").focus();
          return;
        }
        loadAttribution(panel, { period: btn.dataset.period });
      };
    });
    form.onsubmit = (event) => {
      event.preventDefault();
      const params = { start_date: form.querySelector("#attr-start").value };
      const end = form.querySelector("#attr-end").value;
      if (end) params.end_date = end;
      loadAttribution(panel, params);
    };
    loadAttribution(panel, { period: "mtd" });
  }

  async function loadAttribution(panel, params) {
    const body = panel.querySelector("#attribution-body");
    const badge = panel.querySelector("#attribution-badge");
    // A later pick supersedes an earlier one still loading.
    const token = String(Number(panel.dataset.request || 0) + 1);
    panel.dataset.request = token;
    const stale = () => panel.dataset.request !== token;
    const loading = "Loading attribution…";
    badge.innerHTML = "";
    body.innerHTML = `<div class="meta">${loading}</div>`;
    let report;
    try {
      report = await fetchRiskRoute(`${ATTRIBUTION_ROUTE}?${new URLSearchParams(params)}`, panel, (wait) => {
        if (!stale()) body.innerHTML = buildWaitLine(loading, wait);
      });
    } catch (err) {
      if (stale()) return;
      if (err.status === 404) {
        body.innerHTML = empty("Import a CSV to see risk.");
        return;
      }
      body.innerHTML = sectionErrorHtml(err, "attribution-retry");
      body.querySelector("#attribution-retry").onclick = () => loadAttribution(panel, params);
      return;
    }
    if (stale()) return;
    if (report.illustrative) badge.innerHTML = ILLUSTRATIVE_BADGE;
    // Start the custom dates from the period on screen.
    const start = panel.querySelector("#attr-start");
    const end = panel.querySelector("#attr-end");
    if (!start.value) start.value = report.period?.first_day || "";
    if (!end.value) end.value = report.period?.last_day || "";
    body.innerHTML = attributionHtml(report);
  }

  // The API's held-weights disclosure opens with this; it is shown beside the
  // snapshots it describes rather than in the list at the bottom.
  const WEIGHTS_DISCLOSURE_PREFIX = "Weights:";

  function attributionHtml(r) {
    const version = r.model_version || {};
    const period = r.period || {};
    const legs = { book: r.book || {}, benchmark: r.benchmark_attribution || {}, active: r.active || {} };
    const byCode = (leg) => Object.fromEntries((legs[leg].factors || []).map((f) => [f.factor_code, f]));
    const bench = byCode("benchmark");
    const active = byCode("active");
    const factors = [...(legs.book.factors || [])].sort(
      (a, b) => Math.abs(b.contribution) - Math.abs(a.contribution)
    );
    const notes = r.disclosures || [];
    const weightsNote = notes.find((d) => d.startsWith(WEIGHTS_DISCLOSURE_PREFIX));
    const otherNotes = notes.filter((d) => d !== weightsNote);

    const label = `<p class="callout" id="attribution-label">${escapeHtml(r.label || "Realized attribution, not predicted risk")}</p>`;

    const periodLine = `<div class="meta">
      ${escapeHtml((period.kind || "").toUpperCase())}: ${escapeHtml(period.first_day || "—")} to ${escapeHtml(period.last_day || "—")}
      · ${escapeHtml(period.trading_days ?? "—")} trading days
      · model window ${escapeHtml(period.window_first_date || "—")} to ${escapeHtml(period.window_last_date || "—")}
      · model ${escapeHtml(version.name || "—")} · ${escapeHtml(r.price_source || "—")} prices
      · daily returns ${escapeHtml(r.linking === "carino" ? "Carino-linked" : r.linking || "linked")}
    </div>`;

    const stats = `<div class="grid-3" style="margin-top:.6rem;">
      <div class="stat"><div class="label">Book</div><div class="value">${escapeHtml(fmtRet(legs.book.realized))}</div><div class="meta">realized over the period</div></div>
      <div class="stat"><div class="label">Benchmark</div><div class="value">${escapeHtml(fmtRet(legs.benchmark.realized))}</div><div class="meta">${escapeHtml(r.benchmark?.label || "benchmark")}</div></div>
      <div class="stat"><div class="label">Active</div><div class="value">${escapeHtml(fmtRet(legs.active.realized))}</div><div class="meta">book minus benchmark</div></div>
    </div>`;

    const cell = (f) => `<td class="num">${escapeHtml(fmtNum(f?.exposure))}</td><td class="num">${escapeHtml(fmtRet(f?.contribution))}</td>`;
    const totals = (cls, name, key) => `<tr class="${cls}"><td>${escapeHtml(name)}</td>
      ${["book", "benchmark", "active"].map((leg) => `<td></td><td class="num">${escapeHtml(fmtRet(legs[leg][key]))}</td>`).join("")}</tr>`;
    const table = `<h3 class="risk-sub">By factor</h3>
      <div class="table-scroll"><table class="table risk-table attr-table" id="attribution-table"><thead>
        <tr><th rowspan="2">Factor</th><th colspan="2" class="attr-group">Book</th><th colspan="2" class="attr-group">Benchmark</th><th colspan="2" class="attr-group">Active</th></tr>
        <tr>${'<th class="num">Exposure</th><th class="num">Contribution</th>'.repeat(3)}</tr>
      </thead><tbody>
        ${factors
          .map(
            (f) => `<tr><td>${escapeHtml(f.factor_name || f.factor_code)}</td>${cell(f)}${cell(bench[f.factor_code])}${cell(active[f.factor_code])}</tr>`
          )
          .join("")}
        ${totals("risk-subtotal", "All factors", "factor_total")}
        ${totals("", "Specific (stock-specific)", "specific")}
        ${totals("risk-subtotal", "Explained", "explained")}
        ${totals("", "Residual (unexplained)", "residual")}
        ${totals("risk-total", "Realized", "realized")}
      </tbody></table></div>
      <p class="hint">Contributions are returns as a share of NAV over the period; exposures are averaged over its days. Factors + specific + residual = realized, for each column.</p>`;

    const chart = `<h3 class="risk-sub">Over the period (book, cumulative)</h3>${attributionChartHtml(
      cumulativeAttribution(r.daily || [], "book"),
      period
    )}`;

    const snapshots = r.snapshots || [];
    const weights = `<h3 class="risk-sub">Weights used</h3>
      ${
        snapshots.length
          ? `<div class="table-scroll"><table class="table" id="attribution-snapshots"><thead><tr><th>Snapshot</th><th>Held</th><th class="num">Days</th><th class="num">Coverage</th></tr></thead><tbody>
              ${snapshots
                .map(
                  (s) => `<tr>
                    <td><strong>${escapeHtml(s.as_of)}</strong>${s.current ? `<div class="meta">current book</div>` : ""}</td>
                    <td>${escapeHtml(s.first_day)} to ${escapeHtml(s.last_day)}${
                      s.days_before_as_of ? `<div class="meta">${escapeHtml(s.days_before_as_of)} days before this snapshot existed</div>` : ""
                    }</td>
                    <td class="num">${escapeHtml(s.days)}</td>
                    <td class="num">${escapeHtml(fmtRiskPct(s.coverage, 0))}</td>
                  </tr>`
                )
                .join("")}
            </tbody></table></div>`
          : `<div class="meta">No snapshot covered the period.</div>`
      }
      ${weightsNote ? `<p class="hint" id="attribution-weights-note">${escapeHtml(weightsNote)}</p>` : ""}`;

    return `${label}${periodLine}${stats}${table}${chart}${weights}${coverageGapsHtml(
      "attribution",
      r.unmodeled || [],
      r.benchmark_unmodeled || [],
      r.low_confidence || []
    )}${disclosureListHtml("attribution-disclosures", otherNotes)}`;
  }

  // Cumulative realized, explained and residual after each day, each prefix
  // Carino-linked as the API links the whole period, so explained + residual
  // equals realized at every point and the last point matches the table.
  function cumulativeAttribution(daily, leg) {
    const points = [{ realized: 0, explained: 0, residual: 0 }];
    let logSum = 0;
    let explained = 0;
    let residual = 0;
    for (const day of daily) {
      const d = day[leg] || {};
      const r = Number(d.realized) || 0;
      const k = r === 0 ? 1 : Math.log1p(r) / r;
      logSum += Math.log1p(r);
      explained += k * (Number(d.explained) || 0);
      residual += k * (Number(d.residual) || 0);
      const total = Math.expm1(logSum);
      const bigK = total === 0 ? 1 : Math.log1p(total) / total;
      points.push({ date: day.date, realized: total, explained: explained / bigK, residual: residual / bigK });
    }
    return points;
  }

  const ATTRIBUTION_SERIES = [
    ["realized", "Realized"],
    ["explained", "Explained (factors + specific)"],
    ["residual", "Residual"],
  ];

  function attributionChartHtml(points, period) {
    if (points.length < 2) return `<div class="meta">No trading days in the period.</div>`;
    const width = 600;
    const height = 160;
    const pad = 6;
    const values = points.flatMap((p) => [p.realized, p.explained, p.residual]);
    let lo = Math.min(0, ...values);
    let hi = Math.max(0, ...values);
    if (hi - lo < 1e-6) {
      hi += 0.0005;
      lo -= 0.0005;
    }
    const x = (i) => (i / (points.length - 1)) * width;
    const y = (v) => pad + ((hi - v) / (hi - lo)) * (height - 2 * pad);
    const last = points[points.length - 1];
    const lines = ATTRIBUTION_SERIES.map(
      ([key]) =>
        `<polyline class="attr-line attr-${key}" points="${points
          .map((p, i) => `${x(i).toFixed(1)},${y(p[key]).toFixed(1)}`)
          .join(" ")}" />`
    ).join("");
    const summary = ATTRIBUTION_SERIES.map(([key, name]) => `${name} ${fmtRet(last[key])}`).join(", ");
    return `<ul class="attr-legend">
        ${ATTRIBUTION_SERIES.map(
          ([key, name]) => `<li><i class="attr-key attr-${key}"></i>${escapeHtml(name)} <strong>${escapeHtml(fmtRet(last[key]))}</strong></li>`
        ).join("")}
      </ul>
      <div class="attr-chart-wrap">
        <svg class="attr-chart" id="attribution-chart" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img"
          aria-label="${escapeHtml(`Cumulative book return over the period: ${summary}`)}">
          <line class="attr-zero" x1="0" x2="${width}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}" />
          ${lines}
        </svg>
        <span class="attr-axis attr-axis-top">${escapeHtml(fmtRiskPct(hi, 1))}</span>
        <span class="attr-axis attr-axis-bottom">${escapeHtml(fmtRiskPct(lo, 1))}</span>
      </div>
      <div class="attr-dates meta"><span>${escapeHtml(period.first_day || "")}</span><span>${escapeHtml(period.last_day || "")}</span></div>`;
  }

  async function renderResearch() {
    const root = document.getElementById("view-research");
    root.innerHTML = `<div class="grid-2">
      <div class="panel">
        <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Upload</h2>
        <div class="form-row field"><label for="doc-title">Title</label><input id="doc-title" /></div>
        <div class="form-row field"><label for="doc-file">File (md / txt / csv / pdf)</label><input id="doc-file" type="file" /></div>
        <div class="actions"><button type="button" class="btn-primary" id="upload-doc">Upload private document</button></div>
      </div>
      <div class="panel">
        <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Search</h2>
        <div class="form-row field"><label for="doc-q">Query</label><input id="doc-q" placeholder="earnings, ACME…" /></div>
        <div class="actions"><button type="button" class="btn" id="search-doc">Search</button></div>
        <div id="search-hits" class="list" style="margin-top:.85rem;"></div>
      </div>
      <div class="panel" style="grid-column:1 / -1;">
        <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Library</h2>
        <div id="doc-list" class="list"></div>
      </div>
    </div>`;

    async function loadDocs() {
      const docs = await api("/v1/research/documents");
      const list = root.querySelector("#doc-list");
      if (!docs.length) {
        list.innerHTML = empty("No private documents in this workspace.");
        return;
      }
      list.innerHTML = docs
        .map(
          (d) => `<article class="row">
            <strong>${escapeHtml(d.title)}</strong>
            <div class="meta">${escapeHtml(d.filename)} · ${escapeHtml(d.kind)} · ${escapeHtml(d.size_bytes)} bytes</div>
            <div class="mono">${escapeHtml((d.extracted_text || "").slice(0, 220))}${(d.extracted_text || "").length > 220 ? "…" : ""}</div>
            <div class="actions"><button type="button" class="btn-danger" data-del="${escapeHtml(d.id)}">Delete</button></div>
          </article>`
        )
        .join("");
      list.querySelectorAll("[data-del]").forEach((btn) => {
        btn.onclick = async () => {
          await api(`/v1/research/documents/${btn.dataset.del}`, { method: "DELETE" });
          setStatus("Document deleted", "ok");
          await loadDocs();
        };
      });
    }

    root.querySelector("#upload-doc").onclick = async () => {
      const file = root.querySelector("#doc-file").files[0];
      if (!file) {
        setStatus("Choose a file first", "error");
        return;
      }
      const body = new FormData();
      body.append("file", file);
      const title = root.querySelector("#doc-title").value.trim();
      if (title) body.append("title", title);
      try {
        await api("/v1/research/documents", { method: "POST", body });
        setStatus("Uploaded", "ok");
        await loadDocs();
      } catch (err) {
        setStatus(err.message, "error");
      }
    };

    root.querySelector("#search-doc").onclick = async () => {
      const q = root.querySelector("#doc-q").value.trim();
      const hitsEl = root.querySelector("#search-hits");
      if (!q) return;
      const hits = await api(`/v1/research/search?q=${encodeURIComponent(q)}`);
      hitsEl.innerHTML = hits.length
        ? hits
            .map(
              (h) => `<article class="row"><strong>${escapeHtml(h.document.title)}</strong><div class="meta">${escapeHtml(h.snippet)}</div></article>`
            )
            .join("")
        : empty("No matches.");
    };

    await loadDocs();
  }

  async function renderWorkbench() {
    const root = document.getElementById("view-workbench");
    const today = new Date().toISOString().slice(0, 10);
    root.innerHTML = `<div class="stack">
      <div class="panel">
        <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Run research</h2>
        <p class="hint" style="margin:0 0 .85rem;">Starts the multi-agent desk for one symbol, using your current book when available. Runs can take several minutes.</p>
        <div class="grid-2">
          <div class="form-row field"><label for="run-symbol">Symbol</label><input id="run-symbol" placeholder="NVDA" /></div>
          <div class="form-row field"><label for="run-date">Trade date</label><input id="run-date" type="date" value="${today}" /></div>
        </div>
        <div class="actions">
          <button type="button" class="btn-primary" id="start-run">Run research</button>
          <button type="button" class="btn" id="goto-learn-more">Try Learn More</button>
        </div>
        <div id="run-progress" class="meta" style="margin-top:.85rem;"></div>
      </div>
      <div class="grid-2">
        <div class="panel">
          <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Analysis runs</h2>
          <div id="runs" class="list"></div>
        </div>
        <div class="panel">
          <h2 style="margin:0 0 .75rem;font-family:var(--font-display);font-size:1.25rem;">Theses</h2>
          <div id="theses" class="list"></div>
          <div id="thesis-result" class="meta" style="margin-top:.75rem;"></div>
        </div>
      </div>
    </div>`;

    root.querySelector("#goto-learn-more")?.addEventListener("click", async () => {
      try {
        setStatus("Opening Learn More…");
        await api("/v1/knowledge/demo-card", { method: "POST", json: {} });
      } catch (_) {
        /* demo card may already exist */
      }
      await show("intelligence");
    });

    async function createThesisFromRun(runId) {
      const resultEl = root.querySelector("#thesis-result");
      if (!runId) {
        setStatus("No run selected", "error");
        return;
      }
      try {
        setStatus(`Creating thesis from ${runId}…`);
        resultEl.textContent = "Creating…";
        const created = await api("/v1/theses/from-run", {
          method: "POST",
          json: { run_id: runId, accept: true },
        });
        const rating = created.snapshot?.rating || "—";
        const symbol = created.symbol || "—";
        resultEl.innerHTML = `<strong>${escapeHtml(symbol)}</strong> thesis ${escapeHtml(created.status)} · ${escapeHtml(rating)}<div class="mono">${escapeHtml(created.id || "")}</div>`;
        setStatus(`Thesis saved for ${symbol} (${rating})`, "ok");
        await loadLists();
      } catch (err) {
        resultEl.textContent = err.message;
        setStatus(err.message, "error");
      }
    }

    async function loadLists() {
      const runs = await api("/v1/runs?limit=40");
      const runsEl = root.querySelector("#runs");
      runsEl.innerHTML = runs.length
        ? runs
            .map(
              (r) => `<article class="row">
                <strong>${escapeHtml(r.symbol)}</strong>
                <div class="meta">${escapeHtml(r.trade_date)} · ${escapeHtml(r.status)} · ${escapeHtml(r.final_rating || "no rating")}</div>
                <div class="mono">${escapeHtml(r.id)}</div>
                <div class="actions">
                  <button type="button" class="btn-primary" data-thesis="${escapeHtml(r.id)}" ${r.status === "completed" ? "" : "disabled"}>Create thesis</button>
                </div>
              </article>`
            )
            .join("")
        : empty("No durable runs yet. Use Run research above.");

      runsEl.querySelectorAll("[data-thesis]").forEach((btn) => {
        btn.onclick = () => createThesisFromRun(btn.dataset.thesis);
      });

      const theses = await api("/v1/theses");
      const thesesEl = root.querySelector("#theses");
      thesesEl.innerHTML = theses.length
        ? theses
            .map(
              (t) => `<article class="row">
                <strong>${escapeHtml(t.symbol || t.id)}</strong>
                <div class="meta">${escapeHtml(t.status || "active")} · ${escapeHtml(t.current?.rating || t.current?.executive_summary || t.current_snapshot_id || "—")}</div>
              </article>`
            )
            .join("")
        : empty("No theses yet. Finish a run, then Create thesis.");
    }

    async function pollRun(runId) {
      const progress = root.querySelector("#run-progress");
      let lastSeq = -1;
      const terminal = new Set(["completed", "failed", "cancelled", "partially_completed"]);
      for (let i = 0; i < 180; i += 1) {
        const run = await api(`/v1/runs/${runId}`);
        const events = await api(`/v1/runs/${runId}/events?after_sequence=${lastSeq}`);
        if (events.length) {
          lastSeq = events[events.length - 1].sequence;
          const lines = events.map((e) => `${e.event_type}: ${e.message || ""}`).join(" · ");
          progress.innerHTML = `<div><strong>${escapeHtml(run.status)}</strong> · ${escapeHtml(run.final_rating || "…")}</div><div class="mono">${escapeHtml(lines)}</div>`;
        } else {
          progress.innerHTML = `<div><strong>${escapeHtml(run.status)}</strong></div>`;
        }
        if (terminal.has(run.status)) {
          if (run.status === "completed") {
            setStatus(`Research complete: ${run.symbol} → ${run.final_rating || "done"}`, "ok");
          } else {
            setStatus(run.error || `Run ${run.status}`, "error");
          }
          await loadLists();
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 2000));
      }
      setStatus("Still running — refresh Workbench later", "error");
    }

    root.querySelector("#start-run").onclick = async () => {
      const symbol = root.querySelector("#run-symbol").value.trim().toUpperCase();
      const tradeDate = root.querySelector("#run-date").value;
      const progress = root.querySelector("#run-progress");
      if (!symbol) {
        setStatus("Enter a symbol first", "error");
        return;
      }
      try {
        root.querySelector("#start-run").disabled = true;
        progress.textContent = "Queueing…";
        setStatus(`Starting research for ${symbol}…`);
        const created = await api("/v1/runs/start", {
          method: "POST",
          json: { symbol, trade_date: tradeDate || undefined },
        });
        progress.innerHTML = `<div class="mono">Queued ${escapeHtml(created.id)}</div>`;
        await pollRun(created.id);
      } catch (err) {
        setStatus(err.message, "error");
        progress.textContent = err.message;
      } finally {
        root.querySelector("#start-run").disabled = false;
      }
    };

    await loadLists();
  }

  async function renderJournal() {
    const root = document.getElementById("view-journal");
    const entries = await api("/v1/journal?limit=50");
    root.innerHTML = `<div class="panel list">${
      entries.length
        ? entries
            .map(
              (e) => `<article class="row">
                <strong>${escapeHtml(e.symbol || e.id)}</strong>
                <div class="meta">${escapeHtml(e.decision || e.stance || "entry")} · ${escapeHtml(e.created_at || "")}</div>
                <div>${escapeHtml(e.rationale || e.summary || "")}</div>
              </article>`
            )
            .join("")
        : empty("Journal is empty. Log decisions after accepting a thesis.")
    }</div>`;
  }

  async function renderSettings() {
    const root = document.getElementById("view-settings");
    let me = null;
    let health = null;
    let ready = null;
    let usage = null;
    let controls = null;
    let monHealth = null;
    try {
      me = await api("/v1/workspaces/me");
      health = await fetch("/health").then((r) => r.json());
      ready = await fetch("/health/ready").then((r) => r.json());
      usage = await api("/v1/ops/usage");
      controls = await api("/v1/monitoring/controls");
      monHealth = await api("/v1/monitoring/health");
    } catch (err) {
      setStatus(err.message, "error");
    }
    root.innerHTML = `<div class="panel stack">
      <div>
        <div class="meta">API health</div>
        <div class="mono">${escapeHtml(JSON.stringify(health || { status: "unreachable" }))}</div>
      </div>
      <div>
        <div class="meta">Readiness</div>
        <div class="mono">${escapeHtml(JSON.stringify(ready || { status: "unreachable" }))}</div>
      </div>
      <div>
        <div class="meta">Active workspace</div>
        <div class="mono">${escapeHtml(JSON.stringify(me || { id: workspaceId() }))}</div>
      </div>
      <div>
        <div class="meta">Monitoring</div>
        <div class="actions">
          <button type="button" class="btn-primary" id="toggle-monitoring">${controls && controls.monitoring_enabled === false ? "Enable monitoring" : "Pause monitoring"}</button>
          <button type="button" class="btn" id="settings-monitor-tick">Run monitor tick</button>
        </div>
        <div class="mono" style="margin-top:.5rem;">${escapeHtml(JSON.stringify(monHealth || {}))}</div>
      </div>
      <div>
        <div class="meta">Usage &amp; estimated cost</div>
        <div class="mono">${escapeHtml(JSON.stringify(usage || {}))}</div>
      </div>
      <div>
        <div class="meta">Factor exposures (Batch 1)</div>
        <div class="actions">
          <button type="button" class="btn" id="load-factors">Load factor exposures</button>
        </div>
        <div id="factor-exposures" class="mono" style="margin-top:.5rem;"></div>
      </div>
      <p class="hint">Core journeys use the durable /v1 API. Auth (Phase 4) will replace the workspace header.</p>
    </div>`;
    root.querySelector("#toggle-monitoring")?.addEventListener("click", async () => {
      try {
        const enabled = !(controls && controls.monitoring_enabled === false);
        await api("/v1/monitoring/controls", {
          method: "PUT",
          json: { monitoring_enabled: !enabled },
        });
        await renderSettings();
      } catch (err) {
        setStatus(err.message, "error");
      }
    });
    root.querySelector("#settings-monitor-tick")?.addEventListener("click", async () => {
      try {
        await api("/v1/monitoring/tick", { method: "POST", json: {} });
        await renderSettings();
      } catch (err) {
        setStatus(err.message, "error");
      }
    });
    root.querySelector("#load-factors")?.addEventListener("click", async () => {
      const el = root.querySelector("#factor-exposures");
      try {
        setStatus("Loading factor exposures…");
        const report = await api("/v1/portfolios/current/factor-exposures");
        const top = (report.exposures || [])
          .filter((e) => e.category === "style" || e.category === "market")
          .slice(0, 12)
          .map((e) => `${e.factor_code}: ${Number(e.portfolio_exposure).toFixed(2)}`)
          .join(" · ");
        el.textContent = `coverage ${(report.coverage * 100).toFixed(0)}% · ${top || "no style exposures"}`;
        setStatus("Factor exposures ready", "ok");
      } catch (err) {
        el.textContent = err.message;
        setStatus(err.message, "error");
      }
    });
  }

  const RENDERERS = {
    intelligence: renderIntelligence,
    portfolio: renderPortfolio,
    research: renderResearch,
    workbench: renderWorkbench,
    journal: renderJournal,
    settings: renderSettings,
  };

  async function show(name) {
    view = name;
    const [title, sub] = META[name];
    els.title.textContent = title;
    els.sub.textContent = sub;
    els.nav.querySelectorAll("button").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === name);
    });
    document.querySelectorAll(".view").forEach((section) => {
      const active = section.id === `view-${name}`;
      section.hidden = !active;
      section.classList.toggle("active", active);
    });
    try {
      setStatus("Loading…");
      await RENDERERS[name]();
      setStatus("Ready", "ok");
    } catch (err) {
      document.getElementById(`view-${name}`).innerHTML = `<div class="panel">${empty(err.message)}</div>`;
      setStatus(err.message, "error");
    }
  }

  function fmtMoney(value) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    return new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 0 }).format(Number(value));
  }

  function fmtPct(value) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    const n = Number(value);
    return `${n <= 1 ? (n * 100).toFixed(0) : n.toFixed(0)}%`;
  }

  els.workspace.value = localStorage.getItem(STORAGE_KEY) || "ws_local";
  els.workspace.addEventListener("change", () => {
    localStorage.setItem(STORAGE_KEY, workspaceId());
    show(view);
  });
  els.refresh.addEventListener("click", () => show(view));
  els.nav.addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-view]");
    if (btn) show(btn.dataset.view);
  });

  show("workbench");
})();
