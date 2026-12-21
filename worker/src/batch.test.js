import test from "node:test";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import spec from "./spec.json" with { type: "json" };
import worker from "./index.js";
import { judgeBatch } from "./batch.js";

const models = [
  "jev-1.13.0", "microsoft/microsoft-decision-1.1-20261117",
  "google/gemini-decision-1-20261111", "gpt-6-luna",
];
const env = {
  // Generate disposable values for mocked requests. No live credentials are read.
  BATCH_TOKEN: randomUUID(), TEST_PASSWORD: randomUUID(),
  JEV_MODEL: models[0], JEV_API_KEY: randomUUID(),
  OPENROUTER_API_KEY: randomUUID(), OPENAI_API_KEY: randomUUID(),
  WORKER_VERSION: "abcd".repeat(10),
  BATCH_LIMIT: { limit: async () => ({ success: true }) },
};
const headers = { Authorization: "Bearer " + env.BATCH_TOKEN, "Content-Type": "application/json" };
const base = {
  spec_hash: spec.spec_hash, model: models[0], item: "G", task: "T2",
  code: "print('코드만')", explanation: "설명만",
};
function request(changes = {}, auth = headers) {
  return new Request("https://example.test/v1/judge", {
    method: "POST", headers: auth,
    body: typeof changes === "string" ? changes : JSON.stringify({ ...base, ...changes }),
  });
}

test("the batch route requires its own secret and never uses teacher CORS", async () => {
  for (const token of [null, env.TEST_PASSWORD, "wrong"]) {
    const res = await worker.fetch(request({}, token ? { Authorization: "Bearer " + token } : {}), env);
    assert.equal(res.status, 401);
    assert.equal((await res.json()).error, "bad_token");
    assert.equal(res.headers.get("Access-Control-Allow-Origin"), null);
  }
  const get = new Request("https://example.test/v1/judge", { headers });
  assert.equal((await worker.fetch(get, env)).status, 405);
  const demo = new Request("https://example.test/api/judge", { headers });
  assert.equal((await worker.fetch(demo, env)).status, 403);
});

test("invalid requests never reach the upstream service", async () => {
  let calls = 0;
  for (const [req, config, status, error] of [
    [request({}, {}), env, 401, "bad_token"],
    [request(), { ...env, BATCH_TOKEN: undefined }, 401, "bad_token"],
    [request({}, { Authorization: "Bearer wrong" }), env, 401, "bad_token"],
    [request("{"), env, 400, "bad_body"],
    [request("null"), env, 400, "bad_body"],
    [request({ code: [] }), env, 400, "bad_body"],
    [request({ explanation: undefined }), env, 400, "bad_body"],
    [request({ extra: "do not send" }), env, 400, "bad_body"],
    [request({ item: "Q5" }), env, 400, "unknown_item"],
    [request({ item: "__proto__" }), env, 400, "unknown_item"],
    [request({ task: "constructor" }), env, 400, "unknown_task"],
    [request({ model: "jev-latest" }), env, 400, "unknown_model"],
    [request({ model: "toString" }), env, 400, "unknown_model"],
    [request({ spec_hash: "old" }), env, 409, "spec_mismatch"],
    [request({ worker_version: "b".repeat(40) }), env, 409, "worker_mismatch"],
    [request({ code: "가".repeat(5461), explanation: "ab" }), env, 413, "too_large"],
    [request(), { ...env, BATCH_LIMIT: { limit: async () => ({ success: false }) } }, 429, "rate_limited"],
    [request(), { ...env, BATCH_LIMIT: undefined }, 503, "not_configured"],
    [request(), { ...env, JEV_API_KEY: undefined }, 503, "not_configured"],
  ]) {
    const res = await judgeBatch(req, config, async () => { calls++; });
    assert.equal(res.status, status, error);
    assert.deepEqual(await res.json(), { error });
  }
  assert.equal(calls, 0);
});

