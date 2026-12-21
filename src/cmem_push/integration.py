"""The combined review: one adversarial review of everything staging holds that production does not.

    found = integration.review(args, cfg, staging_sha, production_sha)

Each pull request was reviewed alone, so two that touch the same file were never read together.
This reviews their sum with the code `review` uses: the reviewer order from routing (never the
author's model family), judging's rounds and merge score, and a blocking finding put to the proof
before it blocks. The diff is read from the pinned commits, and the verdict is about that staging
commit only. A diff that matches a secret pattern is sent to no model and fails. No reviewer or no
score raises ReviewBlocked (exit 3), and then no status is set.

A diff cut into pieces keeps, in this run's ledger row, which pieces passed (by piece digest), also when
the review as a whole fails. A later combined review of the same repo does not send such a piece again
while its digest is the same (remembered.combined_passes); force asks about every piece.

With promote.hold_on "serious", a confirmed finding that does none of the four harms of decide/release.mts does
not block. Its piece is scored with it in view and kept as passed, and the finding is kept in the same row
(remembered.combined_known). While the change to its file is the same it counts in every later review, whether
its piece is carried or asked again; a change to that file or force forgets it. settle() then finds or files an
issue for each.
"""
from types import SimpleNamespace

from . import CmemError, config, context, gitio, judging, known, paths, pieces, promotion, proving, pullreview, \
    remembered, routing, staging
from .secrets import SECRET, has_secret

CONTEXT = staging.INTEGRATION
NUMBER = "integration"  # stands for a pull request number where the proof keeps its tests


def _text(cfg, numbers, shared) -> str:
    """What the reviewer reads in place of a pull request's title and description."""
    listed = ", ".join(f"#{number}" for number in numbers) or "no merged pull request that could be found"
    lines = [f"Combined review of {cfg.base} before it goes to {cfg.production}.",
             f"It holds these merged pull requests: {listed}. Each was reviewed on its own; review them together.",
             "Look for changes that are fine alone and break together: two edits to the same function or file, "
             "a caller one changed and another relies on, a migration and code that disagree."]
    if shared:
        lines.append("Files more than one of them changed: "
                     + "; ".join(f"{path} ({', '.join(f'#{n}' for n in found)})" for path, found in shared.items()))
    return "\n".join(lines)


def review(args, cfg, candidate: str, production: str, force: bool = False) -> dict:
    """Review production..candidate. Returns {"outcome", "reason", "rounds", "prs", "overlap", "notes",
    "pieces"}; outcome is "pass", "fail", "unsure" or "nothing" (staging holds nothing production does not).
    "known" holds the entries of known.py it would go out with. pieces is {"total", "asked", "carried"}: the
    whole diff counts as one piece, and carried ones passed in an earlier combined review and were not sent this
    time. force carries nothing."""
    repo, slug, run = args.repo, args.slug, args.run
    found = {"outcome": "nothing", "reason": f"{cfg.base} holds nothing {cfg.production} does not", "rounds": [],
             "prs": [], "overlap": {}, "notes": run.notes, "known": [], "pieces": {"total": 0, "asked": 0, "carried": 0}}
    start = gitio.merge_base(repo, production, candidate)
    diff = paths.diff(repo, start, candidate)
    names = list(dict.fromkeys(item.path for item in paths.split_diff(diff)))
    if not names:
        return found
    if has_secret(diff):  # the jury and JEV would refuse it too; said here so the status says why
        hits = paths.pattern_hits(diff, [{"name": "secret", "pattern": SECRET.pattern}])
        where = ", ".join(dict.fromkeys(f"{hit['path']}:{hit['line']}" for hit in hits)) or "in a removed line"
        found.update(outcome="fail", reason=f"the diff matches a secret pattern ({where}), so it was sent to no model")
        return found
    changed, _ = promotion.cargo(repo, slug, production, candidate)
    found["prs"], found["overlap"] = sorted(changed), promotion.overlap(changed, promotion.ignored(cfg))
    noted = SimpleNamespace(notes=run.notes)  # _sent says in notes what it left out of the diff
    rules = context.load(repo, production, list(cfg.review.context_files), cfg.review.context_chars, about=names)
    serious = cfg.promote.hold_on == "serious"
    before = [] if force else known.standing(remembered.combined_known(kept_under(args)), diff)
    fresh = force or (before and not serious)  # under "any" a piece with a known finding never passed: ask again
    subject = judging.Subject(
        pr_text=_text(cfg, found["prs"], found["overlap"]),
        diff=pullreview._sent(repo, cfg, start, candidate, diff, noted),
        stat=gitio.diff_stat(repo, start, candidate), names=names, pairs=list(cfg.split.pairs),
        file_map=lambda: pieces.file_map(names, lambda name: pullreview._start(repo, candidate, name)),
        checks=pullreview._checks(slug, candidate), rules=rules.text(),
        passed={} if fresh else remembered.combined_passes(kept_under(args)))
    summary = subject.pr_text + "\n\nChanged files:\n" + "\n".join(names[:200])
    size = len(diff.encode("utf-8", "surrogateescape"))
    route = routing.route(run, cfg, cfg.review.author, summary,
                          {"title": f"combined review of {cfg.base}", "paths": names, "bytes": size})
    scored = config.Config(cfg)
    scored["base"] = cfg.production  # the score asks whether this is safe to merge into production
    with proving.Prover(run, cfg, repo, slug, NUMBER, candidate) as proof:
        rule = known.Rule(run, repo, cfg.base, candidate, diff) if serious else None
        outcome = judging.judge(run, scored, route.order, subject, (), prove=proof.prove, weigh=rule and rule.weigh)
    if serious:  # those of every round: a later look that misses one does not undo its proof
        found["known"] = known.unique([*before, *(item.known for one in outcome.rounds for item in one.items if item.known)])
    remembered.keep_combined(args, outcome.passes, found["known"])  # before any status is set, as a pull request's
    asked = {part.index for one in outcome.rounds for part in one.parts}
    found["pieces"] = {"total": max(outcome.pieces, 1), "asked": len(asked), "carried": len(outcome.reused)}
    found.update(outcome=outcome.decision, reason=outcome.reason, routed_by=route.routed_by, score=outcome.score,
                 rounds=[{"round": one.number, "reviewers": one.reviewers, "score": one.score,
                          "findings": [item.to_dict() for item in one.items]} for one in outcome.rounds])
    return found


def settle(args, found: dict, quiet: bool) -> None:
    """Before a success is set: every known finding of a review that passed has an open issue. quiet files
    nothing. A finding that cannot be filed raises (exit 3). The last word is the decision's: without an issue
    number for each it is no release."""
    entries = found["known"]
    if found["outcome"] != judging.PASS or not entries:
        return
    said = known.decide([{**entry, "issue": None} for entry in entries])
    if said["do"] == "file":
        known.look_up(args.slug, entries)
        if quiet:
            return
        known.file(args.slug, entries)
        said = known.decide(entries)
    if said["do"] == "file":
        raise CmemError("a known finding has no issue, so nothing is released")
    if said["do"] == "hold":  # an entry an earlier version kept, which the rule no longer lets through
        found.update(outcome=judging.FAIL, reason=f"{'; '.join(said['reasons'])} (--force asks again)")


def kept_under(args) -> str:
    """The repo as its ledger rows name it: what combined passes are kept and looked up under."""
    return args.slug or str(args.repo)
