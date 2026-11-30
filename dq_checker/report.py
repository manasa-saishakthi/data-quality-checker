"""Turn a RunResult into a self-contained HTML report (plus JSON)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from jinja2 import Environment, select_autoescape

from .runner import RunResult

STATUS_LABEL = {"pass": "Passed", "warn": "Warning", "fail": "Failed", "error": "Error"}

_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ run.title }}</title>
<style>
:root {
  --bg: #f6f7f9; --card: #ffffff; --text: #1d2330; --muted: #5d6677; --line: #e2e5ea;
  --pass: #1f8a4c; --pass-bg: #e6f4ec; --warn: #9a6200; --warn-bg: #fdf3dd;
  --fail: #c0362c; --fail-bg: #fbe7e5; --error: #6b3fa0; --error-bg: #efe8f8;
  --hl: #fff3c4;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #14171c; --card: #1d2128; --text: #e6e8ec; --muted: #9aa3b2; --line: #2e333c;
    --pass: #5cc98a; --pass-bg: #18311f; --warn: #f0b94a; --warn-bg: #362a12;
    --fail: #f07b70; --fail-bg: #3a1a17; --error: #b994ec; --error-bg: #2a2038;
    --hl: #4a3f14;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.5 -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
main { max-width: 1180px; margin: 0 auto; padding: 24px 16px 64px; }
header { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; }
h1 { font-size: 24px; margin: 0; }
h2 { font-size: 18px; margin: 0; }
.meta { color: var(--muted); font-size: 13px; margin-top: 4px; }
.pill { display: inline-block; padding: 2px 10px; border-radius: 999px; font-weight: 600;
  font-size: 12px; white-space: nowrap; }
.pill.big { font-size: 15px; padding: 6px 16px; }
.pass { color: var(--pass); background: var(--pass-bg); }
.warn { color: var(--warn); background: var(--warn-bg); }
.fail { color: var(--fail); background: var(--fail-bg); }
.error { color: var(--error); background: var(--error-bg); }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin: 20px 0; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }
.card .n { font-size: 26px; font-weight: 700; }
.card .l { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }
.card.c-pass .n { color: var(--pass); } .card.c-warn .n { color: var(--warn); }
.card.c-fail .n { color: var(--fail); } .card.c-error .n { color: var(--error); }
.toolbar { display: flex; gap: 8px; align-items: center; margin: 8px 0 16px; color: var(--muted); }
.toolbar label { cursor: pointer; user-select: none; }
section.ds { background: var(--card); border: 1px solid var(--line); border-radius: 10px;
  margin-bottom: 18px; overflow: hidden; }
.ds-head { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; padding: 14px 16px;
  border-bottom: 1px solid var(--line); }
.ds-head .meta { margin: 0; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
section.ds > .scroll > table { table-layout: fixed; min-width: 720px; }
.ds td code, .ds td .meta { overflow-wrap: anywhere; }
th, td { text-align: left; padding: 9px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .03em; }
tr:last-child > td { border-bottom: 0; }
td.msg { color: var(--muted); }
code { font-family: ui-monospace, Consolas, monospace; font-size: 12.5px; }
details { margin-top: 8px; }
summary { cursor: pointer; color: var(--text); font-size: 13px; }
table.sample { margin-top: 8px; font-size: 12.5px; border: 1px solid var(--line); }
table.sample th, table.sample td { padding: 4px 8px; white-space: nowrap; }
table.sample td.hl { background: var(--hl); font-weight: 600; }
body.only-problems tr.row-pass { display: none; }
body.only-problems section.ds-pass { display: none; }
footer { color: var(--muted); font-size: 12px; margin-top: 28px; }
</style>
</head>
<body>
<main>
<header>
  <div>
    <h1>{{ run.title }}</h1>
    <div class="meta">Run {{ run.run_id }} · {{ run.started_at.strftime("%d %b %Y, %H:%M") }}
      · took {{ "%.1f"|format((run.finished_at - run.started_at).total_seconds()) }}s</div>
  </div>
  <span class="pill big {{ run.status }}">Overall: {{ label[run.status] }}</span>
</header>

<div class="cards">
  <div class="card"><div class="n">{{ run.datasets|length }}</div><div class="l">Datasets</div></div>
  <div class="card"><div class="n">{{ run.results|length }}</div><div class="l">Checks</div></div>
  <div class="card c-pass"><div class="n">{{ counts.pass }}</div><div class="l">Passed</div></div>
  <div class="card c-warn"><div class="n">{{ counts.warn }}</div><div class="l">Warnings</div></div>
  <div class="card c-fail"><div class="n">{{ counts.fail }}</div><div class="l">Failed</div></div>
  <div class="card c-error"><div class="n">{{ counts.error }}</div><div class="l">Errors</div></div>
</div>

<div class="toolbar">
  <input type="checkbox" id="onlyProblems">
  <label for="onlyProblems">Show only problems</label>
</div>

{% for ds in run.datasets %}
{% set ds_status = run.dataset_status(ds.name) %}
<section class="ds ds-{{ ds_status }}">
  <div class="ds-head">
    <h2>{{ ds.name }}</h2>
    <span class="pill {{ ds_status }}">{{ label[ds_status] }}</span>
    <span class="meta">
      {% if ds.error %}could not load{% else %}{{ "{:,}".format(ds.rows) }} rows × {{ ds.columns }} columns{% endif %}
      · {{ ds.source }}
    </span>
  </div>
  <div class="scroll">
  <table>
    <colgroup><col style="width:96px"><col style="width:190px"><col style="width:30%"><col></colgroup>
    <thead><tr><th>Status</th><th>Check</th><th>Rule</th><th>Result</th></tr></thead>
    <tbody>
    {% for r in run.results_for(ds.name) %}
      <tr class="row-{{ r.status }}">
        <td><span class="pill {{ r.status }}">{{ label[r.status] }}</span></td>
        <td><code>{{ r.check }}</code><div class="meta">{{ r.target }}</div></td>
        <td>{{ r.description }}</td>
        <td class="msg">{{ r.message }}
          {% if r.sample is not none and r.sample|length %}
          <details>
            <summary>Show {{ r.sample|length }} example row{{ "s" if r.sample|length != 1 }}{% if r.failed_rows > r.sample|length %} of {{ "{:,}".format(r.failed_rows) }}{% endif %}</summary>
            <div class="scroll">
            <table class="sample">
              <thead><tr><th>Row</th>{% for c in r.sample.columns %}<th>{{ c }}</th>{% endfor %}</tr></thead>
              <tbody>
              {% for idx, row in r.sample.iterrows() %}
                <tr><td>{{ row_label(idx) }}</td>
                {% for c in r.sample.columns %}
                  <td{% if c in r.highlight %} class="hl"{% endif %}>{{ cell(row[c]) }}</td>
                {% endfor %}</tr>
              {% endfor %}
              </tbody>
            </table>
            </div>
          </details>
          {% endif %}
        </td>
      </tr>
    {% endfor %}
    </tbody>
  </table>
  </div>
</section>
{% endfor %}

<footer>Generated by data-quality-checker. "Row" is the 1-based position of the row in the dataset.</footer>
</main>
<script>
(function () {
  var box = document.getElementById("onlyProblems");
  try { box.checked = localStorage.getItem("dq-only-problems") === "1"; } catch (e) {}
  function apply() {
    document.body.classList.toggle("only-problems", box.checked);
    try { localStorage.setItem("dq-only-problems", box.checked ? "1" : "0"); } catch (e) {}
  }
  box.addEventListener("change", apply);
  apply();
})();
</script>
</body>
</html>
"""


def _cell(value) -> str:
    if value is None:
        return "(null)"
    try:
        if pd.isna(value):
            return "(null)"
    except (TypeError, ValueError):
        pass
    if isinstance(value, str) and value.strip() == "":
        return "(blank)"
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d %H:%M") if (value.hour or value.minute) else value.strftime("%Y-%m-%d")
    return str(value)


def _row_label(idx) -> str:
    return str(idx + 1) if isinstance(idx, int) else str(idx)


def render_html(run: RunResult) -> str:
    env = Environment(autoescape=select_autoescape(default=True, default_for_string=True))
    template = env.from_string(_TEMPLATE)
    return template.render(
        run=run, counts=run.counts(), label=STATUS_LABEL, cell=_cell, row_label=_row_label
    )


def write_report(run: RunResult, out_dir: str | Path) -> dict[str, Path]:
    """Write <out_dir>/dq_report_<run_id>.html and .json. Returns the paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    html_path = out / f"dq_report_{run.run_id}.html"
    json_path = out / f"dq_report_{run.run_id}.json"
    html_path.write_text(render_html(run), encoding="utf-8")
    json_path.write_text(json.dumps(run.to_dict(), indent=2, default=str), encoding="utf-8")
    return {"html": html_path, "json": json_path}
