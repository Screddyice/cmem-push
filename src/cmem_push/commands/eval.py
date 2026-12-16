"""eval: run the reviewers on labelled cases and store how each one did.

    cmem-push eval review [--reviewers a,b] [--cases GLOB] [--limit N] [--jobs 3] [--resume]

Every reviewer is asked every case once. A reviewer that is signed out or out of credits is skipped
for the rest of the run, named, and gets no result: that is not a miss. A reviewer that timed out or
gave no usable reply gets a result with the error, which is never a pass. JEV judges each answer
(evalscore.py); an answer JEV could not judge is not stored, and the run then ends blocked (exit 3).

--jobs N asks up to N reviewers at the same time. One reviewer still gets one case at a time, so the
seconds measured for it are its own and not the length of its queue. --resume goes on with the newest
run of the suite: it asks only the pairs that have no result yet. Nothing here runs in CI.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from .. import CmemError, cli, config, evalcases, evalscore, evalstats, jev, jury, progress, records, reviewing, steps

NEEDS_REPO = False  # the cases ship with this tool, so the reviewers can be measured from anywhere
SUITES = ("review", "triage")
JEV_FAILURES = 3  # this many answers in a row that JEV could not judge end the run


def register(subparsers):
    parser = subparsers.add_parser("eval", help="measure the reviewers on cases whose answer is known")
    parser.add_argument("suite", choices=SUITES, help="review: the labelled pull requests in evals/review/cases")
    parser.add_argument("--reviewers", default="", help="reviewer names joined by commas (default: the jury's order)")
    parser.add_argument("--cases", metavar="GLOB", help="only the cases whose id matches")
    parser.add_argument("--limit", type=int, metavar="N", help="only N cases, defect and clean in turn")
    parser.add_argument("--jobs", type=int, default=3, metavar="N", help="reviewers asked at the same time (default 3)")
    parser.add_argument("--resume", action="store_true", help="go on with the newest run: ask only what has no result")
    parser.add_argument("--ledger", metavar="FILE", help="triage suite: the imported ledger with the known outcomes")
    parser.set_defaults(func=run)


def run(args) -> int:
    if args.suite == "triage":
        raise CmemError("eval triage is not built yet: it replays the triage command on closed PRs, "
                        "and no triage command is in this version")
    if args.jobs < 1:
        raise CmemError("--jobs must be 1 or more", exit_code=2)
    settings = args.config or config.DEFAULTS
    author, into = settings["review"]["author"], settings["base"] or "staging"
    with steps.step(args, "cases"):
        cases = evalcases.select(evalcases.load(evalcases.folder(args.repo)), args.cases, args.limit)
        earlier = _earlier([case.id for case in cases]) if args.resume else None
    models = reviewing.Run()
    with steps.step(args, "reviewers"):
        order = jury.reviewers(author, models)
        asked = list(dict.fromkeys(name.strip() for name in args.reviewers.split(",") if name.strip()))
        reviewers = [name for name in asked or (earlier["reviewers"] if earlier else order)
                     if name not in models.skipped]
        if not reviewers:
            raise CmemError("; ".join(["no reviewer to ask", *_out(models)]))
        if not config.jev_launcher().is_file():  # found out now, not after the first reviewer has been paid for
            raise CmemError(f"JEV launcher not found: {config.jev_launcher()}; eval needs JEV to judge the answers")
    done = {(row["case_id"], row["reviewer"]) for row in earlier["rows"]} if earlier else set()
    todo = {name: [case for case in cases if (case.id, name) not in done] for name in reviewers}
    pairs = sum(len(left) for left in todo.values())
    most = pairs + sum(case.label == "defect" for left in todo.values() for case in left)
    progress.say((f"eval review, resuming eval run {earlier['id']}" if earlier else
                  f"eval review: {len(cases)} cases x {len(reviewers)} reviewers")
                 + f": {pairs} reviewer calls and at most {most} JEV calls"
                 + ("" if pairs else "; nothing left to ask"))
    eval_run = earlier["id"] if earlier else records.start_eval_run("review", len(cases), reviewers)
    args.detail.update(suite="review", eval_run=eval_run, resumed=bool(earlier))
    results, unscored, stopped = [], [], ""
    try:
        with steps.step(args, "ask and score"):
            stopped = _ask_all(models, eval_run, todo, author, into, results, unscored, args.jobs)
    finally:  # whatever ended the run, what it cost and who was out are kept with it
        # A sitting that was killed never closed its run, so that run has no cost on record yet.
        records.finish_eval_run(eval_run, ((earlier["jev_cost"] or 0.0) if earlier else 0.0) + models.jev_cost)
        args.detail.update(results=len(results), unscored=len(unscored), skipped=models.skipped,
                           timed_out=models.timed_out, notes=models.notes, jev_cost=models.jev_cost,
                           jev_calls=models.jev_calls)
    place = {case.id: at for at, case in enumerate(cases)}
    results.sort(key=lambda result: (place[result["case_id"]], reviewers.index(result["reviewer"])))
    # With a resumed run, what the earlier sittings stored too. Lanes finish in any order, so the rows are put
    # in the order the reviewers were given: the summary then reads the same on every run.
    turn = {name: at for at, name in enumerate(reviewers)}
    stored = sorted(records.eval_results(run_id=eval_run), key=lambda row: turn.get(row["reviewer"], len(turn)))
    report, unsure = evalstats.summary(stored), sum(result["unsure"] for result in results)
    data = {"suite": "review", "eval_run": eval_run, "resumed": bool(earlier), "cases": len(cases),
            "reviewers": reviewers, "results": results, "summary": report, "unsure": unsure, "unscored": unscored,
            "skipped": models.skipped, "timed_out": models.timed_out, "notes": models.notes,
            "jev": {"calls": models.jev_calls, "cost": models.jev_cost}}
    lines = [_line(result) for result in results] + ["", evalstats.render(report, models.skipped)]
    if unsure:
        lines.append(f"JEV was unsure on {unsure} answers (a probability between {evalscore.UNSURE[0]} and "
                     f"{evalscore.UNSURE[1]}); read those results before trusting the catch rate")
    lines += [f"note: {note}" for note in models.notes]
    lines.append(f"{len(results)} results stored in eval run {eval_run}; JEV: {models.jev_calls} calls, "
                 f"${models.jev_cost:.4f}")
    cli.emit(args, data, "\n".join(lines))
    if stopped or unscored:
        raise CmemError(stopped or f"JEV could not judge {len(unscored)} answers and nothing was stored for them: "
                        + "; ".join(unscored[:3]) + f". `cmem-push eval review --resume` asks them again")
    if not any(not row["error"] for row in stored):
        every = all(name in models.skipped for name in reviewers)
        why = _out(models) + [f"{row['reviewer']}: {row['error']}" for row in stored[:3]]
        raise CmemError(("every reviewer was skipped" if every else "no reviewer answered") + ": " + "; ".join(why))
    return 0


def _earlier(case_ids: list[str]) -> dict:
    """The newest review run and its results, for --resume. The selection must be the run's: the same
    number of cases, and every case the run already holds a result for. Otherwise the run would end up
    measuring its reviewers on different cases and its numbers would compare nothing."""
    runs = records.eval_runs("review")
    if not runs:
        raise CmemError("no eval run to resume; run `cmem-push eval review` first", exit_code=2)
    run = runs[-1]
    if run["cases"] != len(case_ids):
        raise CmemError(f"eval run {run['id']} was started on {run['cases']} cases and this command selects "
                        f"{len(case_ids)}; pass the same --cases and --limit as that run", exit_code=2)
    rows = records.eval_results(run_id=run["id"])
    other = sorted({row["case_id"] for row in rows} - set(case_ids))
    if other:
        raise CmemError(f"eval run {run['id']} holds results for cases this command does not select "
                        f"({', '.join(other[:3])}); pass the same --cases and --limit as that run", exit_code=2)
    return {**run, "rows": rows}


def _out(models) -> list[str]:
    return [f"{name}: {why}" for name, why in models.skipped.items()]


def _ask_all(models, eval_run, todo, author, into, results, unscored, jobs) -> str:
    """Ask and store every pair in todo ({reviewer: its cases}), one lane per reviewer and up to jobs
    lanes at once. Returns why the run was cut short, or "" when it went to the end."""
    lock, stop, state = threading.Lock(), threading.Event(), {"streak": 0, "why": ""}

    def lane(reviewer, cases):
        try:
            for case in cases:
                if stop.is_set() or reviewer in models.skipped:
                    return  # the run is over, or this reviewer is out for it: not waited on, not retried
                result = _one(models, lock, eval_run, case, reviewer, author, into)
                with lock:
                    if isinstance(result, str):
                        unscored.append(f"{case.id} by {reviewer}: {result}")
                        state["streak"] += 1
                        if state["streak"] >= JEV_FAILURES and not stop.is_set():
                            state["why"] = (f"JEV could not judge {state['streak']} answers in a row ({result}); eval "
                                            f"run {eval_run} was cut short. `cmem-push eval review --resume` goes on")
                            stop.set()
                    elif result is not None:
                        state["streak"] = 0 if not result["error"] else state["streak"]
                        results.append(result)
        except BaseException:
            stop.set()  # a lane that broke ends the others at their next case
            raise

    pool = ThreadPoolExecutor(max_workers=jobs)
    try:
        for done in [pool.submit(lane, reviewer, cases) for reviewer, cases in todo.items()]:
            done.result()  # raises what the lane raised
    finally:
        stop.set()  # also on Ctrl-C: the lanes end after the case they are on, and --resume goes on from there
        pool.shutdown(wait=True)
    return state["why"]


def _one(models, lock, eval_run, case, reviewer, author, into):
    """One reviewer on one case: the result as the ledger now holds it, None when the reviewer is
    skipped, or the reason as text when JEV could not judge the answer (nothing is stored then)."""
    result = {"case_id": case.id, "label": case.label, "reviewer": reviewer, "category": case.category, "model": "",
              "verdict": "", "named": None, "caught": None, "evidence_match": None, "false_alarm": None, "noise": 0,
              "score": None, "seconds": 0.0, "error": "", "unsure": False}
    try:  # the slow part, outside the lock. It touches only this reviewer's entries in models
        review = reviewing.ask_review(models, [reviewer], reviewing.INSTRUCTIONS, evalscore.content(case), author)
    except reviewing.ReviewBlocked as exc:
        tried = exc.tried[-1] if exc.tried else {"outcome": jury.SKIPPED}
        if tried["outcome"] == jury.SKIPPED:
            return None
        result.update(model=tried["model"] or "", seconds=tried["seconds"], error=tried["reason"] or tried["outcome"])
        review = None
    with lock:  # JEV's counters and the ledger take one writer at a time
        if review is not None:
            result.update(model=review.model or "", verdict=review.verdict, seconds=review.seconds)
            try:
                result.update(asdict(evalscore.judge(models, case, review, into)))
            except (jev.JevError, reviewing.ReviewBlocked) as exc:
                # Only an answer that was never sent is this reviewer's error: one that matches the secret pattern
                # (refused) or is too long for JEV to read whole (blocked with no JEV error behind it). Live review
                # could not use it either, and asking again would not change that. Anything else is JEV failing,
                # including a reply without a number for the merge score: asking again later can work.
                sent = exc.__cause__ if isinstance(exc, reviewing.ReviewBlocked) else exc
                if isinstance(sent, jev.JevError) and not sent.refused:
                    return str(exc)
                result["error"] = f"the answer could not be judged: {exc}"
        stored = {key: value for key, value in result.items() if key != "unsure"}
        records.add_eval_result(eval_run, stored.pop("case_id"), stored.pop("label"), stored.pop("reviewer"), **stored)
    return result


def _line(result: dict) -> str:
    if result["error"]:
        said = f"error: {result['error']}"
    elif result["label"] == "clean":
        said = ("false alarm" if result["false_alarm"] else "no alarm") + f", noise {result['noise']}"
    else:
        said = "caught" if result["caught"] else "seen, not stopped" if result["named"] else "missed"
    score = "" if result["score"] is None else f"  score {result['score']:.2f}"
    return f"{result['case_id']:<44}{result['reviewer']:<10}{said}{score}"