test("authenticated deployment check exposes only version, spec and configured model IDs", async () => {
  const url = "https://example.test/v1/manifest";
  const post = (auth) => new Request(url, { method: "POST", headers: auth });
  assert.equal((await worker.fetch(post({}), env)).status, 401);
  const res = await worker.fetch(post(headers), { ...env, JEV_MODEL: "unknown" });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), {
    worker_version: env.WORKER_VERSION, spec_hash: spec.spec_hash, models: models.slice(1),
  });
  assert.equal(res.headers.get("Cache-Control"), "no-store");
});

test("the UTF-8 limit is inclusive and the batch rate key is independent", async () => {
  const keys = [];
  const config = { ...env, BATCH_LIMIT: { limit: async ({ key }) => {
    keys.push(key);
    return { success: true };
  } } };
  const res = await judgeBatch(request({ code: "가".repeat(5461), explanation: "a" }), config,
    async () => Response.json({ model: base.model, answers: { G: { type: "noul", noul: 0 } } }));
  assert.equal(res.status, 200);
  assert.equal((await res.json()).confidence, 1);
  assert.deepEqual(keys, ["batch"]);
});

for (const model of models) {
  test(model + " uses only specified inputs and returns reproducible judgments", async () => {
    const gpt = model === "gpt-6-luna";
    const router = model.includes("/");
    const provider = router ? (model.startsWith("google") ? "Google AI Studio" : "Azure") :
      (gpt ? "OpenAI Decisions" : "Jev");
    for (const [item, question] of Object.entries(spec.questions)) {
      const score = question.type === "score";
      const probabilities = score ? (item === "Q2" ? [0.1, 0.3, 0.6] : [0, 0.1, 0.3, 0.6]) : null;
      const answer = score ? {
        type: "score", confidence: 0.5, score: 1.4,
        probabilities: gpt ? question.criteria.map((label, i) => ({ label, probability: probabilities[i] })).reverse()
          : Object.fromEntries(probabilities.entries()),
      } : (gpt ? { type: "predicate", probability: 0.2 } : { type: "noul", noul: 0.2 });
      const raw = {
        model: model + "-returned", ...(router && { provider }),
        answers: gpt ? [{ name: item, ...answer }] : { [item]: answer },
        usage: { total_tokens: 123 },
      };
      const calls = [];
      const res = await judgeBatch(request({ model, item }), env, async (url, init) => {
        calls.push({ url, init });
        return Response.json(raw);
      });
      assert.equal(res.status, 200, item);
      assert.equal(res.headers.get("Cache-Control"), "no-store");
      assert.equal(calls.length, 1);
      const [{ url, init }] = calls;
      assert.equal(new URL(url).hostname, gpt ? "api.openai.com" : router ? "openrouter.ai" : "api.typesafe.ai");
      assert.equal(init.redirect, "manual");
      assert.equal(init.headers.Authorization, "Bearer " + (gpt ? env.OPENAI_API_KEY : router ? env.OPENROUTER_API_KEY : env.JEV_API_KEY));
      const body = JSON.parse(init.body);
      assert.equal(body.model, model);
      const state = gpt ? body.input : body.state;
      if (item === "Q2") assert.equal(state, base.code);
      for (const [key, value] of Object.entries({
        description: spec.tasks.T2.description, steps: spec.tasks.T2.steps.join("\n"),
        code: base.code, explanation: base.explanation,
      })) assert.equal(state.includes(value), question.inputs.includes(key), item + " " + key);
      assert.equal(Object.keys(body.questions).length, 1);
      if (gpt) {
        const [q] = body.questions;
        assert.equal(q.name, item);
        assert.ok(q.instructions.includes(question.instructions));
        if (score) {
          assert.deepEqual(q.levels.map(level => level.label), question.criteria);
        } else {
          assert.equal(q.type, "predicate");
          for (const text of Object.values(question.criteria)) assert.ok(q.instructions.includes(text));
        }
      } else {
        const { inputs, ...wire } = question;
        assert.deepEqual(body.questions, { [item]: wire });
      }
      const data = await res.json();
      assert.ok(Number.isFinite(data.elapsed_ms) && data.elapsed_ms >= 0);
      assert.deepEqual(data, {
        item, type: question.type, model_requested: model, model_returned: raw.model, provider,
        worker_version: env.WORKER_VERSION, spec_hash: spec.spec_hash,
        ...(score ? { probabilities } : { p_yes: 0.2 }),
        confidence: score ? 0.6 : 0.8, model_confidence: score ? 0.5 : null,
        request_body: body, raw_response: raw, usage: raw.usage, elapsed_ms: data.elapsed_ms,
      });
    }
  });
}

