/** Code that must not compile, one line for each rule the types carry. The type check fails when one of
 *  these lines is accepted. Nothing runs this file. */
import { TrustedStatus } from "../../src/cmem_push/decide/facts.mts";
import type { Check, Checks, CheckState, Conclusion, Decision, Pull, Question, Status,
  Verdict } from "../../src/cmem_push/decide/facts.mts";
import { checkReasons, landReasons } from "../../src/cmem_push/decide/decide.mts";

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

export function kind(question: Question): string {
  switch (question.ask) {
    case "land": return "a pull request";
    case "checks": return "a commit";
    // @ts-expect-error a kind of question without an answer ("status" here)
    default: return question satisfies never;
  }
}
