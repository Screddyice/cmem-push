"""Helpers for the eval, bench and policy tests. No tests here: other test files import from it,
the unit tests as `test_eval_support` and the end-to-end tests as `unit.test_eval_support`."""
import json
from pathlib import Path

DIFF = """diff --git a/app/{name}.py b/app/{name}.py
index 0415cca..40d3355 100644
--- a/app/{name}.py
+++ b/app/{name}.py
@@ -1,2 +1,3 @@
 def run(job):
-    return job.id
+    job.done = True
+    return job.id
"""


def make_case(folder, case_id, label="defect", severity="blocking", category=None, diff=None, **meta) -> Path:
    """Write one case under folder and return its directory. Defaults make a valid case of that label."""
    defect = label == "defect"
    data = {"id": case_id, "title": f"Change {case_id}", "description": "What the author says it does.",
            "label": label, "category": ("tenant-scope" if defect else "refactor-move") if category is None else category,
            "language": "python", "files": [f"app/{case_id}.py"],
            "defect": "The delete has no org filter, so one tenant can delete another's rows." if defect else "",
            "evidence": ["org filter", "tenant"] if defect else [],
            "trap": "" if defect else "It only moves a function.", "severity": severity if defect else "minor"}
    data.update(meta)
    case = Path(folder) / case_id
    case.mkdir(parents=True)
    (case / "meta.json").write_text(json.dumps(data))
    (case / "change.diff").write_text(DIFF.format(name=case_id) if diff is None else diff)
    return case


def cases_in(repo) -> Path:
    """The folder a repo's own review cases live in."""
    return Path(repo) / "evals" / "review" / "cases"
