/** decision.py runs this file with Node, which drops the types itself: there is no build step.
 *      node main.mts     {"questions": [...]} on stdin, {"answers": [...]} on stdout, in the same order
 *  Exit 0 with every answer, or 3 with {"error": "..."} and no answer at all. */
import { answer } from "./decide.mts";
import { questions } from "./parse.mts";

// The part of Node this file uses, so that type-checking needs no package but typescript.
declare const process: {
  readonly stdin: AsyncIterable<string> & { setEncoding(name: "utf8"): void };
  readonly stdout: { write(text: string): void };
  exitCode: number;
};

try {
  let asked = "";
  process.stdin.setEncoding("utf8");
  for await (const chunk of process.stdin) asked += chunk;
  process.stdout.write(JSON.stringify({ answers: questions(asked).map(answer) }) + "\n");
} catch (failed) {
  process.stdout.write(JSON.stringify({ error: failed instanceof Error ? failed.message : "unknown failure" }) + "\n");
  process.exitCode = 3;
}
