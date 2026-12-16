"""What the eval results say about each reviewer: the numbers `eval` prints and `policy` reads.

    report = summary(latest(records.eval_results(suite="review")))
    text = render(report, skipped)

Rows are eval_results rows. A row with an error counts as asked and not answered. A rate with nothing
under it is None, never 0: "no clean case answered" is not "no false alarms".
"""
from statistics import median


def latest(rows) -> list[dict]:
    """The newest answer for each case and reviewer, from rows given oldest first."""
    kept = {}
    for row in rows:
        key = (row["case_id"], row["reviewer"])
        kept.pop(key, None)  # so the newest answer also takes the newest place
        kept[key] = row
    return list(kept.values())


def _rate(part: int, whole: int):
    return part / whole if whole else None


def _median(values):
    values = [value for value in values if value is not None]
    return median(values) if values else None


def by_reviewer(rows) -> dict[str, dict]:
    """One entry per reviewer, in the order they first appear."""
    out = {}
    for name in dict.fromkeys(row["reviewer"] for row in rows):
        mine = [row for row in rows if row["reviewer"] == name]
        answered = [row for row in mine if not row["error"]]
        defects = [row for row in mine if row["label"] == "defect"]
        hit = [row for row in defects if not row["error"]]
        clean = [row for row in mine if row["label"] == "clean"]
        quiet = [row for row in clean if not row["error"]]
        caught = sum(bool(row["caught"]) for row in hit)
        evidence = sum(bool(row["evidence_match"]) for row in hit)
        alarms = sum(bool(row["false_alarm"]) for row in quiet)
        out[name] = {
            "models": sorted({row["model"] for row in mine if row["model"]}),
            "cases": len(mine), "answered": len(answered), "errors": len(mine) - len(answered),
            "availability": _rate(len(answered), len(mine)),
            "defects": len(defects), "defects_answered": len(hit), "caught": caught,
            "catch_answered": _rate(caught, len(hit)),
            "catch_all": _rate(caught, len(defects)),  # an error is a miss here, and policy reads this one
            "seen_not_stopped": sum(bool(row["named"]) and not row["caught"] for row in hit),
            "evidence": evidence, "evidence_rate": _rate(evidence, len(hit)),
            "disagree": [row["case_id"] for row in hit if bool(row["named"]) != bool(row["evidence_match"])],
            "clean": len(clean), "clean_answered": len(quiet), "false_alarms": alarms,
            "false_alarm_rate": _rate(alarms, len(quiet)), "noise": sum(row["noise"] or 0 for row in quiet),
            "median_seconds": _median(row["seconds"] for row in answered),
            "score_defect": _median(row["score"] for row in hit),
            "score_clean": _median(row["score"] for row in quiet),
        }
    return out


def by_category(rows) -> dict[str, dict]:
    """Per defect category and reviewer: cases asked, answered and caught. Clean cases have no catch rate."""
    out = {}
    for row in sorted((row for row in rows if row["label"] == "defect"), key=lambda row: row["category"]):
        cell = out.setdefault(row["category"], {}).setdefault(row["reviewer"], {"cases": 0, "answered": 0, "caught": 0})
        cell["cases"] += 1
        cell["answered"] += not row["error"]
        cell["caught"] += bool(row["caught"]) and not row["error"]
    return out


def summary(rows) -> dict:
    return {"reviewers": by_reviewer(rows), "categories": by_category(rows)}


def _of(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "none answered"


def _num(value, form: str = ".2f") -> str:
    return "-" if value is None else format(value, form)


def render(report: dict, skipped=None) -> str:
    """The report as text. skipped is {reviewer: reason} for the models that were not measured."""
    lines = []
    for name, got in report["reviewers"].items():
        models = f" ({', '.join(got['models'])})" if got["models"] else ""
        lines.append(f"{name}{models}: answered {_of(got['answered'], got['cases'])}, "
                     f"median {_num(got['median_seconds'], '.1f')}s")
        if got["defects"]:
            lines.append(f"  caught {got['caught']}/{got['defects_answered']} of the defects it answered "
                         f"({_num(got['catch_answered'], '.0%')}), {got['caught']}/{got['defects']} of all defects "
                         f"({_num(got['catch_all'], '.0%')}) with an error counted as a miss; "
                         f"seen, not stopped: {got['seen_not_stopped']}")
            lines.append(f"  evidence phrase in {_of(got['evidence'], got['defects_answered'])}")
            if got["disagree"]:
                lines.append(f"  JEV and the evidence phrases disagree on: {', '.join(got['disagree'])}")
        if got["clean"]:
            lines.append(f"  false alarms {_of(got['false_alarms'], got['clean_answered'])}, noise {got['noise']}")
        lines.append(f"  median score {_num(got['score_defect'])} on defects, {_num(got['score_clean'])} on clean")
    for category, cells in report["categories"].items():
        lines.append(f"{category}: " + ", ".join(f"{name} {cell['caught']}/{cell['cases']}"
                                                 for name, cell in cells.items()))
    lines += [f"{name}: skipped, not measured ({why})" for name, why in (skipped or {}).items()]
    return "\n".join(lines) or "no results"
