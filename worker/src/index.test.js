import test from "node:test";
import assert from "node:assert/strict";
import { judge, levelProbabilities, q2 } from "./index.js";

const origin = "https://junghwan12.github.io";
const allow = { limit: async () => ({ success: true }) };
const env = {
  PAGES_ORIGIN: origin,
  JEV_MODEL: "jev-1.13.0",
  TEST_PASSWORD: "fixture",
  JEV_API_KEY: "mock-key",
  DEMO_LIMIT: allow,
  AUTH_LIMIT: allow,
};
function request(sample, password = "fixture", from = origin, ip = "203.0.113.7") {
  return new Request("https://example.test/api/judge", {
    method: "POST",
    headers: {
      Origin: from,
      Authorization: "Bearer " + password,
      "CF-Connecting-IP": ip,
    },
    body: JSON.stringify({ sample }),
  });
}
// 질문 종류에 따라 예/아니오 또는 점수형 응답을 돌려주는 모의 Jev
function upstream(probability, levels = { [q2.criteria[0]]: 0.02, [q2.criteria[1]]: 0.08, [q2.criteria[2]]: 0.9 }) {
  const calls = [];
  const send = async (url, init) => {
    const body = JSON.parse(init.body);
    calls.push({ url, init, body });
    if (body.questions.sums_even)
      return Response.json({ model: "jev-1.13.0", answers: { sums_even: { type: "noul", noul: probability } } });
    return Response.json({
      model: "jev-1.13.0",
      answers: { variable_names: { type: "score", score: 1.88, legend: { 0: q2.criteria[0], 1: q2.criteria[1], 2: q2.criteria[2] }, probabilities: levels, confidence: 0.9 } },
    });
  };
  return { send, calls };
}

for (const [sample, probability, expected] of [
  ["A", 0.95, "예"],
  ["B", 0.03, "아니오"],
  ["A", 0.5, "보류"],
]) {
  test(sample + " returns " + expected, async () => {
    const { send, calls } = upstream(probability);
    const res = await judge(request(sample), env, send);
    assert.equal(res.status, 200);
    const data = await res.json();
    assert.equal(data.verdict, expected);
    assert.equal(data.pYes, probability);
    assert.equal(calls.length, 2); // 항목마다 따로 호출
    for (const { url, init, body } of calls) {
      assert.equal(url, "https://api.typesafe.ai/v1/systemone");
      assert.equal(init.redirect, "manual");
      assert.equal(init.headers.Authorization, "Bearer mock-key");
      assert.equal(body.model, "jev-1.13.0");
      assert.ok(body.state.endsWith(sample === "A" ? "== 0))" : "== 1))"));
      assert.equal(Object.keys(body.questions).length, 1);
    }
    const score = calls.find((c) => c.body.questions.variable_names).body.questions.variable_names;
    assert.equal(score.type, "score");
    assert.deepEqual(score.criteria, q2.criteria);
    assert.deepEqual(data.q2, { model: "jev-1.13.0", level: 2, probabilities: [0.02, 0.08, 0.9], confidence: 0.9 });
  });
}

test("rejects unauthorized, invalid and limited requests before calling Jev", async () => {
  let called = false;
  for (const [req, bindings, status] of [
    [request("A", "bad"), env, 401],
    [request("A", "fixture", "https://example.org"), env, 403],
    [request("C"), env, 400],
    [request("A"), { ...env, JEV_API_KEY: "" }, 503],
    [request("A"), { ...env, AUTH_LIMIT: undefined }, 503],
    [request("A"), { ...env, DEMO_LIMIT: { limit: async () => ({ success: false }) } }, 429],
    [request("A"), { ...env, AUTH_LIMIT: { limit: async () => ({ success: false }) } }, 429],
  ]) {
    assert.equal(
      (
        await judge(req, bindings, () => {
          called = true;
        })
      ).status,
      status,
    );
  }
  assert.equal(called, false);
});

test("password guesses are counted per IP before the password check", async () => {
  const seen = new Map();
  const authLimit = {
    limit: async ({ key }) => {
      seen.set(key, (seen.get(key) ?? 0) + 1);
      return { success: seen.get(key) <= 10 };
    },
  };
  const codes = [];
  for (let i = 0; i < 12; i++) codes.push((await judge(request("A", "guess" + i), { ...env, AUTH_LIMIT: authLimit }, () => {})).status);
  assert.deepEqual(codes, [...Array(10).fill(401), 429, 429]);
  // 다른 IP는 따로 센다
  assert.equal((await judge(request("A", "guess", origin, "198.51.100.9"), { ...env, AUTH_LIMIT: authLimit }, () => {})).status, 401);
  assert.deepEqual([...seen.keys()], ["auth:203.0.113.7", "auth:198.51.100.9"]);
});

test("Pages preflight succeeds and invalid upstream data fails", async () => {
  const preflight = new Request("https://example.test/api/judge", {
    method: "OPTIONS",
    headers: { Origin: origin },
  });
  assert.equal(
    (await judge(preflight, env)).headers.get("Access-Control-Allow-Origin"),
    origin,
  );
  assert.equal((await judge(request("A"), env, async () => Response.json({}))).status, 502);
  // 점수형 확률의 합이 1이 아니면 실패로 본다
  const bad = upstream(0.9, { [q2.criteria[0]]: 0.5, [q2.criteria[1]]: 0.5, [q2.criteria[2]]: 0.5 });
  assert.equal((await judge(request("A"), env, bad.send)).status, 502);
  // 한쪽 호출이 HTTP 오류면 502
  const half = async (url, init) =>
    JSON.parse(init.body).questions.sums_even ? Response.json({}, { status: 500 }) : upstream(0.9).send(url, init);
  assert.equal((await judge(request("A"), env, half)).status, 502);
});

test("levelProbabilities reads label keys, legend labels, index keys and lists", () => {
  const labels = ["a", "b", "c"];
  assert.deepEqual(levelProbabilities({ probabilities: { a: 0.1, b: 0.2, c: 0.7 } }, labels), [0.1, 0.2, 0.7]);
  assert.deepEqual(levelProbabilities({ probabilities: { x: 0.6, y: 0.3, z: 0.1 }, legend: { 0: "x", 1: "y", 2: "z" } }, labels), [0.6, 0.3, 0.1]);
  assert.deepEqual(levelProbabilities({ probabilities: { 0: 0.2, 1: 0.3, 2: 0.5 } }, labels), [0.2, 0.3, 0.5]);
  assert.deepEqual(levelProbabilities({ probabilities: [{ probability: 0.3 }, 0.3, 0.4] }, labels), [0.3, 0.3, 0.4]);
  assert.equal(levelProbabilities({ probabilities: { a: 0.5, b: 0.5 } }, labels), null); // 단계 하나가 빠짐
  assert.equal(levelProbabilities({}, labels), null);
});
