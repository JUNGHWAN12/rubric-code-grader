import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";

const commit = process.env.WORKERS_CI_COMMIT_SHA ||
  execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
if (!/^[a-f0-9]{40}$/i.test(commit)) throw new Error("Worker build requires a Git commit SHA");
const dir = new URL("./.wrangler/", import.meta.url);
mkdirSync(dir, { recursive: true });
writeFileSync(new URL("commit.js", dir), 'export default "' + commit + '";\n');
