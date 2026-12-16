/** The triage verdict of one pull request: does a reviewer's opinion settle it, is the next reviewer asked, or
 *  does it end without a verdict, and why. tests/types/wrong.mts holds what must not compile. */
import { some } from "./facts.mts";
import type { NonEmpty } from "./facts.mts";

export const NEXT = ["land", "finish", "close", "hold", "block"] as const;
export type Next = (typeof NEXT)[number];
export interface Entry { readonly name: string; readonly next: Next }

/** A verdict from the repo's own list. The constructor is private, so find() is the only way to get one. */
export class Listed {
  readonly #listed = true; // a private field: an object that merely looks the same is not one
  readonly name: string;
  readonly next: Next;
  private constructor(entry: Entry) {
    this.name = entry.name;
    this.next = entry.next;
  }
  static find(list: readonly Entry[], said: string): Listed | null {
    const entry = list.find(({ name }) => name === said);
    return entry ? new Listed(entry) : null;
  }
}

/** What JEV sent. null: that part was missing or had another shape, which counts as unsure. */
export interface Answer {
  readonly choice: string | null;
  readonly confidence: number | null;
  readonly odds: ReadonlyMap<string, number> | null;
}
/** JEV names a verdict only when it is sure. Unsure is a state of its own, with words to report and no label. */
export type Jev =
  | { readonly sure: true; readonly label: Listed; readonly confidence: number }
  | { readonly sure: false; readonly said: string; readonly confidence: number };

export const LABELS = ["blocking", "minor", "none"] as const; // "none": the reviewer gave the finding no label
export interface Finding { readonly label: (typeof LABELS)[number]; readonly text: string }
export interface Opinion {
  readonly reviewer: string;
  readonly says: Listed;
  readonly reason: string;
  readonly findings: readonly Finding[];
  readonly jev: Jev;
}

export const REVIEWERS = ["left", "none left", "none answered"] as const;
export interface Triage {
  readonly opinions: readonly Opinion[]; // oldest first
  readonly rounds: number; // how many opinions there may be
  readonly reviewers: (typeof REVIEWERS)[number];
}

interface About { readonly name: string; readonly confidence: number; readonly reason: string }
/** A settled verdict. One that lands the pull request has no field for something that must change first. */
export type Settled =
  | (About & { readonly next: "land"; readonly gaps?: never })
  | (About & { readonly next: Exclude<Next, "land">; readonly gaps: readonly string[] });

export type Outcome =
  | { readonly do: "ask" }
  | { readonly do: "settle"; readonly verdict: Settled }
  | { readonly do: "block"; readonly reasons: NonEmpty<string> };

const GAP = 0.2; // between JEV's two likeliest labels
const ENDED = { "none left": "no other reviewer to ask", "none answered": "no other reviewer answered" } as const;

/** Sure: enough confidence, a clear lead over the next label, and the chosen label is the likeliest one. */
export function hear({ choice, confidence, odds }: Answer, list: readonly Entry[], threshold: number): Jev {
  const label = choice === null || choice === "needs_review" ? null : Listed.find(list, choice);
  if (label && confidence !== null && odds) {
    const [first = 0, second] = [...odds.values()].sort((a, b) => b - a);
    const clear = second === undefined || Math.round((first - second) * 1e6) / 1e6 >= GAP;
    if (confidence >= threshold && clear && odds.get(label.name) === first) return { sure: true, label, confidence };
  }
  return { sure: false, said: choice ?? "no label", confidence: confidence ?? 0 };
}

interface Weighed { readonly settled: Settled | null; readonly but: string | null; readonly minor: readonly string[] }

/** Only a finding the reviewer itself labelled [minor] can wait until after the pull request lands. */
export function weigh({ says, reason, findings, jev }: Opinion): Weighed {
  if (!jev.sure || jev.label.name !== says.name) return { settled: null, but: null, minor: [] };
  const { name, next } = says, about = { name, confidence: jev.confidence, reason };
  if (next !== "land") return { settled: { ...about, next, gaps: findings.map(({ text }) => text) }, but: null, minor: [] };
  const minor = findings.filter(({ label }) => label === "minor").map(({ text }) => text);
  const gaps = findings.length - minor.length;
  return gaps
    ? { settled: null, but: `${name} lands it, with ${gaps} thing${gaps > 1 ? "s" : ""} that must change first`, minor }
    : { settled: { ...about, next }, but: null, minor };
}

const heard = (jev: Jev): string =>
  jev.sure ? `JEV said ${jev.label.name}` : `JEV was unsure (${jev.said} at ${jev.confidence.toFixed(2)})`;

export function outcome({ opinions, rounds, reviewers }: Triage): Outcome {
  const verdict = opinions.map((opinion) => weigh(opinion).settled).find((settled) => settled !== null);
  if (verdict) return { do: "settle", verdict };
  const full = opinions.length >= rounds;
  if (!full && reviewers === "left") return { do: "ask" };
  const said = opinions.map((opinion) => {
    const { but } = weigh(opinion);
    return `${opinion.reviewer} said ${opinion.says.name} and ${heard(opinion.jev)}${but === null ? "" : ` (${but})`}`;
  });
  const ended = full || reviewers === "left" ? [] : [ENDED[reviewers]];
  return { do: "block", reasons: some([...said, ...ended]) ?? ["no reviewer may be asked"] };
}

/** The outcome, and for each opinion what JEV said of it, for the report and the next reviewer. */
export function aboutTriage(asked: Triage) {
  return { outcome: outcome(asked), opinions: asked.opinions.map((opinion) => {
    const { but, minor } = weigh(opinion), { jev } = opinion;
    return { jev: jev.sure ? jev.label.name : jev.said, sure: jev.sure, confidence: jev.confidence, but, minor };
  }) };
}
