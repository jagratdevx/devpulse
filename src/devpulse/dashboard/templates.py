"""HTML template for the DevPulse dashboard.

The page is a single self-contained HTML document (inline CSS + vanilla
JS, no external assets) which receives its data as JSON embedded in a
``<script type="application/json">`` block.
"""

from __future__ import annotations

import json
from typing import Any

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DevPulse Dashboard</title>
<style>
  :root {
    --bg: #0f1420; --panel: #171e2e; --ink: #e6ebf4; --muted: #8b98b3;
    --accent: #4da3ff; --accent2: #9d7bff; --ok: #3ecf8e; --warn: #ffcc66;
    --grid: #232c42; --radius: 12px;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--ink);
         font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  header { padding: 24px 32px 8px; display: flex; align-items: baseline; gap: 16px; }
  h1 { margin: 0; font-size: 22px; letter-spacing: .3px; }
  header .sub { color: var(--muted); font-size: 13px; }
  main { padding: 16px 32px 48px; display: grid; gap: 16px;
         grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); }
  .card { background: var(--panel); border: 1px solid var(--grid);
          border-radius: var(--radius); padding: 18px 20px; }
  .card h2 { margin: 0 0 12px; font-size: 13px; text-transform: uppercase;
             letter-spacing: .8px; color: var(--muted); font-weight: 600; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 12px; }
  .kpi { background: var(--panel); border: 1px solid var(--grid); border-radius: var(--radius);
         padding: 14px 18px; }
  .kpi .value { font-size: 24px; font-weight: 700; }
  .kpi .label { color: var(--muted); font-size: 12px; margin-top: 2px; }
  .kpi.accent .value { color: var(--accent); }
  .kpi.ok .value { color: var(--ok); }
  .kpi.warn .value { color: var(--warn); }
  .bar-row { display: grid; grid-template-columns: 92px 1fr 76px; gap: 10px;
             align-items: center; margin: 6px 0; font-size: 13px; }
  .bar-row .name { color: var(--ink); white-space: nowrap; overflow: hidden;
                   text-overflow: ellipsis; }
  .bar-row .num { color: var(--muted); text-align: right; font-variant-numeric: tabular-nums; }
  .bar-track { background: var(--grid); border-radius: 6px; height: 14px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 6px;
              background: linear-gradient(90deg, var(--accent), var(--accent2)); }
  svg { width: 100%; height: 180px; display: block; }
  .axis { fill: var(--muted); font-size: 10px; }
  .trend-change { font-size: 15px; font-weight: 600; }
  .up { color: var(--ok); } .down { color: #ff7b72; }
  footer { padding: 0 32px 24px; color: var(--muted); font-size: 12px; }
</style>
</head>
<body>
<header>
  <h1>DevPulse</h1>
  <span class="sub" id="generated"></span>
</header>
<main>
  <section class="kpis" style="grid-column: 1 / -1;">
    <div class="kpi accent"><div class="value" id="kpi-total">-</div><div class="label">Hours (last 7d)</div></div>
    <div class="kpi"><div class="value" id="kpi-sessions">-</div><div class="label">Sessions (all time)</div></div>
    <div class="kpi ok"><div class="value" id="kpi-streak">-</div><div class="label">Current streak (days)</div></div>
    <div class="kpi warn"><div class="value" id="kpi-longest">-</div><div class="label">Longest streak (days)</div></div>
    <div class="kpi"><div class="value" id="kpi-projects">-</div><div class="label">Projects</div></div>
    <div class="kpi"><div class="value" id="kpi-languages">-</div><div class="label">Languages</div></div>
  </section>

  <section class="card">
    <h2>Daily activity (last 14 days, hours)</h2>
    <div id="daily-chart"></div>
  </section>

  <section class="card">
    <h2>Weekly activity (last 8 ISO weeks, hours)</h2>
    <div id="weekly-chart"></div>
  </section>

  <section class="card">
    <h2>Project distribution</h2>
    <div id="project-bars"></div>
  </section>

  <section class="card">
    <h2>Language distribution</h2>
    <div id="language-bars"></div>
  </section>

  <section class="card">
    <h2>Productivity trend (rolling 7-day windows)</h2>
    <div id="trend"></div>
  </section>
</main>
<footer>DevPulse local dashboard - data stays on this machine.</footer>

<script type="application/json" id="devpulse-data">__DATA_JSON__</script>
<script>
"use strict";
const DATA = JSON.parse(document.getElementById("devpulse-data").textContent);

function kpi(id, value) { document.getElementById(id).textContent = value; }

kpi("kpi-total", DATA.trend.this_week_hours.toFixed(1) + "h");
kpi("kpi-sessions", DATA.totals.sessions);
kpi("kpi-streak", DATA.streaks.current);
kpi("kpi-longest", DATA.streaks.longest);
kpi("kpi-projects", DATA.totals.projects);
kpi("kpi-languages", DATA.totals.languages);
document.getElementById("generated").textContent = "updated " + DATA.generated_at + " (UTC)";

function barChart(el, items, color) {
  if (!items.length) { el.innerHTML = "<p style='color:var(--muted)'>No data yet - add a session with <code>devpulse add</code>.</p>"; return; }
  const W = 600, H = 180, PAD_L = 34, PAD_B = 22, PAD_T = 10;
  const max = Math.max(...items.map(d => d.hours), 0.5);
  const bw = (W - PAD_L - 8) / items.length;
  let bars = "", labels = "";
  items.forEach((d, i) => {
    const h = (d.hours / max) * (H - PAD_T - PAD_B);
    const x = PAD_L + i * bw, y = H - PAD_B - h;
    bars += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(bw - 4, 2).toFixed(1)}" height="${Math.max(h, d.hours > 0 ? 2 : 0).toFixed(1)}" rx="3" fill="${color}"><title>${d.label}: ${d.hours}h</title></rect>`;
    labels += `<text class="axis" x="${(x + bw / 2 - 4).toFixed(1)}" y="${H - 6}">${d.short}</text>`;
  });
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img">${bars}${labels}</svg>`;
}

