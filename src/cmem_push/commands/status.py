"""status: recent runs in this repo, how long PRs took to open, and the last stage and promote."""
from statistics import median

from .. import cli, config, ledger


def register(subparsers):
    parser = subparsers.add_parser("status", help="recent runs, PR timings, last stage and promote")
    parser.set_defaults(func=run)


def _seconds(ms) -> str:
    return f"{ms / 1000:.1f}s"


def _line(run: dict) -> str:
    return (f"{run['started_at']}  {run['command']:<10}{run['outcome']:<8}{_seconds(run['duration_ms']):>8}"
            f"  {run['branch']} {run['sha'][:8]}")


def run(args) -> int:
    repo = args.slug or str(args.repo)
    runs = ledger.recent_runs(10, repo=repo)
    # Only a pr run that ended ok opened a PR; a run that failed a gate early would make opening look fast.
    times = [r["duration_ms"] for r in ledger.recent_runs(1000, command="pr", repo=repo, outcome="ok")]
    data = {"repo": repo, "channel": config.channel(), "runs": runs,
            "pr": {"count": len(times), "last_ms": times[0] if times else None,
                   "median_ms": int(median(times)) if times else None},
            "last_stage": ledger.last("stage", repo=repo), "last_promote": ledger.last("promote", repo=repo)}
    lines = [f"{repo} ({data['channel']} channel)", *(_line(r) for r in runs)]
    lines.append(f"PRs opened: {len(times)}" + (
        f", last {_seconds(times[0])}, median {_seconds(median(times))}" if times else ""))
    for name in ("stage", "promote"):
        last = data[f"last_{name}"]
        lines.append(f"last {name}: {_line(last) if last else 'never'}")
    cli.emit(args, data, "\n".join(lines))
    return 0
