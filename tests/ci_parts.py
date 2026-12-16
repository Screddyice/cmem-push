"""Print the test files of part K of N, so CI can run the suite in N jobs side by side.

    python tests/ci_parts.py K N        (1 <= K <= N, run from the repo root)

Every tests/**/test_*.py is in exactly one part, a file added later included, with nothing to edit
here. The files are taken in path order and cut into N runs of about equal weight. A file's weight
stands in for how long it takes: its size in bytes, times E2E_WEIGHT under tests/e2e, where each test
drives git in throwaway repos. Adding a file moves only the files at the cuts next to it. A bad K or
N, or a part with no files, is a usage error (exit 2).
"""
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
# Measured once: an e2e test file takes about 3 times as long per byte as a unit test file.
E2E_WEIGHT = 3


def list_test_files(tests=TESTS):
    return sorted(path.relative_to(tests.parent).as_posix() for path in tests.rglob("test_*.py"))


def weight(name, tests=TESTS):
    size = (tests.parent / name).stat().st_size
    return size * (E2E_WEIGHT if name.startswith("tests/e2e/") else 1.0)


def split(weights, parts):
    """weights: [(name, weight)] in path order. Returns N lists, each a run of names in that order.

    A file goes to the part its weight's midpoint falls in, so the cuts sit at equal shares of the
    total and every file lands once."""
    total = sum(w for _, w in weights) or 1
    result, done = [[] for _ in range(parts)], 0.0
    for name, w in weights:
        result[min(parts - 1, int(parts * (done + w / 2) / total))].append(name)
        done += w
    return result


def part(k, n, tests=TESTS):
    names = list_test_files(tests)
    return split([(name, weight(name, tests)) for name in names], n)[k - 1]


def main(argv=None, tests=TESTS):
    argv = sys.argv[1:] if argv is None else argv
    try:
        k, n = (int(value) for value in argv)
    except ValueError:
        print("usage: python tests/ci_parts.py K N, two whole numbers with 1 <= K <= N", file=sys.stderr)
        return 2
    if not 1 <= k <= n:
        print(f"usage: part {k} of {n} does not exist; K runs from 1 to N", file=sys.stderr)
        return 2
    names = part(k, n, tests)
    if not names:
        print(f"usage: part {k} of {n} has no test files; use fewer parts", file=sys.stderr)
        return 2
    print("\n".join(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