function hBars(el, items) {
  if (!items.length) { el.innerHTML = "<p style='color:var(--muted)'>No data yet.</p>"; return; }
  const max = Math.max(...items.map(d => d.hours), 0.01);
  el.innerHTML = items.map(d => `
    <div class="bar-row">
      <span class="name" title="${d.name}">${d.name}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${(100 * d.hours / max).toFixed(1)}%"></div></div>
      <span class="num">${d.hours}h (${d.pct}%)</span>
    </div>`).join("");
}

barChart(document.getElementById("daily-chart"),
  DATA.daily.map(d => ({ hours: d.hours, label: d.date, short: d.date.slice(8) })), "#4da3ff");
barChart(document.getElementById("weekly-chart"),
  DATA.weekly.map(w => ({ hours: w.hours, label: w.label, short: w.label.split("-W")[1] })), "#9d7bff");
hBars(document.getElementById("project-bars"), DATA.projects);
hBars(document.getElementById("language-bars"), DATA.languages);

const t = DATA.trend;
const sign = t.change_pct === null ? "" : (t.change_pct >= 0 ? "+" : "");
const cls = t.change_pct === null ? "" : (t.change_pct >= 0 ? "up" : "down");
const changeText = t.change_pct === null ? "n/a" : `${sign}${t.change_pct}%`;
document.getElementById("trend").innerHTML = `
  <p style="margin:4px 0">This week: <b>${t.this_week_hours}h</b> &nbsp;·&nbsp; Last week: <b>${t.last_week_hours}h</b></p>
  <p class="trend-change ${cls}">${changeText} vs last week</p>
  <p style="color:var(--muted);margin:4px 0">Daily average: ${t.daily_avg}h (prev. window: ${t.prev_daily_avg}h)</p>`;
</script>
</body>
</html>
"""


def render_dashboard(data: dict[str, Any]) -> bytes:
    """Render the dashboard HTML for a stats payload as encoded bytes.

    ``</`` sequences are escaped to ``<\\/`` (still valid JSON) so that
    embedded text cannot terminate the script block early.
    """
    payload = json.dumps(data, default=str).replace("</", "<\\/")
    html = PAGE_TEMPLATE.replace("__DATA_JSON__", payload)
    return html.encode("utf-8")
