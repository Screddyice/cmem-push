/** The decision: may this commit or pull request move on, and if not, every reason. It reads nothing and
 *  changes nothing. */
import { some, TrustedStatus } from "./facts.mts";
import type { Check, Checks, CheckState, Commit, Conclusion, Decision, Pull, Question, Reason, Run, StatusState,
  Verdict } from "./facts.mts";
import { aboutRelease } from "./release.mts";
import { aboutTriage } from "./triage.mts";

const OWN = "cmem-push/"; // this tool's own statuses say nothing about the code, so they are no checks
const REVIEW = `${OWN}review`;
const PREFLIGHT = `${OWN}preflight`;

// One entry for every word: a word without one does not compile.
const CONCLUDED: Readonly<Record<Conclusion, CheckState>> = {
  success: "green", neutral: "green", skipped: "green", action_required: "waiting", failure: "failing",
  cancelled: "failing", timed_out: "failing", stale: "failing", startup_failure: "failing", unrecognised: "failing",
};
const REPORTED: Readonly<Record<StatusState, CheckState>> = {
  success: "green", pending: "running", failure: "failing", error: "failing", unrecognised: "failing",
};
const HELD: Readonly<Record<Exclude<CheckState, "green">, string>> = {
  failing: "checks failing", running: "checks still running", waiting: "checks waiting for a maintainer's approval",
};

export function decision(reasons: readonly Reason[]): Decision {
  const found = some(reasons);
  return found ? { may: false, reasons: found } : { may: true };
}

const stateOf = (run: Run): CheckState => (run.at === "completed" ? CONCLUDED[run.conclusion] : run.at);

/** Some CI reports with a commit status, so one counts as a check: the newest of each context. */
export function checksOn(commit: Commit): Checks {
  const reported = new Map<string, Check>();
  for (const { context, state } of commit.statuses) {
    if (!context.startsWith(OWN) && !reported.has(context)) {
      reported.set(context, { name: context, state: REPORTED[state] });
    }
  }
  const found = some([...commit.runs.map((run) => ({ name: run.name, state: stateOf(run) })), ...reported.values()]);
  return found ? { kind: "some", found } : { kind: "none" };
}

export function named(checks: Checks, state: CheckState): string[] {
  return checks.kind === "none" ? [] : checks.found.filter((check) => check.state === state).map(({ name }) => name);
}

export function checkReasons(checks: Checks, sha: string): Reason[] {
  if (checks.kind === "none") return [`has no checks on ${sha.slice(0, 8)}`];
  return (["failing", "running", "waiting"] as const).flatMap((state) => {
    const names = named(checks, state);
    return names.length ? [`${HELD[state]}: ${names.join(", ")}`] : [];
  });
}

/** The newest status of this context that a trusted account set. */
export function verdictOn(commit: Omit<Commit, "runs">, context: string): Verdict {
  const ignored = new Set<string>(), unchecked = new Set<string>();
  for (const status of commit.statuses) {
    if (status.context !== context) continue;
    if (status.setter === "unasked") throw new Error(`nobody looked up who set ${context}`);
    const trusted = TrustedStatus.check(status);
    if (trusted) return { kind: "set", status: trusted };
    (status.setter === "unknown" ? unchecked : ignored).add(status.creator);
  }
  return { kind: "none", ignored: [...ignored], unchecked: [...unchecked] };
}

export function statusReasons(found: Verdict, context: string, sha: string): Reason[] {
  const short = sha.slice(0, 8);
  if (found.kind === "set") {
    const { state, description } = found.status;
    return state === "success" ? [] : [`${context} is ${state} on ${short}${description && ` (${description})`}`];
  }
  const reasons = [
    ...found.ignored.map((who) => `the ${context} status is from ${who}, who is neither an admin nor a trusted reviewer`),
    ...found.unchecked.map((who) => `cannot tell whether ${who} may set ${context}: GitHub refused the permission question`),
  ];
  return reasons.length ? reasons : [`no ${context} status on ${short}`];
}

/** A draft of ours with no other reason is ready: stage marks it ready for review just before it lands it. */
export function landReasons(pull: Pull, onto: string): Reason[] {
  if (pull.draft === "theirs") return ["is a draft"];
  const labels = new Set(pull.labels.map((label) => label.toLowerCase())), reasons: Reason[] = [];
  if (labels.has("hold")) reasons.push("has the hold label");
  if (labels.has("parked")) reasons.push(`is parked${pull.parked && `: ${pull.parked}`}`);
  if (pull.base !== onto) reasons.push(`targets ${pull.base}, not ${onto}`);
  if (pull.mergeable === "CONFLICTING") reasons.push(`conflicts with ${onto}: left for resolve`);
  else if (pull.mergeable !== "MERGEABLE") {
    reasons.push(`GitHub has not said whether it can be merged (asked ${pull.asks} more times)`);
  }
  reasons.push(...checkReasons(checksOn(pull.commit), pull.commit.sha),
    ...statusReasons(verdictOn(pull.commit, REVIEW), REVIEW, pull.commit.sha));
  return reasons.length && pull.draft === "ours"
    ? [...reasons, "stays a draft: stage marks it ready for review only when nothing else holds it"] : reasons;
}

const aboutChecks = (commit: Commit) => {
  const checks = checksOn(commit);
  return { failing: named(checks, "failing"), waiting: named(checks, "waiting"),
    decision: decision(checkReasons(checks, commit.sha)) };
};

const aboutStatus = (commit: Omit<Commit, "runs">, context: string) => {
  const found = verdictOn(commit, context), set = found.kind === "set";
  return { state: set ? found.status.state : null, description: set ? found.status.description : "",
    ignored: set ? [] : found.ignored, decision: decision(statusReasons(found, context, commit.sha)) };
};

export function answer(question: Question) {
  switch (question.ask) {
    case "checks": return aboutChecks(question.commit);
    case "status": return aboutStatus(question.commit, question.context);
    case "triage": return aboutTriage(question.triage);
    case "release": return aboutRelease(question.findings, question.threshold);
    case "land": {
      const { pull, onto } = question, read = pull.draft === "theirs" ? null : pull.commit;
      return { decision: decision(landReasons(pull, onto)), checks: read && aboutChecks(read),
        review: read && aboutStatus(read, REVIEW), preflight: read && aboutStatus(read, PREFLIGHT) };
    }
    default: return question satisfies never;
  }
}
