/** decision.py runs this file with Node, which drops the types itself: there is no build step.
 *      node main.mts     {"questions": [...]} on stdin, {"answers": [...]} on stdout, in the same order
 *  One line each. It answers a line as soon as it is there, so it can be asked again while it runs, and ends with
 *  its input. Exit 0 with every answer, or 3 at the first line it cannot answer, with {"error": "..."} for it. */
import { answer } from "./decide.mts";
import { questions } from "./parse.mts";

// The part of Node this file uses, so that type-checking needs no package but typescript.
declare const process: {
  readonly stdin: AsyncIterable<string> & { setEncoding(name: "utf8"): void };
  readonly stdout: { write(text: string): void };
  exitCode: number;
};

const reply = (line: string) =>
  process.stdout.write(JSON.stringify({ answers: questions(line).map(answer) }) + "\n");

try {
  let asked = "";
  process.stdin.setEncoding("utf8");
  for await (const chunk of process.stdin) {
    const lines = (asked + chunk).split("\n");
    asked = lines.pop() ?? "";
    lines.forEach(reply);
  }
  if (asked) reply(asked);
} catch (failed) {
  process.stdout.write(JSON.stringify({ error: failed instanceof Error ? failed.message : "unknown failure" }) + "\n");
  process.exitCode = 3;
}
