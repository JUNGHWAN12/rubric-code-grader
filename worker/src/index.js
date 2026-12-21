import spec from "./spec.json" with { type: "json" };
import { providerConfig, decisionRequest, decisionScores, levelProbabilities, modelRecord } from "./providers.js";
import { batchManifest, judgeBatch } from "./batch.js";

export { levelProbabilities };

const instruction =
  "제시된 코드가 음수와 0을 포함한 임의의 정수 입력에서 짝수만 합산해 출력하는가?";
const task = "공백으로 구분된 정수 중 짝수만 골라 그 합을 출력하세요.";
const providerSettings = {
  jev: "JEV_API_KEY와 JEV_MODEL",
  openai: "OPENAI_API_KEY",
  "ms-openrouter": "OPENROUTER_API_KEY",
  gemini: "OPENROUTER_API_KEY",
};

const { type, instructions, criteria } = spec.questions.Q2;
export const q2 = { type, instructions, criteria };

export async function judge(request, env, send = fetch) {
  const origin = request.headers.get("Origin");
  const headers = { "Cache-Control": "no-store", Vary: "Origin" };
  const reply = (status, body) => Response.json(body, { status, headers });
  if (origin !== env.PAGES_ORIGIN)
    return reply(403, { error: "허용되지 않은 출처입니다." });
  headers["Access-Control-Allow-Origin"] = origin;
  if (new URL(request.url).pathname !== "/api/judge")
    return reply(404, { error: "경로를 확인하세요." });
  if (request.method === "OPTIONS") {
    return new Response(null, {
      status: 204,
      headers: {
        ...headers,
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
      },
    });
  }
  if (request.method !== "POST")
    return reply(405, { error: "POST 요청이 필요합니다." });
  if (
    !env.TEST_PASSWORD ||
    !env.DEMO_LIMIT ||
    !env.AUTH_LIMIT
  ) {
    return reply(503, {
      error: "Worker의 Secret과 호출 제한 설정을 확인하세요.",
    });
  }
  // 암호를 맞혀 보는 시도도 IP마다 세어 막는다(암호 확인보다 먼저).
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (!(await env.AUTH_LIMIT.limit({ key: `auth:${ip}` })).success) {
    return reply(429, { error: "시도가 많습니다. 1분 뒤 다시 시도하세요." });
  }
  if (request.headers.get("Authorization") !== `Bearer ${env.TEST_PASSWORD}`) {
    return reply(401, { error: "교사용 테스트 암호를 확인하세요." });
  }
  const body = await request.json().catch(() => null);
  const sample = body?.sample;
  if (sample !== "A" && sample !== "B")
    return reply(400, { error: "가상 답안 A 또는 B를 선택하세요." });
  const provider = body.provider === undefined ? "jev" : body.provider;
  if (typeof provider !== "string" || !Object.hasOwn(providerSettings, provider))
    return reply(400, { error: "지원하지 않는 모델 선택입니다." });
  const labelMode = body.labelMode === undefined ? "description" : body.labelMode;
  if (!["numeric", "description"].includes(labelMode) ||
      (provider !== "openai" && body.labelMode !== undefined))
    return reply(400, { error: "GPT 단계 이름 형식을 확인하세요." });
  const scoreLabels = q2.criteria.map((text, i) => labelMode === "description" ? text : String(i));
  const config = providerConfig(provider, env);
  if (!config) return reply(503, { error: `Worker 설정을 확인하세요 (${providerSettings[provider]}).` });
  if (!(await env.DEMO_LIMIT.limit({ key: "jev-demo" })).success) {
    return reply(429, { error: "호출이 많습니다. 1분 뒤 다시 시도하세요." });
  }
  const code = `numbers = list(map(int, input().split()))\nprint(sum(n for n in numbers if n % 2 == ${sample === "A" ? 0 : 1}))`;
  const predicateState = `과제\n${task}\n\n제출 코드\n${code}`;
  // 항목마다 따로 호출한다(개발 계획서의 원칙).
  const ask = (state, questions) =>
    send(config.url, {
      method: "POST",
      redirect: "manual",
      signal: AbortSignal.timeout(15000),
      headers: {
        ...config.headers,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(provider === "openai" ? decisionRequest(state, questions, config.model, scoreLabels) : { model: config.model, state, questions }),
    });
  const start = Date.now();
  try {
    const [resNoul, resScore] = await Promise.all([
      ask(predicateState, { sums_even: { type: "noul", instructions: instruction } }),
      ask(code, { variable_names: q2 }),
    ]);
    for (const res of [resNoul, resScore]) {
      if (!res.ok)
        return reply(502, {
          error: `${config.name} 요청이 실패했습니다 (HTTP ${res.status}).`,
        });
    }
    const [noulData, scoreData] = await Promise.all([resNoul.json(), resScore.json()]);
    const isOpenAI = provider === "openai";
    const predicate = isOpenAI ? noulData.answers?.find(a => a.name === "sums_even") : noulData.answers?.sums_even;
    const score = isOpenAI ? scoreData.answers?.find(a => a.name === "variable_names") : scoreData.answers?.variable_names;
    if (predicate?.type === "refusal" || score?.type === "refusal")
      return reply(422, { error: `${config.name}에서 이 질문의 판정을 거절했습니다.` });
    const pYes = isOpenAI ? (predicate?.type === "predicate" ? predicate.probability : null) : predicate?.noul;
    const probs = levelProbabilities(isOpenAI ? decisionScores(score, scoreLabels) : score, q2.criteria);
    if (
      !Number.isFinite(pYes) ||
      pYes < 0 ||
      pYes > 1 ||
      !probs ||
      typeof noulData.model !== "string" ||
      !noulData.model ||
      typeof scoreData.model !== "string" ||
      !scoreData.model
    ) {
      return reply(502, {
        error: `${config.name} 응답의 확률 또는 모델 정보를 확인할 수 없습니다.`,
      });
    }
    const level = probs.indexOf(Math.max(...probs));
    return reply(200, {
      sample, provider,
      ...modelRecord(config, noulData),
      judgedAt: new Date().toISOString(),
      pYes,
      verdict: pYes === 0.5 ? "보류" : pYes > 0.5 ? "예" : "아니오",
      q2: {
        ...modelRecord(config, scoreData),
        questionSpec: spec.version,
        ...(isOpenAI && { labelMode }),
        level,
        probabilities: probs,
        confidence: probs[level],
      },
      elapsedMs: Date.now() - start,
    });
  } catch {
    return reply(502, {
      error: `${config.name} 응답을 받지 못했습니다. 연결 상태를 확인하세요.`,
    });
  }
}
export default {
  fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path === "/v1/manifest") return batchManifest(request, env);
    return path === "/v1/judge"
      ? judgeBatch(request, env)
      : judge(request, env);
  },
};
