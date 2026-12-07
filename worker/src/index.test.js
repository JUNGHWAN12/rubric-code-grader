import test from "node:test";
import assert from "node:assert/strict";
import { judge } from "./index.js";

const origin = "https://junghwan12.github.io";
const env = {
  PAGES_ORIGIN: origin,
  JEV_MODEL: "jev-latest",
  TEST_PASSWORD: "fixture",
  JEV_API_KEY: "mock-key",
  DEMO_LIMIT: { limit: async () => ({ success: true }) },
};
function request(sample, password = "fixture", from = origin) {
  return new Request("https://example.test/api/judge", {
    method: "POST",
    headers: { Origin: from, Authorization: "Bearer " + password },
    body: JSON.stringify({ sample }),
  });
}

for (const [sample, probability, expected] of [
  ["A", 0.95, "예"],
  ["B", 0.03, "아니오"],
  ["A", 0.5, "보류"],
]) {
  test(sample + " returns " + expected, async () => {
    const res = await judge(request(sample), env, async (url, init) => {
      assert.equal(url, "https://api.typesafe.ai/v1/systemone");
      assert.equal(init.redirect, "manual");
      assert.equal(init.headers.Authorization, "Bearer mock-key");
      const body = JSON.parse(init.body);
      assert.ok(body.state.endsWith(sample === "A" ? "== 0))" : "== 1))"));
      assert.equal(body.questions.sums_even.type, "noul");
      return Response.json({
        model: "test-model",
        answers: { sums_even: { type: "noul", noul: probability } },
      });
    });
    assert.equal(res.status, 200);
    const data = await res.json();
    assert.equal(data.verdict, expected);
    assert.equal(data.pYes, probability);
  });
}
test("rejects unauthorized, invalid and limited requests before calling Jev", async () => {
  let called = false;
  for (const [req, bindings, status] of [
    [request("A", "bad"), env, 401],
    [request("A", "fixture", "https://example.org"), env, 403],
    [request("C"), env, 400],
    [request("A"), { ...env, JEV_API_KEY: "" }, 503],
    [
      request("A"),
      { ...env, DEMO_LIMIT: { limit: async () => ({ success: false }) } },
      429,
    ],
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
test("Pages preflight succeeds and invalid upstream data fails", async () => {
  const preflight = new Request("https://example.test/api/judge", {
    method: "OPTIONS",
    headers: { Origin: origin },
  });
  assert.equal(
    (await judge(preflight, env)).headers.get("Access-Control-Allow-Origin"),
    origin,
  );
  assert.equal(
    (await judge(request("A"), env, async () => Response.json({}))).status,
    502,
  );
});
