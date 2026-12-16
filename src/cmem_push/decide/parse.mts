/** The boundary: unknown JSON in, typed facts out. A wrong shape is an error, never a default. */
import { CONCLUSIONS, MERGEABLE, SETTERS, STATUS_STATES } from "./facts.mts";
import type { Commit, Known, Pull, Question, Run, Status } from "./facts.mts";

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
  const get = fields(value, at), [said, where] = get("setter");
  return { context: text(...get("context")), state: word(...get("state"), STATUS_STATES),
    description: text(...get("description")), creator: text(...get("creator")),
    setter: SETTERS.find((one) => one === said) ?? wrong(where, `one of ${SETTERS.join(", ")}`) };
}

const part = (value: unknown, at: string): Omit<Commit, "runs"> => {
  const get = fields(value, at);
  return { sha: text(...get("sha")) || wrong(`${at}.sha`, "a named commit"), statuses: list(...get("statuses"), status) };
};
const commit = (value: unknown, at: string): Commit =>
  ({ ...part(value, at), runs: list(...fields(value, at)("runs"), run) });

function pull(value: unknown, at: string): Pull {
  const get = fields(value, at), [draft, where] = get("draft"), [asks, when] = get("asks");
  if (draft === "theirs") return { draft };
  return { draft: draft === "no" || draft === "ours" ? draft : wrong(where, "no, ours or theirs"),
    labels: list(...get("labels"), text), parked: text(...get("parked")), base: text(...get("base")),
    mergeable: word(...get("mergeable"), MERGEABLE), asks: typeof asks === "number" ? asks : wrong(when, "a number"),
    commit: commit(...get("commit")) };
}

function question(value: unknown, at: string): Question {
  const get = fields(value, at), [ask, where] = get("ask");
  switch (ask) {
    case "land": return { ask, pull: pull(...get("pull")), onto: text(...get("onto")) };
    case "checks": return { ask, commit: commit(...get("commit")) };
    case "status": return { ask, context: text(...get("context")), commit: part(...get("commit")) };
    default: return wrong(where, "land, checks or status");
  }
}

export const questions = (json: string): Question[] => {
  const asked: unknown = JSON.parse(json);
  return list(...fields(asked, "request")("questions"), question);
};
