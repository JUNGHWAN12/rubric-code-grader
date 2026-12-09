// Endpoints and credentials are selected only from Worker bindings.
export function providerConfig(id, env) {
  if ((id === "ms-openrouter" || id === "gemini") && env.OPENROUTER_API_KEY) {
    return {
      name: "OpenRouter",
      url: "https://openrouter.ai/api/alpha/decisions",
      model: id === "gemini" ? "google/gemini-decision-1" : "microsoft/microsoft-decision-1.1",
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
      model: "gpt-6-luna",
      headers: { Authorization: `Bearer ${env.OPENAI_API_KEY}` },
    };
  }
  if (
    id === "microsoft" &&
    env.MS_API_KEY &&
    env.MS_DEPLOYMENT &&
    env.MS_SYSTEMONE_URL
  ) {
    let url;
    try {
      url = new URL(env.MS_SYSTEMONE_URL);
    } catch {
      return null;
    }
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      url.port ||
      !url.hostname.endsWith(".services.ai.azure.com") ||
      !url.pathname.endsWith("/v1/systemone")
    )
      return null;
    return {
      name: "Microsoft Foundry",
      url: url.href,
      model: env.MS_DEPLOYMENT,
      headers: { "api-key": env.MS_API_KEY },
    };
  }
  return null;
}

// Use the level labels to restore rubric order even if OpenAI sorts by probability.
export function decisionScores(answer, count) {
  if (
    answer?.type !== "score" ||
    !Array.isArray(answer.probabilities) ||
    answer.probabilities.length !== count
  )
    return null;
  const scores = Array(count).fill(null);
  for (const entry of answer.probabilities) {
    const i = Number(entry?.label);
    if (
      !Number.isInteger(i) ||
      i < 0 ||
      i >= count ||
      entry.label !== String(i) ||
      scores[i] !== null ||
      !Number.isFinite(entry.probability)
    )
      return null;
    scores[i] = entry.probability;
  }
  return { probabilities: scores };
}

export function decisionRequest(state, questions, model) {
  const [[name, question]] = Object.entries(questions);
  const common = { name, instructions: question.instructions };
  const wireQuestion =
    question.type === "noul"
      ? { ...common, type: "predicate" }
      : {
          ...common,
          type: "score",
          levels: question.criteria.map((description, i) => ({
            label: String(i),
            description,
          })),
        };
  return { model, input: state, questions: [wireQuestion] };
}
