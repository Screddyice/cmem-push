/** Which findings of the combined review hold a release, when promote.hold_on is "serious". A finding goes out with
 *  the release only when a test confirmed it, JEV was sure that it does none of the four harms, and an issue holds
 *  it. Known has a field for each of the three; tests/types/wrong.mts holds what must not compile. */
import { some } from "./facts.mts";
import type { NonEmpty } from "./facts.mts";
import { hear } from "./triage.mts";
import type { Answer, Entry } from "./triage.mts";

export const HARMS: Readonly<Record<string, string>> = {
  wrong_merge: "could merge or promote something it should not",
  data_loss: "could lose or overwrite data",
  secret: "could expose a secret",
  stops_release: "could stop a release command from working",
};
const NONE = "none";
const LABELS: readonly Entry[] =
  [...Object.keys(HARMS).map((name): Entry => ({ name, next: "hold" })), { name: NONE, next: "land" }];

/** JEV was sure the finding does none of the harms. The constructor is private, so check() is the only way to one. */
export class Harmless {
  readonly #sure = true; // a private field: an object that merely looks the same is not one
  readonly confidence: number;
  private constructor(confidence: number) {
    this.confidence = confidence;
  }
  /** It, or why the finding holds the release. */
  static check(answer: Answer, threshold: number): Harmless | string {
    const jev = hear(answer, LABELS, threshold);
    if (!jev.sure) return `JEV was unsure what harm it could do (${jev.said}, ${jev.confidence.toFixed(2)})`;
    const { label: { name }, confidence } = jev;
    return name === NONE ? new Harmless(confidence) : `${HARMS[name]} (JEV, ${confidence.toFixed(2)})`;
  }
}

/** The number of the issue that holds a finding. */
export class Issue {
  readonly #checked = true;
  readonly number: number;
  private constructor(number: number) {
    this.number = number;
  }
  static at(number: unknown): Issue | null {
    return typeof number === "number" && Number.isSafeInteger(number) && number > 0 ? new Issue(number) : null;
  }
}

interface Confirmed {
  readonly state: "confirmed";
  readonly text: string;
  readonly answer: Answer | { readonly unasked: string }; // or why JEV was not asked
  readonly issue: Issue | null; // null: none yet
}
export const STATES = ["confirmed", "unproven", "disputed"] as const;
export type Finding = Confirmed | { readonly state: "unproven"; readonly text: string }
  | { readonly state: "disputed"; readonly text: string };

/** A finding that goes out with the release. */
export interface Known { readonly finding: Confirmed; readonly harm: Harmless; readonly issue: Issue }

export type Release =
  | { readonly do: "hold"; readonly reasons: NonEmpty<string> }
  | { readonly do: "file"; readonly findings: NonEmpty<Confirmed> } // these need an issue first
  | { readonly do: "release"; readonly known: readonly Known[] };

/** Why this finding holds the release, or Harmless. */
function weigh(finding: Confirmed, threshold: number): Harmless | string {
  const { answer } = finding;
  return "unasked" in answer ? `its harm was not asked: ${answer.unasked}` : Harmless.check(answer, threshold);
}

export function release(findings: readonly Finding[], threshold: number): Release {
  const reasons: string[] = [], unfiled: Confirmed[] = [], known: Known[] = [];
  for (const finding of findings) {
    if (finding.state === "unproven") reasons.push(`${finding.text}: not proven, so it cannot be let through`);
    if (finding.state !== "confirmed") continue; // a disputed one holds nothing
    const harm = weigh(finding, threshold), { issue } = finding;
    if (typeof harm === "string") reasons.push(`${finding.text}: ${harm}`);
    else if (issue) known.push({ finding, harm, issue });
    else unfiled.push(finding);
  }
  const held = some(reasons), missing = some(unfiled);
  return held ? { do: "hold", reasons: held } : missing ? { do: "file", findings: missing } : { do: "release", known };
}

/** The decision, and for each finding whether it holds and why, for the report. */
export function aboutRelease(findings: readonly Finding[], threshold: number) {
  const found = release(findings, threshold);
  return { do: found.do, reasons: found.do === "hold" ? found.reasons : [], findings: findings.map((finding) => {
    if (finding.state === "unproven") return { holds: true, why: "not proven" };
    if (finding.state === "disputed") return { holds: false, why: "disputed" };
    const harm = weigh(finding, threshold);
    return typeof harm === "string" ? { holds: true, why: harm }
      : { holds: false, why: `none of the harms that hold a release (JEV, ${harm.confidence.toFixed(2)})` };
  }) };
}
