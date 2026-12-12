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
const expectedQ2 = {
  type: "score",
  instructions: "학생 코드에서 반복 변수를 뺀 변수 이름 가운데 역할을 알 수 없는 이름이 얼마나 되는가? 들여쓰기, 줄 바꿈, 코드 길이는 판단하지 않는다.",
  criteria: [
    "역할을 알 수 없는 이름이 절반 이상이다.",
    "역할을 알 수 없는 이름이 있지만 절반에는 못 미친다.",
    "모든 이름이 역할을 드러낸다.",
  ],
};

function checkInput(input, sample, isScore) {
  const code = `numbers = list(map(int, input().split()))\nprint(sum(n for n in numbers if n % 2 == ${sample === "A" ? 0 : 1}))`;
  const task = "공백으로 구분된 정수 중 짝수만 골라 그 합을 출력하세요.";
  assert.equal(input, isScore ? code : `과제\n${task}\n\n제출 코드\n${code}`);
}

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
      checkInput(body.state, sample, body.questions.variable_names);
      assert.equal(Object.keys(body.questions).length, 1);
    }
    const score = calls.find((c) => c.body.questions.variable_names).body.questions.variable_names;
    assert.deepEqual(score, expectedQ2);
    assert.deepEqual(data.q2, { questionSpec: "0.1", model: "jev-1.13.0", modelRequested: env.JEV_MODEL, upstreamProvider: "Jev", level: 2, probabilities: [0.02, 0.08, 0.9], confidence: 0.9 });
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

function providerRequest(provider, options = {}) {
  return new Request("https://example.test/api/judge", {
    method: "POST", headers: request("A").headers, body: JSON.stringify({provider, sample:"B", ...options})
  });
}

test("OpenAI decision questions and shuffled score labels match rubric order", async () => {
  const config={...env,JEV_API_KEY:undefined,OPENAI_API_KEY:"gpt-test"};
  const calls=[];
  const res=await judge(providerRequest("openai", { labelMode: "numeric" }),config,async(url, init)=>{
    const {input,model,questions}=JSON.parse(init.body);
    assert.equal(model,"gpt-6-luna");
    checkInput(input, "B", questions[0].type === "score");
    assert.equal(questions.length,1);
    const [q]=questions;
    calls.push(q.type);
    assert.equal(url,"https://api.openai.com/v1/decisions");
    assert.equal(init.headers.Authorization,"Bearer gpt-test");
    if (q.type === "score") {
      assert.equal(q.instructions, expectedQ2.instructions);
      assert.deepEqual(q.levels.map(x => x.label), ["0", "1", "2"]);
      assert.deepEqual(q.levels.map(x => x.description), expectedQ2.criteria);
    }
    const answer=q.type==="predicate"?{probability:0.03}:
      {probabilities:[{label:"2",value:2,probability:0.8},{label:"0",value:0,probability:0.1},{label:"1",value:1,probability:0.1}]};
    return Response.json({model:"gpt-response",answers:[{name:q.name,type:q.type,...answer}]});
  });
  assert.equal(res.status,200);
  assert.deepEqual(calls,["predicate","score"]);
  const result=await res.json();
  assert.equal(result.q2.questionSpec, "0.1");
  assert.equal(result.q2.labelMode, "numeric");
  assert.equal(result.q2.model,"gpt-response");
  assert.equal(result.provider,"openai");
  assert.deepEqual(result.q2.probabilities,[0.1,0.1,0.8]);
});

test("GPT defaults to rubric descriptions and restores rubric order", async () => {
  const config = { ...env, OPENAI_API_KEY: "fixture" };
  const send = async (_, init) => {
    const { model, questions: [question] } = JSON.parse(init.body);
    const answer = { name: question.name, type: question.type };
    if (question.type === "score") {
      assert.deepEqual(question.levels.map(level => level.label), expectedQ2.criteria);
      answer.probabilities = question.levels.map(({ label }, i) => ({ label, probability: [0.02, 0.07, 0.91][i] })).reverse();
    } else {
      answer.probability = 0.1;
    }
    return Response.json({ model, answers: [answer] });
  };
  for (const options of [{}, { labelMode: "description" }]) {
    const res = await judge(providerRequest("openai", options), config, send);
    assert.equal(res.status, 200);
    const { q2: score } = await res.json();
    assert.equal(score.labelMode, "description");
    assert.deepEqual(score.probabilities, [0.02, 0.07, 0.91]);
  }
  for (const [provider, labelMode] of [["openai", "custom"], ["gemini", "description"]]) {
    const bad = await judge(providerRequest(provider, { labelMode }), config, () => assert.fail());
    assert.equal(bad.status, 400);
  }
});

