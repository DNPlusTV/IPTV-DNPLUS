#!/usr/bin/python3
"""Convierte `.github/checker-history/history.jsonl` en un dashboard estático."""

import argparse
import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HISTORY = os.path.join(BASE_DIR, ".github", "checker-history", "history.jsonl")
DEFAULT_OUT = os.path.join(BASE_DIR, "docs", "index.html")

STATE_ORDER = ["alive", "flaky", "blocked", "unreachable", "disputed", "dead"]
STATE_VAR = {s: f"var(--s-{s})" for s in STATE_ORDER}
STATE_LABEL = {
    "alive": "responde siempre",
    "flaky": "responde a veces",
    "blocked": "bloqueado / posible geo-bloqueo",
    "unreachable": "timeout o sin conexión",
    "disputed": "falló HTTP pero ffprobe detectó stream",
    "dead": "caído en todos los intentos",
}


def _safe_url(raw_url):
    """Permite solo enlaces http/https para evitar esquemas peligrosos."""
    url = str(raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return url
    return ""


def read_history(path):
    """Lee history.jsonl tolerando líneas corruptas o incompletas."""
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            if not row.get("checked_at") or not row.get("state"):
                continue
            row.setdefault("list", "General")
            row.setdefault("channel", "Sin nombre")
            row.setdefault("url", "")
            rows.append(row)
    rows.sort(key=lambda r: str(r["checked_at"]))
    return rows


def latest_snapshot(rows):
    """Devuelve la última lectura por (list, channel, url)."""
    latest = {}
    for row in rows:
        key = (str(row["list"]), str(row["channel"]), str(row["url"]))
        latest[key] = row
    return list(latest.values())


def run_trend(rows):
    """Agrupa por `checked_at` y devuelve `(fecha, proporción_alive, total)`."""
    by_run = defaultdict(lambda: defaultdict(int))
    for row in rows:
        by_run[str(row["checked_at"])][str(row["state"])] += 1
    points = []
    for checked_at in sorted(by_run):
        counts = by_run[checked_at]
        total = sum(counts.values())
        alive_share = counts.get("alive", 0) / total if total else 0
        points.append((checked_at, alive_share, total))
    return points


def _scope_grid_and_labels(pad_l, pad_r, pad_t, width, plot_h):
    grid = "".join(
        f'<line x1="{pad_l}" y1="{pad_t + plot_h * f:.1f}" '
        f'x2="{width - pad_r}" y2="{pad_t + plot_h * f:.1f}" class="scope-grid"/>'
        for f in (0, 0.25, 0.5, 0.75, 1)
    )
    labels = "".join(
        f'<text x="{pad_l - 8}" y="{pad_t + plot_h * f + 4:.1f}" class="scope-axis" '
        f'text-anchor="end">{int((1 - f) * 100)}%</text>'
        for f in (0, 0.5, 1)
    )
    return grid, labels


def _scope_geometry(points, pad_l, pad_t, plot_w, plot_h):
    xs = [pad_l + i * plot_w / (len(points) - 1) for i in range(len(points))]
    ys = [pad_t + (1 - share) * plot_h for _, share, _ in points]
    steps = (f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(zip(xs, ys)))
    path = " ".join(steps)
    area = path + f" L{xs[-1]:.1f},{pad_t + plot_h:.1f} L{xs[0]:.1f},{pad_t + plot_h:.1f} Z"
    return path, area, xs[-1], ys[-1]


def svg_trend(points, width=860, height=180):
    pad_l, pad_r, pad_t = 38, 16, 16
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - 26
    grid, labels = _scope_grid_and_labels(pad_l, pad_r, pad_t, width, plot_h)

    if len(points) < 2:
        return (
            f'<svg viewBox="0 0 {width} {height}" class="scope" role="img" '
            f'aria-label="Sin suficientes corridas para tendencia">{grid}{labels}'
            f'<text x="{width / 2}" y="{height / 2}" text-anchor="middle" class="scope-empty">'
            "recolectando historial - volvé tras un par de corridas</text></svg>"
        )

    path, area, last_x, last_y = _scope_geometry(points, pad_l, pad_t, plot_w, plot_h)
    first_label = points[0][0][:10]
    last_label = points[-1][0][:10]
    last_pct = f"{points[-1][1] * 100:.1f}%"
    return (
        f'<svg viewBox="0 0 {width} {height}" class="scope" role="img" aria-label='
        f'"Activos en el tiempo, {first_label} a {last_label}, actual {last_pct}">'
        f"{grid}{labels}"
        f'<path d="{area}" class="scope-fill"/><path d="{path}" class="scope-line"/>'
        f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="3.5" class="scope-dot"/>'
        f'<text x="{pad_l}" y="{height - 6}" class="scope-axis">{escape(first_label)}</text>'
        f'<text x="{width - pad_r}" y="{height - 6}" class="scope-axis" text-anchor="end">'
        f"{escape(last_label)}</text></svg>"
    )


def svg_signal_bar(counts, width=280, height=14):
    total = sum(counts.values()) or 1
    x = 0.0
    segments = []
    for state in STATE_ORDER:
        count = counts.get(state, 0)
        if not count:
            continue
        w = count / total * width
        segments.append(
            f'<rect x="{x:.1f}" y="0" width="{w:.1f}" height="{height}" fill="{STATE_VAR[state]}">'
            f"<title>{escape(state)}: {count} ({count / total * 100:.1f}%)</title></rect>"
        )
        x += w
    return (
        f'<svg viewBox="0 0 {width} {height}" class="signal-bar" role="img" '
        f'aria-label="Distribución de estados">{"".join(segments)}</svg>'
    )


def legend_html():
    chips = "".join(
        f'<span class="chip"><span class="dot" style="background:{STATE_VAR[s]}"></span>{escape(s)}'
        f'<span class="chip-note">{escape(STATE_LABEL[s])}</span></span>'
        for s in STATE_ORDER
    )
    return f'<div class="legend">{chips}</div>'


EMPTY_PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>DNPlus TV · Estado de Canales</title>
<style>body{{font-family:system-ui;padding:3rem;background:#0f1417;color:#e7edf0}}</style></head>
<body><h1>DNPlus TV · Estado de Canales</h1><p>Sin historial todavía en {path}.</p></body></html>"""


def build_cards(overall_counts):
    return "".join(
        f'<div class="card"><div class="card-num" style="color:{STATE_VAR[s]}">'
        f'{overall_counts.get(s, 0)}</div><div class="card-label">{escape(s)}</div></div>'
        for s in STATE_ORDER
    )


def build_list_rows(by_list):
    rows = []
    for name in sorted(by_list):
        entries = by_list[name]
        counts = defaultdict(int)
        for entry in entries:
            st = str(entry["state"])
            counts[st if st in STATE_VAR else "unreachable"] += 1
        alive_pct = counts.get("alive", 0) / len(entries) * 100 if entries else 0
        rows.append(
            f"<tr><td class='list-name'>{escape(str(name))}</td><td class='num'>{len(entries)}</td>"
            f'<td class="num" style="color:{STATE_VAR["alive"]}">{alive_pct:.0f}%</td>'
            f"<td>{svg_signal_bar(counts)}</td></tr>"
        )
    return "".join(rows)


def build_problem_rows(current):
    ordered = sorted(
        current,
        key=lambda r: (str(r["state"]) != "dead", str(r["list"]), str(r["channel"])),
    )
    rows = []
    for row in ordered:
        state = str(row["state"])
        if state == "alive":
            continue
        safe_state = state if state in STATE_VAR else "unreachable"
        raw_url = str(row["url"])
        safe_href = _safe_url(raw_url)
        link_html = (
            f'<a href="{escape(safe_href)}" target="_blank" rel="noopener noreferrer">{escape(raw_url)}</a>'
            if safe_href
            else escape(raw_url)
        )
        checked = str(row["checked_at"])[:10]
        rows.append(
            f'<tr data-state="{escape(safe_state)}" data-url="{escape(raw_url)}">'
            f"<td>{escape(str(row['list']))}</td>"
            f"<td>{escape(str(row['channel']))}</td>"
            f'<td><span class="pill pill-{escape(safe_state)}">{escape(state)}</span></td>'
            f'<td class="url">{link_html}</td>'
            f'<td class="dim">{escape(checked)}</td>'
            f'<td><button type="button" class="copy-btn" data-copy="{escape(raw_url)}">Copiar</button></td>'
            "</tr>"
        )
    return "".join(rows)


def render(history_path, generated_at):
    rows = read_history(history_path)
    if not rows:
        return EMPTY_PAGE.format(path=escape(history_path))

    current = latest_snapshot(rows)
    overall_counts = defaultdict(int)
    by_list = defaultdict(list)
    for row in current:
        st = str(row["state"])
        norm = st if st in STATE_VAR else "unreachable"
        overall_counts[norm] += 1
        by_list[str(row["list"])].append(row)

    total_channels = len(current)
    trend = run_trend(rows)
    last_checked = str(rows[-1]["checked_at"])
    alive_pct_overall = overall_counts.get("alive", 0) / total_channels * 100 if total_channels else 0

    cards = build_cards(overall_counts)
    list_rows = build_list_rows(by_list)
    problem_rows = build_problem_rows(current)
    state_options = "".join(
        f'<option value="{s}">{s}</option>' for s in STATE_ORDER if s != "alive"
    )

    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DNPlus TV · Estado de Canales</title>
<style>
:root {{
  --bg: #f5f3ef; --surface: #fff; --surface-2: #edeae4; --text: #191d1f;
  --text-dim: #5c6a70; --border: #dfdad2; --accent: #0f766e; --accent-soft: #d6f3ef;
  --s-alive: #157a3d; --s-flaky: #b3620a; --s-blocked: #1d5fd6;
  --s-unreachable: #64748b; --s-disputed: #a324ab; --s-dead: #c22222;
}}
:root[data-theme="dark"] {{
  --bg: #10181a; --surface: #16211f; --surface-2: #1b2725; --text: #eaf2ee;
  --text-dim: #8fa39d; --border: #253634; --accent: #2dd4bf; --accent-soft: #123934;
  --s-alive: #4ade80; --s-flaky: #fbbf24; --s-blocked: #60a5fa;
  --s-unreachable: #94a3b8; --s-disputed: #e879f9; --s-dead: #f87171;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--text); font-family: system-ui, -apple-system, sans-serif; padding: 2rem 1rem 4rem; }}
main {{ max-width: 1020px; margin: 0 auto; }}
.masthead {{ display: flex; justify-content: space-between; align-items: center; gap: .75rem; flex-wrap: wrap; }}
h1 {{ margin: 0; font-size: 1.5rem; }}
.on-air {{ color: var(--accent); font-variant-numeric: tabular-nums; }}
.subline {{ color: var(--text-dim); font-size: .82rem; font-family: ui-monospace, monospace; margin: .4rem 0 1.5rem; }}
.cards {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: .6rem; margin-bottom: 1.5rem; }}
.card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: .8rem .5rem; text-align: center; }}
.card-num {{ font-family: ui-monospace, monospace; font-size: 1.6rem; font-weight: 700; line-height: 1; }}
.card-label {{ font-size: .72rem; color: var(--text-dim); text-transform: uppercase; margin-top: .35rem; }}
section {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1.25rem 1.4rem; margin-bottom: 1.3rem; }}
section h2 {{ margin: 0 0 .85rem; font-size: 1rem; }}
.scope {{ width: 100%; height: auto; display: block; }}
.scope-grid {{ stroke: var(--border); stroke-width: 1; }}
.scope-axis, .scope-empty {{ font: 11px ui-monospace, monospace; fill: var(--text-dim); }}
.scope-fill {{ fill: var(--accent-soft); }}
.scope-line {{ fill: none; stroke: var(--accent); stroke-width: 2; }}
.scope-dot {{ fill: var(--accent); }}
.legend {{ display: flex; gap: .9rem; flex-wrap: wrap; margin-bottom: .9rem; font-size: .78rem; }}
.chip {{ display: inline-flex; align-items: center; gap: .35rem; font-family: ui-monospace, monospace; }}
.chip-note {{ color: var(--text-dim); font-family: system-ui, sans-serif; }}
.dot {{ width: 8px; height: 8px; border-radius: 50%; }}
table {{ width: 100%; border-collapse: collapse; font-size: .86rem; }}
th {{ text-align: left; padding: .4rem .5rem; border-bottom: 2px solid var(--border); font-size: .72rem; text-transform: uppercase; color: var(--text-dim); }}
td {{ padding: .45rem .5rem; border-bottom: 1px solid var(--border); vertical-align: middle; }}
td.num {{ text-align: right; font-family: ui-monospace, monospace; }}
td.url {{ max-width: 300px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: ui-monospace, monospace; font-size: .78rem; }}
td.url a {{ color: var(--text-dim); text-decoration: none; }}
td.dim {{ color: var(--text-dim); font-family: ui-monospace, monospace; font-size: .78rem; }}
.signal-bar {{ width: 100%; max-width: 280px; height: 14px; display: block; border-radius: 3px; overflow: hidden; }}
.pill {{ color: #fff; font-family: ui-monospace, monospace; font-size: .74rem; padding: .15rem .5rem; border-radius: 999px; display: inline-block; }}
.pill-alive {{ background: var(--s-alive); }}
.pill-flaky {{ background: var(--s-flaky); }}
.pill-blocked {{ background: var(--s-blocked); }}
.pill-unreachable {{ background: var(--s-unreachable); }}
.pill-disputed {{ background: var(--s-disputed); }}
.pill-dead {{ background: var(--s-dead); }}
.controls {{ display: flex; gap: .55rem; margin-bottom: .85rem; flex-wrap: wrap; align-items: center; }}
input, select, button {{ padding: .45rem .65rem; border-radius: 6px; border: 1px solid var(--border); background: var(--surface-2); color: var(--text); font-size: .84rem; cursor: pointer; }}
#search {{ flex: 1; min-width: 180px; cursor: text; }}
.copy-btn {{ padding: .25rem .5rem; font-size: .75rem; }}
.table-wrap {{ overflow-x: auto; }}
@media (max-width: 720px) {{ .cards {{ grid-template-columns: repeat(3, 1fr); }} }}
</style>
</head>
<body>
<main>
  <div class="masthead">
    <h1>DNPlus TV · Estado <span class="on-air">— {alive_pct_overall:.0f}% activos</span></h1>
    <button type="button" id="theme-toggle">Tema</button>
  </div>
  <p class="subline">{total_channels} canales · {len(by_list)} listas · último chequeo {escape(last_checked)} · generado {escape(generated_at)}</p>
  <div class="cards">{cards}</div>
  <section><h2>Tendencia de activos</h2>{svg_trend(trend)}</section>
  <section>
    <h2>Por lista / carpeta</h2>{legend_html()}
    <div class="table-wrap"><table>
      <thead><tr><th>Lista</th><th>Canales</th><th>Activos</th><th>Señal</th></tr></thead>
      <tbody>{list_rows}</tbody>
    </table></div>
  </section>
  <section>
    <h2>Requieren revisión</h2>
    <div class="controls">
      <input type="search" id="search" placeholder="Buscar lista, canal o URL...">
      <select id="state-filter"><option value="">Todos los estados</option>{state_options}</select>
      <button type="button" id="export-urls">Exportar URLs visibles</button>
    </div>
    <div class="table-wrap"><table id="problems">
      <thead><tr><th>Lista</th><th>Canal</th><th>Estado</th><th>URL</th><th>Fecha</th><th>Acción</th></tr></thead>
      <tbody>{problem_rows}</tbody>
    </table></div>
  </section>
</main>
<script>
const root = document.documentElement;
const savedTheme = localStorage.getItem('dn_theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
root.dataset.theme = savedTheme;
document.getElementById('theme-toggle').addEventListener('click', () => {{
  const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
  root.dataset.theme = next;
  localStorage.setItem('dn_theme', next);
}});
const search = document.getElementById('search');
const stateFilter = document.getElementById('state-filter');
const rows = [...document.querySelectorAll('#problems tbody tr')];
function applyFilters() {{
  const q = search.value.trim().toLowerCase();
  const st = stateFilter.value;
  for (const r of rows) {{
    const ok = (!q || r.textContent.toLowerCase().includes(q)) && (!st || r.dataset.state === st);
    r.style.display = ok ? '' : 'none';
  }}
}}
search.addEventListener('input', applyFilters);
stateFilter.addEventListener('change', applyFilters);
document.querySelectorAll('.copy-btn').forEach(btn => {{
  btn.addEventListener('click', async () => {{
    try {{ await navigator.clipboard.writeText(btn.dataset.copy); btn.textContent = 'Listo'; }}
    catch {{ btn.textContent = 'Error'; }}
    setTimeout(() => btn.textContent = 'Copiar', 1200);
  }});
}});
document.getElementById('export-urls').addEventListener('click', () => {{
  const urls = rows.filter(r => r.style.display !== 'none').map(r => r.dataset.url).filter(Boolean);
  const blob = new Blob([urls.join('\\n')], {{ type: 'text/plain;charset=utf-8' }});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'canales-revision.txt';
  a.click();
}});
</script>
</body></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", default=DEFAULT_HISTORY)
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args()
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    html = render(args.history, generated_at)
    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(html)
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
