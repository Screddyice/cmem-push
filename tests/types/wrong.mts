/** Code that must not compile, one line for each rule the types carry. The type check fails when one of
 *  these lines is accepted. Nothing runs this file. */
import { TrustedStatus } from "../../src/cmem_push/decide/facts.mts";
import type { Check, Checks, CheckState, Conclusion, Decision, Pull, Question, Status,
  Verdict } from "../../src/cmem_push/decide/facts.mts";
import { checkReasons, landReasons } from "../../src/cmem_push/decide/decide.mts";
import { Listed } from "../../src/cmem_push/decide/triage.mts";
import type { Jev, Outcome, Settled } from "../../src/cmem_push/decide/triage.mts";

declare const status: Status;
declare const pull: Pull;
declare const said: string;

// @ts-expect-error refused, with no reason
export const silent: Decision = { may: false, reasons: [] };
// @ts-expect-error refused, and the reasons left out
export const unsaid: Decision = { may: false };
// @ts-expect-error allowed, with a reason not to
export const both: Decision = { may: true, reasons: ["checks failing: e2e"] };

// @ts-expect-error a word of GitHub's that nobody sorted under a check state
export const sorted: Record<Conclusion, CheckState> = { success: "green", failure: "failing" };
// @ts-expect-error text from GitHub that was not matched against the words we know
export const unread: Conclusion = said;
// @ts-expect-error a check state there is no reason text for
export const odd: Check = { name: "e2e", state: "skipped" };

// @ts-expect-error no checks at all, written as checks that hold nothing
export const none: Checks = { kind: "some", found: [] };
// @ts-expect-error looking for failing checks before asking whether there are any checks
export const missed = (checks: Checks) => checks.found;

// @ts-expect-error a status nobody checked the setter of
export const taken: Verdict = { kind: "set", status };
// @ts-expect-error an object that only looks like a trusted status
export const forged: TrustedStatus = { state: "success", description: "" };
// @ts-expect-error making one without the check
export const made = new TrustedStatus(status);
// @ts-expect-error using the answer of the check without looking whether it was a yes
export const hasty: Verdict = { kind: "set", status: TrustedStatus.check(status) };

// @ts-expect-error judging the checks of a draft that was never read
export const draft = pull.commit;
// @ts-expect-error a pull request whose checks were not read
export const blind = landReasons({ draft: "no", labels: [], parked: "", base: "a", mergeable: "MERGEABLE", asks: 3 }, "a");
// @ts-expect-error the raw list of runs is not a set of checks: an empty one would look fine
export const raw = checkReasons([], "a");

const about = { name: "MERGE", confidence: 0.9, reason: "fine" };
declare const label: Listed;
declare const heard: Jev;
// @ts-expect-error a verdict that lands the pull request and lists what must change first
export const landsWithGaps: Settled = { ...about, next: "land", gaps: ["add a test"] };
// @ts-expect-error the same with an empty list: there is no such field at all
export const landsWithRoom: Settled = { ...about, next: "land", gaps: [] };
// @ts-expect-error a verdict that asks for work and leaves the gap list out
export const unlisted: Settled = { ...about, next: "finish" };
// @ts-expect-error a next step this tool does not know
export const nowhere: Settled = { ...about, next: "merge", gaps: [] };
// @ts-expect-error a name nobody looked up in the repo's list
export const invented: Listed = { name: "MERGE", next: "land" };
// @ts-expect-error making a listed name without the list
export const listed = new Listed({ name: "MERGE", next: "land" });
// @ts-expect-error using the answer of the look-up without asking whether the name was there
export const unknown: Jev = { sure: true, label: Listed.find([], said), confidence: 0.9 };
// @ts-expect-error an answer JEV was not sure about, with a name in it
export const guess: Jev = { sure: false, label, said: "MERGE", confidence: 0.5 };
// @ts-expect-error reading the name before asking whether JEV was sure
export const eager = heard.label;
// @ts-expect-error it ends without a verdict and without a reason
export const unexplained: Outcome = { do: "block", reasons: [] };
// @ts-expect-error the next reviewer is asked although there is a verdict
export const asksAgain: Outcome = { do: "ask", verdict: { ...about, next: "land" } };

export function kind(question: Question): string {
  switch (question.ask) {
    case "land": return "a pull request";
    case "checks": return "a commit";
    case "triage": return "an opinion";
    // @ts-expect-error a kind of question without an answer ("status" here)
    default: return question satisfies never;
  }
}