test("refusals, bad probabilities, non-JSON and network errors cannot turn into grades", async () => {
  for (const [model, raw, http, expected] of [
    [models[0], { answers: { Q2: { type: "refusal" } } }, 200, 422],
    [models[3], { answers: [{ name: "Q2", type: "refusal" }] }, 200, 422],
    [models[1], { model: "response", answers: { Q2: { type: "score", score: 2 } } }, 200, 502],
    [models[2], { model: "response", answers: { Q2: { type: "score", probabilities: [1, 1, 1] } } }, 200, 502],
    [models[0], { error: "unavailable" }, 503, 502],
    [models[0], "bad gateway", 502, 502],
    [models[0], null, null, 502],
  ]) {
    const res = await judgeBatch(request({ model, item: "Q2" }), env, async () => {
      if (http === null) throw new Error(env.JEV_API_KEY);
      return typeof raw === "string" ? new Response(raw, { status: http }) : Response.json(raw, { status: http });
    });
    const data = await res.json();
    assert.equal(res.status, expected);
    assert.equal(data.error, expected === 422 ? "refusal" : "provider_error");
    assert.deepEqual(data.raw_response, raw);
    assert.equal(data.confidence, undefined);
    assert.equal(data.probabilities, undefined);
  }
});

test("never expose reflected provider credentials in returned records", async () => {
  const res = await judgeBatch(request(), env, async () => Response.json({
    error: "Invalid key " + env.JEV_API_KEY, authorization: "Bearer " + env.JEV_API_KEY,
  }, { status: 401 }));
  assert.equal(res.status, 502);
  assert.ok(!(await res.text()).includes(env.JEV_API_KEY));
});

test("a changed teacher password never changes the recorded question or build", async () => {
  const config = { ...env, TEST_PASSWORD: "abcd" };
  const response = await judgeBatch(request({ item: "Q2", code: "print('abcd')" }), config,
    async () => Response.json({
      model: base.model,
      answers: { Q2: { type: "score", probabilities: [0.33, 0.33, 0.33] } },
    }));
  const data = await response.json();
  assert.equal(data.worker_version, env.WORKER_VERSION);
  assert.equal(data.request_body.state, "print('abcd')");
  assert.ok(Math.abs(data.confidence - 1 / 3) < Number.EPSILON);
  assert.equal(data.confidence, Math.max(...data.probabilities));
  assert.deepEqual(data.raw_response.answers.Q2.probabilities, [0.33, 0.33, 0.33]);
  assert.equal(data.usage, null);
});

test("malformed or mismatched upstream answers cannot be graded", async () => {
  for (const [model, answers] of [
    [models[0], { G: { type: "noul", noul: 1.2 } }],
    [models[2], { Q4: { type: "noul", noul: 0.5 } }],
    [models[3], [{ name: "Q4", type: "predicate", probability: 0.5 }]],
    [models[3], [{ name: "G", type: "predicate", probability: 0.5 }, { type: "refusal" }]],
  ]) {
    const res = await judgeBatch(request({ model }), env, async () => Response.json({ model, answers }));
    assert.equal(res.status, 502);
    assert.equal((await res.json()).error, "provider_error");
  }
});
