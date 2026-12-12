// Run the real Worker on loopback with disposable credentials and no upstream traffic.
import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import https from "node:https";
import worker from "../../worker/src/index.js";
import spec from "../../worker/src/spec.json" with { type: "json" };

const [dir] = process.argv.slice(2);
const env = {
  BATCH_TOKEN: process.env.GRADER_BATCH_TOKEN, WORKER_VERSION: "e".repeat(40),
  JEV_MODEL: "jev-1.13.0", JEV_API_KEY: randomUUID(),
  OPENAI_API_KEY: randomUUID(), OPENROUTER_API_KEY: randomUUID(),
  BATCH_LIMIT: { limit: async () => ({ success: true }) },
};

globalThis.fetch = async (_url, init) => {
  const body = JSON.parse(init.body);
  const gpt = Array.isArray(body.questions);
  const item = gpt ? body.questions[0].name : Object.keys(body.questions)[0];
  const question = spec.questions[item];
  const ps = item === "Q2" ? [0.2, 0.3, 0.5] : [0.1, 0.2, 0.3, 0.4];
  const answer = question.type === "score" ? {
    type: "score",
    probabilities: gpt ? question.criteria.map((label, i) => ({ label, probability: ps[i] }))
      : Object.fromEntries(ps.entries()),
  } : gpt ? { type: "predicate", probability: 0.15 } : { type: "noul", noul: 0.15 };
  return Response.json({
    model: body.model, answers: gpt ? [{ name: item, ...answer }] : { [item]: answer },
    usage: { total_tokens: 10 },
  });
};

let count = 0;
const server = https.createServer({
  cert: readFileSync(dir + "/cert.pem"), key: readFileSync(dir + "/key.pem"),
}, async (req, res) => {
  let body = "";
  for await (const chunk of req) body += chunk;
  if (++count === 38) {
    // Let the test kill the Python client during a request, before it can store a response.
    writeFileSync(dir + "/inflight", "");
    return;
  }
  const response = await worker.fetch(new Request("https://localhost" + req.url, {
    method: req.method, headers: req.headers, body,
  }), env);
  res.writeHead(response.status, { "Content-Type": "application/json" });
  res.end(await response.text());
});
server.listen(0, "127.0.0.1", () => writeFileSync(dir + "/port", String(server.address().port)));
