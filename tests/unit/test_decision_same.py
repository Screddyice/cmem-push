"""The decision in TypeScript says what the Python one says, word for word, on the same facts. This file goes
with the Python version: it is here to show the move changed nothing."""
import itertools

from cmem_push import decision, gh, staging

SHA = "a1b2c3d4" + "0" * 32
TRUST = {"boss": True, "dev": False, "who": None}
RUN_STATES = ("queued", "in_progress", "completed", "waiting", "requested", "pending", "brand_new")
CONCLUSIONS = (None, "success", "neutral", "skipped", "failure", "cancelled", "timed_out", "action_required", "stale",
               "startup_failure", "brand_new", "")


def trust(login, context=None):
    return TRUST[login]


def run(status="completed", conclusion="success", name="e2e"):
    return {"name": name, "status": status, "conclusion": conclusion}


def status(context, state="success", creator="boss", description=""):
    return {"context": context, "state": state, "creator": creator, "description": description, "created_at": ""}


def python(facts, onto):
    """What the Python version says about the raw facts."""
    read = facts if facts["draft"] and not facts["ours"] else {
        **facts, "checks": staging.checks(facts["runs"], facts["statuses"]),
        "review": staging.verdict(facts["statuses"], staging.REVIEW, trust),
        "preflight": staging.verdict(facts["statuses"], staging.PREFLIGHT, trust)}
    return staging.why_not(read, onto), read


def typescript(facts, onto):
    sent = {**facts, "statuses": decision.settled(facts["statuses"], trust, staging.REVIEW, staging.PREFLIGHT)}
    return decision.about_pull(sent, onto, staging.ASKS)


def pulls():
    """Every mix of the facts that decide, with one or two values that stand for each kind."""
    runs = [[], [run()], [run(), run("in_progress", None, "slow")], [run("completed", "failure"), run("waiting", None, "fork")]]
    reviews = [[], [status(staging.REVIEW)], [status(staging.REVIEW, "failure", "boss", "score 0.41"), status(staging.REVIEW)],
               [status(staging.REVIEW, "success", "dev"), status(staging.REVIEW, "pending")],
               [status(staging.REVIEW, "success", "dev"), status(staging.REVIEW, "success", "who"),
                status(staging.REVIEW, "success", "dev")]]
    others = [[], [status("ci/x", "error"), status("ci/x"), status(staging.STAGING, "failure"), status(staging.PREFLIGHT)]]
    for draft, ours, labels, parked, base, mergeable, ran, review, other in itertools.product(
            (False, True), (False, True), ([], ["Hold", "bug"], ["PARKED"]), ("", "out of tries"), ("staging", "main"),
            (*("MERGEABLE", "CONFLICTING", "UNKNOWN"), "BRAND_NEW"), runs, reviews, others):
        yield {"draft": draft, "ours": ours, "labels": labels, "parked": parked, "base": base, "mergeable": mergeable,
               "sha": SHA, "runs": ran, "statuses": review + other}


def test_every_mix_of_facts_gets_the_same_reasons_for_a_pull_request():
    cases = list(pulls())
    said = decision.ask([typescript(facts, "staging") for facts in cases])
    for facts, answer in zip(cases, said):
        reasons, read = python(facts, "staging")
        assert answer["reasons"] == reasons, facts
        if answer["checks"] is None:
            continue
        for kind in ("failing", "waiting"):
            assert answer["checks"][kind] == read["checks"][kind], facts
        for name in ("review", "preflight"):
            assert (answer[name]["state"], answer[name]["description"]) == (read[name]["state"], read[name]["description"])
            assert answer[name]["ignored"] == ([] if read[name]["state"] else read[name]["ignored"])
    assert len(cases) == 7680


def test_every_run_state_conclusion_and_status_state_is_sorted_the_same():
    cases = [([run(*pair)], []) for pair in itertools.product(RUN_STATES, CONCLUSIONS)]
    cases += [([], [status("ci/x", state)]) for state in (*gh.STATUS_STATES, "brand_new", "")]
    said = decision.ask([decision.about_checks(SHA, *case) for case in cases])
    for case, answer in zip(cases, said):
        assert answer["reasons"] == staging.check_reasons(staging.checks(*case), SHA[:8]), case