for (const [provider, model] of [
  ["ms-openrouter", "microsoft/microsoft-decision-1.1-20261117"],
  ["gemini", "google/gemini-decision-1-20261111"],
]) {
  test(`${model} uses OpenRouter Decisions for both rubric items`, async () => {
    const config = { ...env, OPENROUTER_API_KEY: "router-fixture" };
    const calls = [];
    const send = async (url, init) => {
      assert.equal(url, "https://openrouter.ai/api/alpha/decisions");
      assert.equal(init.headers.Authorization, "Bearer router-fixture");
      assert.equal(init.redirect, "manual");
      const body = JSON.parse(init.body);
      assert.equal(body.model, model);
      checkInput(body.state, "B", body.questions.variable_names);
      calls.push(Object.keys(body.questions));
      if (body.questions.sums_even) {
        assert.equal(body.questions.sums_even.type, "noul");
        return Response.json({ model, provider: "gate-host", answers: { sums_even: { type: "noul", noul: 0.04 } } });
      }
      assert.deepEqual(body.questions.variable_names, expectedQ2);
      return Response.json({ model: "returned-score-version", answers: {
        variable_names: { type: "score", score: 1.8, probabilities: { 0: 0.05, 1: 0.1, 2: 0.85 } },
      } });
    };
    const result = await judge(providerRequest(provider), config, send);
    assert.equal(result.status, 200);
    assert.deepEqual(calls, [["sums_even"], ["variable_names"]]);
    const data = await result.json();
    assert.equal(data.provider, provider);
    assert.equal(data.model, model);
    assert.equal(data.modelRequested, model);
    assert.equal(data.upstreamProvider, "gate-host");
    assert.ok(Number.isFinite(Date.parse(data.judgedAt)));
    assert.equal(data.pYes, 0.04);
    assert.deepEqual(data.q2, { questionSpec: "0.1", model: "returned-score-version", modelRequested: model, upstreamProvider: null, level: 2, probabilities: [0.05, 0.1, 0.85], confidence: 0.85 });

    const missing = await judge(providerRequest(provider), env, () => assert.fail("unexpected fetch"));
    assert.equal(missing.status, 503);
    assert.match((await missing.json()).error, /OPENROUTER_API_KEY/);
  });
}

test("OpenRouter refusals and unavailable probabilities yield no grade", async () => {
  const config = { ...env, OPENROUTER_API_KEY: "router-fixture" };
  for (const [score, status] of [[{ type: "refusal" }, 422], [{ type: "score", score: 2 }, 502]]) {
    const result = await judge(providerRequest("gemini"), config, async (_, init) => {
      const { model, questions } = JSON.parse(init.body);
      const answers = questions.sums_even ? { sums_even: { type: "noul", noul: 1 } } : { variable_names: score };
      return Response.json({ model, answers });
    });
    assert.equal(result.status, status);
  }
});

test("refusal, provider errors and missing settings are explicit",async()=>{
  const config={...env,OPENAI_API_KEY:"test"};
  const refused=await judge(providerRequest("openai"),config,async(_,init)=>{
    const [q]=JSON.parse(init.body).questions;
    return Response.json({answers:[{name:q.name,type:"refusal"}],model:"gpt"});
  });
  assert.equal(refused.status,422);
  assert.equal((await judge(providerRequest("openai"),config,async()=>new Response("",{status:401}))).status,502);
  for(const [id,status] of [["openai",503],["microsoft",400],["fake",400]]){
    assert.equal((await judge(providerRequest(id),env,()=>assert.fail())).status,status);
  }
  assert.equal(levelProbabilities({probabilities:[0.1,0.2,0.7,0.2]},q2.criteria),null);
});
