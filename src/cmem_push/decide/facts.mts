/** What a decision is made from, and what it can be. Each rule that can be a type is one here, so code
 *  that breaks it does not compile; tests/types/wrong.mts holds one wrong line for each. */

import type { Finding } from "./release.mts";
import type { Triage } from "./triage.mts";

export type NonEmpty<T> = readonly [T, ...T[]];
export function some<T>(items: readonly T[]): NonEmpty<T> | null {
  const [first, ...rest] = items;
  return first === undefined ? null : [first, ...rest];
}

export type Reason = string;

/** It may move on, or every reason it may not. "Refused, no reason" and "allowed, but" cannot be written. */
export type Decision =
  | { readonly may: true; readonly reasons?: never }
  | { readonly may: false; readonly reasons: NonEmpty<Reason> };

/** GitHub's words. A word it adds later is read as "unrecognised", which is never green. */
export const CONCLUSIONS = ["success", "neutral", "skipped", "failure", "cancelled", "timed_out",
  "action_required", "stale", "startup_failure"] as const;
export const STATUS_STATES = ["success", "pending", "failure", "error"] as const;
export const MERGEABLE = ["MERGEABLE", "CONFLICTING", "UNKNOWN"] as const;
export type Known<T extends readonly string[]> = T[number] | "unrecognised";
export type Conclusion = Known<typeof CONCLUSIONS>;
export type StatusState = Known<typeof STATUS_STATES>;
export type Mergeable = Known<typeof MERGEABLE>;

export type Run =
  | { readonly name: string; readonly at: "running" | "waiting" }
  | { readonly name: string; readonly at: "completed"; readonly conclusion: Conclusion };

/** Whether the account that set a status counts for that context. "unasked": Python did not look it up. */
export const SETTERS = ["trusted", "untrusted", "unknown", "unasked"] as const;
export type Setter = (typeof SETTERS)[number];
export interface Status {
  readonly context: string;
  readonly state: StatusState;
  readonly description: string;
  readonly creator: string;
  readonly setter: Setter;
}

/** A status that counts. The constructor is private, so check() is the only way to get one. */
export class TrustedStatus {
  readonly #checked = true; // a private field: an object that merely looks the same is not one
  readonly state: StatusState;
  readonly description: string;
  private constructor(status: Status) {
    this.state = status.state;
    this.description = status.description;
  }
  static check(status: Status): TrustedStatus | null {
    return status.setter === "trusted" ? new TrustedStatus(status) : null;
  }
}

/** What is known of one context: a status that counts, or none and whose statuses did not count. */
export type Verdict =
  | { readonly kind: "set"; readonly status: TrustedStatus }
  | { readonly kind: "none"; readonly ignored: readonly string[]; readonly unchecked: readonly string[] };

export type CheckState = "green" | "failing" | "running" | "waiting";
export interface Check { readonly name: string; readonly state: CheckState }
/** No checks at all is a state of its own, so it cannot pass for "nothing is failing". */
export type Checks = { readonly kind: "none" } | { readonly kind: "some"; readonly found: NonEmpty<Check> };

export interface Commit {
  readonly sha: string;
  readonly runs: readonly Run[];
  readonly statuses: readonly Status[]; // newest first
}

/** A draft somebody is still working on is not read any further, so there is nothing to judge it by. */
export type Pull =
  | { readonly draft: "theirs" }
  | {
      readonly draft: "no" | "ours";
      readonly labels: readonly string[];
      readonly parked: string; // why it was parked, or ""
      readonly base: string;
      readonly mergeable: Mergeable;
      readonly asks: number; // how often GitHub was asked again about mergeable
      readonly commit: Commit;
    };

export type Question =
  | { readonly ask: "land"; readonly pull: Pull; readonly onto: string }
  | { readonly ask: "checks"; readonly commit: Commit }
  | { readonly ask: "status"; readonly context: string; readonly commit: Omit<Commit, "runs"> }
  | { readonly ask: "triage"; readonly triage: Triage }
  | { readonly ask: "release"; readonly findings: readonly Finding[]; readonly threshold: number };
