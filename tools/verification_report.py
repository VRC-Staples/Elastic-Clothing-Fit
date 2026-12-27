"""Portable verification evidence. Never interpret process output as markup."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import platform

if __package__:
    from .verification_coverage import coverage_rows
else:
    from verification_coverage import coverage_rows


@dataclass
class Result:
    status: str = "Not run"
    detail: str = ""
    notes: list[str] = field(default_factory=list)
    skips: list[str] = field(default_factory=list)
    metrics: list[dict] = field(default_factory=list)
    trace: list = field(default_factory=list)
    regressions: dict[str, str] = field(default_factory=dict)
    operator_returns: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)


def compare_trace(results, model, implementation):
    if model not in results or results[model].status != "Passed":
        return
    expected, actual = results[model].trace, results[implementation]
    if actual.status == "Passed":
        if not expected or actual.trace != expected:
            actual.status = "Failed"
            actual.detail = f"{model} expected {expected!r}, observed {actual.trace!r}"
        else:
            actual.notes.append(f"Matched {len(expected)} states from {model}: {expected!r}")


_TITLES = {
    "preview-model": "Preview ownership and recovery",
    "fit-model": "Fit amount, follow, regional gaps and rigid details",
    "controls-model": "Reset, blockers and Preview history",
    "pose-model": "Pose diagnosis and corrective publication",
    "mesh-model": "Mesh partitions, joins and rig transfer",
    "rig-model": "Weights, pose baking and eye tracking",
    "avatar-model": "Avatar import, copies, reduction and output",
    "session-model": "Command rollback and new-file publication",
    "backend-model": "Native capability selection and fallback",
    "release-model": "Regression receipts and archive identity",
    "cli": "Local CLI actions in offline Blender",
    "update-model": "Update ownership and late callbacks",
    "scene-model": "Working copies, binding review and targeted rig edits",
    "apply-model": "Late Apply failure and refit recovery",
    "install-model": "Installation rollback and file preservation",
    "recovery-model": "Interrupted installer ownership",
    "binding-model": "Exact group identity and deform bindings",
    "review-model": "Opening, correction and attachment review",
    "edits-model": "Avatar mesh, pose and material edits",
    "restart-model": "Recheck the ZIP at restart",
    "lean": "Fitting, geometry, review, edit safety and file limits",
    "avatar": "FBX, mesh, pose, material, shape key and reduction tools",
    "decimation": "Expression surface error at a fixed triangle budget",
    "controls": "Settings, blockers, Undo and Redo",
    "host": "Python, updates, packaging and CI",
    "installation": "Install, upgrade, disable and fall back",
    "properties": "Python and Rust on generated inputs",
    "fit": "Fit, Apply, Cancel and Remove Fit",
    "geometry": "Mesh, armature and surface operations",
    "updater": "Update event orders",
    "release": "Archives, reports and restart handoffs",
    "quality": "Two-panel garment, layered strap and folded strip",
    "clearance": "Classic vs. Constrained",
    "regions": "Seams, attachments, frozen panels and recovery",
    "pose": "Current pose and corrective copies",
    "trials": "Experimental spring and learned refinement",
    "blender-suites": "Blender functional tests",
}


def _measurements(key, metrics):
    if not metrics:
        return ""
    rows, observations = [], []
    for m in metrics:
        limit, value, unit = m["limit"], m["value"], escape(m["unit"])
        label = escape(m["name"].replace("_", " ").capitalize())
        if limit is None:
            observations.append(f'<span>{label} <b>{value:.4g} {unit}</b></span>')
            continue
        # A zero tolerance admits no ratio. Spell it out instead of drawing a false fraction.
        scale = f'<span class="track"><i style="width:{min(100, value/limit*100):.3f}%"></i></span>' if limit else 'Zero allowed'
        rows.append(f'<tr><th scope="row">{label}</th><td>{value:.4g} {unit}</td><td>{limit:g} {unit}</td><td>{scale}</td></tr>')
    note = "Fit to Preview only. The memory sample counts traced allocations, not all of Blender." if key == "quality" else "Observations without limits do not affect the verdict."
    return f'''<section><h2>{_TITLES[key]}</h2>
<p>Each bar shows the share of its own limit. <a href="#{key}">Measurement conditions</a></p>
<table><thead><tr><th>Measurement</th><th>Observed</th><th>Limit</th><th>Share used</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<div class="timing">{''.join(observations)}</div>
<p>{note}</p></section>'''


def _evidence(key, result):
    failure = result.status == "Failed"
    verdict = result.status + (" with skips" if result.skips and not failure else "")
    status = f'<b class="{result.status.split()[0]}">{verdict}</b>'
    title = _TITLES[key]
    if result.status == "Not run":
        return f'<p class="omitted">{title}{status}</p>'
    notes = ''.join(f'<li>{escape(item)}</li>' for item in result.notes)
    notes += ''.join(f'<li>{escape(claim)}: <code>{escape(case)}</code></li>' for claim, case in result.regressions.items())
    skips = ''.join(f'<p class="skip">{escape(item)}</p>' for item in result.skips)
    text = escape(result.detail)
    body = f'<pre>{text}</pre>' if failure else f'<p>{text}</p>'
    return f'''<details id="{key}" {'open' if failure or skips else ''}>
<summary>{title}{status}</summary>{body}{f'<ul>{notes}</ul>' if notes else ''}{skips}
<small>Check group: <code>--check {key}</code></small></details>'''


def _coverage(title, rows):
    items = []
    for row in rows:
        names = ", ".join(row["contracts"])
        groups = []
        for key in row["groups"]:
            label = escape(_TITLES[key])
            if key in row["not_run"]:
                groups.append(f'{label} (not run)')
                continue
            link = f'<a href="#{key}">{label}</a>'
            if key in row["failed"]:
                link += ' <b class="Failed">failed</b>'
            if key in row["with_skips"]:
                link += ' <b class="skip">with skips</b>'
            groups.append(link)
        scope = ""
        if "claims" in row:
            calls = [f'{script}: {", ".join(f"{k} × {n}" for k, n in outcomes.items())}' for script, outcomes in row["returns"].items()]
            observed = "; ".join(calls) or "No direct operator return observed in passing instrumented suites"
            scope = f'<br><code>{escape(", ".join(row["claims"]))}</code><br>{escape(observed)}'
        items.append(f'<li>{escape(names)}{scope}<br><small>{" · ".join(groups)}</small></li>')
    count = sum(len(row["contracts"]) for row in rows)
    return f'<details><summary>{escape(title)} ({count})</summary><ul>{"".join(items)}</ul></details>'


def write_report(folder: Path, results: dict[str, Result]) -> None:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    host = f"{platform.system()} {platform.machine()} · Python {platform.python_version()}"
    report = {"time": timestamp, "host": host, "checks": {key: asdict(row) for key, row in results.items()}}
    report["coverage"] = coverage_rows(results)
    coverage = "".join(_coverage(title, rows) for title, rows in report["coverage"].items())
    (folder / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    failed = sum(r.status == "Failed" for r in results.values())
    passed = sum(r.status == "Passed" for r in results.values())
    omitted = len(results) - failed - passed
    skips = sum(len(r.skips) for r in results.values())
    summary = f"{passed} passed · {failed} failed · {omitted} not run · {skips} skip notices"
    evidence = ''.join(_evidence(key, row) for status in ("Failed", "Passed") for key, row in results.items() if row.status == status)
    if omitted:
        unselected = ''.join(_evidence(key, row) for key, row in results.items() if row.status == "Not run")
        evidence += f'<details><summary>Not run ({omitted})</summary>{unselected}</details>'
    metrics = ''.join(_measurements(key, result.metrics) for key, result in results.items() if result.metrics)
    if metrics:
        metrics = f'<div id="garment">{metrics}</div>'
    css = Path(__file__).with_name("verification_report.css").read_text(encoding="utf-8")
    page = f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Elastic Clothing Fit · Verification</title><style>{css}</style>
<main><header><small>Elastic Clothing Fit / {timestamp} · {escape(host)}</small>
<h1>Application verification</h1><strong class="{'Failed' if failed else 'Passed'}">{summary}</strong>
<nav>{'<a href="#garment">Garment measurements</a>' if metrics else ''}<a href="#checks">Check results</a><a href="#coverage">Coverage</a><a href="#scope">Limits</a></nav></header>
{'' if failed else metrics}
<section id="checks"><h2>Check results</h2>{evidence}</section>{metrics if failed else ''}
<section id="coverage"><h2>Coverage map</h2>
<p>Follow a link to see the check result. “Not run” means this report has no result for that check. It does not mean the check failed.
A passing group does not verify every control or path. Each operator lists related claims and direct Blender returns from passing source suites.
Returns show execution, not effect assertions. They exclude helper calls, polls, exceptions, CLI processes and installed suites.
Only trace comparisons replay model states. The private CLI runs locally, outside public CI.</p>{coverage}</section>
<section id="scope"><h2>What this run covers</h2>
<p>TLA+ explores finite models. Lean proves exact mathematical statements under assumptions. Neither runs Blender or proves its floating-point results.</p>
<p>Bounded checks cover the listed inputs. Generated cases and garment samples can expose bugs, but cannot rule out clipping on other outfits.</p>
<p>Isolated runs do not contact GitHub, publish releases, restart your Blender session or start an external MCP server. Panel tests do not inspect every pixel.</p>
<p>The report folder also contains <code>results.json</code> and the process logs.</p></section></main></html>'''
    (folder / "index.html").write_text(page, encoding="utf-8")
