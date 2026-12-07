const instruction =
  "제시된 코드가 음수와 0을 포함한 임의의 정수 입력에서 짝수만 합산해 출력하는가?";
const task = "공백으로 구분된 정수 중 짝수만 골라 그 합을 출력하세요.";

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
  if (!env.JEV_API_KEY || !env.TEST_PASSWORD || !env.DEMO_LIMIT) {
    return reply(503, {
      error: "Worker의 Secret과 호출 제한 설정을 확인하세요.",
    });
  }
  if (request.headers.get("Authorization") !== `Bearer ${env.TEST_PASSWORD}`) {
    return reply(401, { error: "교사용 테스트 암호를 확인하세요." });
  }
  const body = await request.json().catch(() => null);
  const sample = body?.sample;
  if (sample !== "A" && sample !== "B")
    return reply(400, { error: "가상 답안 A 또는 B를 선택하세요." });
  if (!(await env.DEMO_LIMIT.limit({ key: "jev-demo" })).success) {
    return reply(429, { error: "호출이 많습니다. 1분 뒤 다시 시도하세요." });
  }
  const code = `numbers = list(map(int, input().split()))\nprint(sum(n for n in numbers if n % 2 == ${sample === "A" ? 0 : 1}))`;
  const start = Date.now();
  try {
    const res = await send("https://api.typesafe.ai/v1/systemone", {
      method: "POST",
      redirect: "manual",
      signal: AbortSignal.timeout(15000),
      headers: {
        Authorization: `Bearer ${env.JEV_API_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        model: env.JEV_MODEL,
        state: `과제\n${task}\n\n제출 코드\n${code}`,
        questions: { sums_even: { type: "noul", instructions: instruction } },
      }),
    });
    if (!res.ok)
      return reply(502, {
        error: `Jev 요청이 실패했습니다 (HTTP ${res.status}).`,
      });
    const data = await res.json();
    const pYes = data.answers?.sums_even?.noul;
    if (
      !Number.isFinite(pYes) ||
      pYes < 0 ||
      pYes > 1 ||
      !data.model ||
      typeof data.model !== "string"
    ) {
      return reply(502, {
        error: "Jev 응답의 확률 또는 모델 정보를 확인할 수 없습니다.",
      });
    }
    return reply(200, {
      sample,
      model: data.model,
      pYes,
      verdict: pYes === 0.5 ? "보류" : pYes > 0.5 ? "예" : "아니오",
      elapsedMs: Date.now() - start,
    });
  } catch {
    return reply(502, {
      error: "Jev 응답을 받지 못했습니다. 잠시 후 다시 시도하세요.",
    });
  }
}
export default { fetch: (request, env) => judge(request, env) };
