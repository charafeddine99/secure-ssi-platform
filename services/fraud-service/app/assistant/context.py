"""Grounding: the only data the model sees, each item with a source id it must cite.

Everything comes from read-only Security Intelligence queries. Text the model sees is either written in this
code base (rule titles, explanations, taxonomy) or a number, a time, or a code-shaped value; stored strings that
do not match are dropped, so a poisoned record cannot carry instructions. No actor, source, resource or
correlation pseudonym is included: the assistant reasons about counts and cases, not people.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from app.intelligence.analytics import anomalies, metrics, posture
from app.intelligence.rules import RULES
from app.intelligence.store import TRANSITIONS, IntelStore
from app.intelligence.taxonomy import EVENT_TYPES, SEVERITIES

_CODE = re.compile(r"^[A-Za-z0-9_.:/-]{1,64}$")
_RULES = {rule.rule_id: rule for rule in RULES}
MAX_INCIDENTS = 15
MAX_COUNTS = 40
MAX_GAPS = 25


def _code(value: Any) -> str | None:
    return value if isinstance(value, str) and _CODE.fullmatch(value) else None


def _time(value: Any) -> str | None:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat(timespec="seconds")
    return None


def _number(value: Any) -> float | int | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def build_context(store: IntelStore, origin: str, hours: int, now: datetime) -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
    """Answer the context handed to the model and the source register its citations are checked against."""
    sources: dict[str, dict[str, str]] = {}

    def cite(source_id: str, kind: str, label: str, api: str) -> str:
        sources[source_id] = {"id": source_id, "kind": kind, "label": label, "api": api}
        return source_id

    window = metrics(store, origin, hours, now)
    rates = []
    for rate in window["rates"]:
        name = _code(rate.get("name").replace(" ", "_")) if isinstance(rate.get("name"), str) else None
        if name is None:
            continue
        rates.append({"source": cite(f"metric:{name}", "metric", rate["name"], "/api/v1/fraud/intel/metrics"),
                      "name": rate["name"], "unit": rate["unit"], "value": _number(rate["value"]),
                      "numerator": _number(rate["numerator"]), "denominator": _number(rate["denominator"])})
    counts = []
    for row in window["event_counts"][:MAX_COUNTS]:
        event_type = row.get("event_type")
        if event_type not in EVENT_TYPES:
            continue
        kind = EVENT_TYPES[event_type]
        counts.append({"source": cite(f"count:{event_type}", "event_count", event_type, "/api/v1/fraud/intel/events"),
                       "event_type": event_type, "category": kind.category, "outcome": kind.outcome,
                       "count": _number(row.get("count"))})

    incidents = []
    for row in store.incident_rows(origin, MAX_INCIDENTS):
        rule = _RULES.get(row.get("rule_id"))
        incident_id = _code(row.get("_id"))
        status = row.get("status") if row.get("status") in TRANSITIONS else None
        if rule is None or incident_id is None or status is None:
            continue
        severity = row.get("severity") if row.get("severity") in SEVERITIES else rule.severity
        incidents.append({
            "source": cite(incident_id, "incident", f"{rule.rule_id} {rule.title}", f"/api/v1/fraud/intel/incidents/{incident_id}"),
            "rule_id": rule.rule_id, "title": rule.title, "category": rule.category, "explanation": rule.explanation,
            "status": status, "severity": severity, "detection_state": rule.state,
            "observed_count": _number(row.get("observed_count")), "threshold": rule.threshold,
            "window_seconds": rule.window_seconds, "signal_count": _number(row.get("signal_count")),
            "first_observed_at": _time(row.get("first_observed_at")), "last_observed_at": _time(row.get("last_observed_at")),
        })

    series = []
    for item in anomalies(store, origin, now)["series"]:
        name = _code(str(item.get("series", "")).replace(" ", "_"))
        if name is None:
            continue
        series.append({"source": cite(f"anomaly:{name}", "anomaly", item["series"], "/api/v1/fraud/intel/anomalies"),
                       "series": item["series"], "state": _code(item.get("state")),
                       "current_count": _number(item.get("current_count")), "median": _number(item.get("median")),
                       "modified_z": _number(item.get("modified_z")), "baseline_hours": _number(item.get("baseline_hours")),
                       "required_hours": _number(item.get("required_hours"))})

    snapshot = posture(store, origin, now)
    coverage = {}
    for key in ("implementation_coverage", "verified_control_coverage", "evidence_freshness", "test_pass_rate"):
        part = snapshot.get(key) or {}
        coverage[key] = {"source": cite(f"posture:{key}", "posture", key, "/api/v1/fraud/intel/posture"),
                         "numerator": _number(part.get("numerator")), "denominator": _number(part.get("denominator")),
                         "percent": _number(part.get("percent"))}
    gaps = [{"source": cite(f"control:{gap['id']}", "control", gap["id"], "/api/v1/fraud/intel/posture"),
             "control_id": gap["id"], "level": _code(gap.get("level"))}
            for gap in snapshot.get("not_verified", [])[:MAX_GAPS] if _code(gap.get("id"))]

    context = {
        "origin": origin, "window_hours": hours, "window_start": window["window_start"], "window_end": window["window_end"],
        "rates": rates, "event_counts": counts, "incidents": incidents, "anomalies": series,
        "control_coverage": {"matrix_version": _code(snapshot.get("matrix_version")),
                             "generated_on": _code(snapshot.get("generated_on")), **coverage},
        "controls_not_verified": gaps,
        "limits": {"incidents_shown": len(incidents), "incident_limit": MAX_INCIDENTS,
                   "event_types_shown": len(counts), "controls_not_verified_shown": len(gaps)},
    }
    return context, sources
