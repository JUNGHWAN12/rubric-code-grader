export const models = Object.freeze({
  jev: "jev-1.13.0",
  "ms-openrouter": "microsoft/microsoft-decision-1.1-20261117",
  gemini: "google/gemini-decision-1-20261111",
  openai: "gpt-6-luna",
});

// Endpoints and credentials are selected only from Worker bindings.
export function providerConfig(id, env) {
  if ((id === "ms-openrouter" || id === "gemini") && env.OPENROUTER_API_KEY) {
    return {
      name: "OpenRouter",
      url: "https://openrouter.ai/api/alpha/decisions",
      model: models[id],
      headers: { Authorization: `Bearer ${env.OPENROUTER_API_KEY}` },
    };
  }
  if (id === "jev" && env.JEV_API_KEY && env.JEV_MODEL) {
    return {
      name: "Jev",
      url: "https://api.typesafe.ai/v1/systemone",
      model: env.JEV_MODEL,
      headers: { Authorization: `Bearer ${env.JEV_API_KEY}` },
    };
  }
  if (id === "openai" && env.OPENAI_API_KEY) {
    return {
      name: "OpenAI Decisions",
      url: "https://api.openai.com/v1/decisions",
      model: models[id],
      headers: { Authorization: `Bearer ${env.OPENAI_API_KEY}` },
    };
  }
  return null;
}

// Use the level labels to restore rubric order even if OpenAI sorts by probability.
export function decisionScores(answer, labels) {
  if (answer?.type !== "score" || !Array.isArray(answer.probabilities) ||
      answer.probabilities.length !== labels.length) return null;
  const scores = Array(labels.length).fill(null);
  for (const entry of answer.probabilities) {
    const i = labels.indexOf(entry?.label);
    if (
      i < 0 ||
      scores[i] !== null ||
      !Number.isFinite(entry.probability)
    )
      return null;
    scores[i] = entry.probability;
  }
  return { probabilities: scores };
}

export function decisionRequest(state, questions, model, scoreLabels) {
  const [[name, question]] = Object.entries(questions);
  // OpenAI predicates have no separate criteria field.
  const instructions = question.type === "noul" && question.criteria
    ? [question.instructions, "예 — " + question.criteria.true, "아니오 — " + question.criteria.false].join("\n")
    : question.instructions;
  const common = { name, instructions };
  const wireQuestion =
    question.type === "noul"
      ? { ...common, type: "predicate" }
      : {
          ...common,
          type: "score",
          levels: question.criteria.map((description, i) => ({
            label: scoreLabels[i],
            description,
          })),
        };
  return { model, input: state, questions: [wireQuestion] };
}

// System One의 단계별 확률(단계 이름 키, 숫자 키, 목록)을 단계 순서의 배열로 바꾼다. 형식이 맞지 않으면 null.
export function levelProbabilities(answer, labels) {
  const raw = answer?.probabilities;
  const out = labels.map(() => NaN);
  if (!raw || typeof raw !== "object" || Object.keys(raw).length !== labels.length) return null;
  if (Array.isArray(raw)) {
    raw.forEach((v, i) => {
      if (i < labels.length) out[i] = typeof v === "object" && v ? v.probability : v;
    });
  } else if (raw && typeof raw === "object") {
    const legend = answer?.legend && typeof answer.legend === "object" ? answer.legend : {};
    for (const [key, value] of Object.entries(raw)) {
      let i = labels.indexOf(key);
      if (i < 0) {
        const hit = Object.entries(legend).find(([, label]) => label === key);
        if (hit) i = Number(hit[0]);
      }
      if (i < 0 && /^\d+$/.test(key)) i = Number(key);
      if (Number.isInteger(i) && i >= 0 && i < labels.length) out[i] = value;
    }
  } else return null;
  if (out.some((p) => !Number.isFinite(p) || p < 0 || p > 1)) return null;
  const total = out.reduce((a, b) => a + b, 0);
  return Math.abs(total - 1) <= 0.02 ? out : null;
}

// Each question is a separate upstream call and may be routed differently.
export function modelRecord(config, response) {
  const actualProvider = typeof response.provider === "string" && response.provider.trim()
    ? response.provider.trim()
    : null;
  return {
    modelRequested: config.model,
    model: response.model,
    upstreamProvider: actualProvider ?? (config.name === "OpenRouter" ? null : config.name),
  };
}
