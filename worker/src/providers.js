// Endpoints and credentials are selected only from Worker bindings.
export function providerConfig(id, env) {
  if ((id === "ms-openrouter" || id === "gemini") && env.OPENROUTER_API_KEY) {
    return {
      name: "OpenRouter",
      url: "https://openrouter.ai/api/alpha/decisions",
      model: id === "gemini" ? "google/gemini-decision-1-20261111" : "microsoft/microsoft-decision-1.1-20261117",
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
  const common = { name, instructions: question.instructions };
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
