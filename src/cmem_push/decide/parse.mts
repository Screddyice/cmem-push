/** The boundary: unknown JSON in, typed facts out. A wrong shape is an error, never a default. */
import { CONCLUSIONS, MERGEABLE, SETTERS, STATUS_STATES } from "./facts.mts";
import type { Commit, Known, Pull, Question, Run, Status } from "./facts.mts";
import { Issue, STATES } from "./release.mts";
import type { Finding } from "./release.mts";
import { hear, LABELS, Listed, NEXT, REVIEWERS } from "./triage.mts";
import type { Answer, Entry, Opinion, Triage } from "./triage.mts";

const wrong = (at: string, want: string): never => {
  throw new Error(`${at} is not ${want}`);
};

const text = (value: unknown, at: string): string => (typeof value === "string" ? value : wrong(at, "text"));

const list = <T,>(value: unknown, at: string, each: (item: unknown, at: string) => T): T[] =>
  Array.isArray(value) ? value.map((item: unknown, n) => each(item, `${at}[${n}]`)) : wrong(at, "a list");

/** One of GitHub's words, or "unrecognised" for a word that is not in the list. */
const word = <const T extends readonly string[]>(value: unknown, at: string, known: T): Known<T> => {
  const said = text(value, at);
  return known.find((one): one is T[number] => one === said) ?? "unrecognised";
};

/** One of this tool's own words: any other is an error. */
const one = <const T extends readonly string[]>(value: unknown, at: string, known: T): T[number] =>
  known.find((each): each is T[number] => each === value) ?? wrong(at, `one of ${known.join(", ")}`);

const number = (value: unknown, at: string): number => (typeof value === "number" ? value : wrong(at, "a number"));

/** The fields of an object. One that is not there is undefined, which no reader below accepts. */
function fields(value: unknown, at: string): (key: string) => [unknown, string] {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return wrong(at, "an object");
  const found = new Map<string, unknown>(Object.entries(value));
  return (key) => [found.get(key), `${at}.${key}`];
}

function run(value: unknown, at: string): Run {
  const get = fields(value, at), name = text(...get("name")), status = text(...get("status"));
  const [said, where] = get("conclusion");
  const conclusion = said === null ? "unrecognised" : word(said, where, CONCLUSIONS);
  if (status === "waiting" || conclusion === "action_required") return { name, at: "waiting" };
  return status === "completed" ? { name, at: "completed", conclusion } : { name, at: "running" };
}

function status(value: unknown, at: string): Status {
  const get = fields(value, at);
  return { context: text(...get("context")), state: word(...get("state"), STATUS_STATES),
    description: text(...get("description")), creator: text(...get("creator")),
    setter: one(...get("setter"), SETTERS) };
}

const part = (value: unknown, at: string): Omit<Commit, "runs"> => {
  const get = fields(value, at);
  return { sha: text(...get("sha")) || wrong(`${at}.sha`, "a named commit"), statuses: list(...get("statuses"), status) };
};
const commit = (value: unknown, at: string): Commit =>
  ({ ...part(value, at), runs: list(...fields(value, at)("runs"), run) });

function pull(value: unknown, at: string): Pull {
  const get = fields(value, at), [draft, where] = get("draft");
  if (draft === "theirs") return { draft };
  return { draft: draft === "no" || draft === "ours" ? draft : wrong(where, "no, ours or theirs"),
    labels: list(...get("labels"), text), parked: text(...get("parked")), base: text(...get("base")),
    mergeable: word(...get("mergeable"), MERGEABLE), asks: number(...get("asks")),
    commit: commit(...get("commit")) };
}

/** JEV is a model service: a part of its answer that is missing or odd makes it unsure, and stops nothing. */
function answer(value: unknown, at: string): Answer {
  const get = fields(value, at), [choice] = get("choice"), [confidence] = get("confidence"), [odds] = get("probabilities");
  const found = new Map<string, number>(), given = typeof odds === "object" && odds !== null ? Object.entries(odds) : [];
  for (const [label, odd] of given) if (typeof odd === "number") found.set(label, odd);
  return { choice: typeof choice === "string" ? choice : null, confidence: typeof confidence === "number" ? confidence : null,
    odds: found.size === given.length ? found : null };
}

function triage(value: unknown, at: string): Triage {
  const get = fields(value, at), threshold = number(...get("threshold"));
  const verdicts = list(...get("verdicts"), (item, where): Entry => {
    const entry = fields(item, where);
    return { name: text(...entry("name")), next: one(...entry("next"), NEXT) };
  });
  const opinions = list(...get("opinions"), (item, where): Opinion => {
    const said = fields(item, where), [name, named] = said("verdict");
    return { reviewer: text(...said("reviewer")), reason: text(...said("reason")),
      says: Listed.find(verdicts, text(name, named)) ?? wrong(named, "a verdict of this repo"),
      findings: list(...said("findings"), (finding, place) => {
        const part = fields(finding, place);
        return { label: one(...part("label"), LABELS), text: text(...part("text")) };
      }),
      jev: hear(answer(...said("answer")), verdicts, threshold) };
  });
  return { opinions, rounds: number(...get("rounds")), reviewers: one(...get("reviewers"), REVIEWERS) };
}

function finding(value: unknown, at: string): Finding {
  const get = fields(value, at), state = one(...get("state"), STATES), said = text(...get("text"));
  if (state !== "confirmed") return { state, text: said };
  const [about, where] = get("answer"), [number, place] = get("issue");
  return { state, text: said, answer: typeof about === "string" ? { unasked: about } : answer(about, where),
    issue: number === null ? null : Issue.at(number) ?? wrong(place, "an issue number") };
}

function question(value: unknown, at: string): Question {
  const get = fields(value, at), [ask, where] = get("ask");
  switch (ask) {
    case "land": return { ask, pull: pull(...get("pull")), onto: text(...get("onto")) };
    case "checks": return { ask, commit: commit(...get("commit")) };
    case "status": return { ask, context: text(...get("context")), commit: part(...get("commit")) };
    case "triage": return { ask, triage: triage(value, at) };
    case "release": return { ask, findings: list(...get("findings"), finding), threshold: number(...get("threshold")) };
    default: return wrong(where, "land, checks, status, triage or release");
  }
}

export const questions = (json: string): Question[] => {
  const asked: unknown = JSON.parse(json);
  return list(...fields(asked, "request")("questions"), question);
};
