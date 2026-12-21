import spec from "./spec.json" with { type: "json" };
import {
  decisionRequest, decisionScores, levelProbabilities, modelRecord, models, providerConfig,
} from "./providers.js";

const routes = new Map(Object.entries(models).map(([id, model]) => [model, id]));
const fields = ["item", "model", "task", "spec_hash", "code", "explanation"];
const encoder = new TextEncoder();
const headers = { "Cache-Control": "no-store", "Content-Type": "application/json" };

function authorized(request, token) {
  if (typeof token !== "string" || !token.trim()) return false;
  const actual = request.headers.get("Authorization");
  const expected = "Bearer " + token;
  if (actual?.length !== expected.length) return false;
  let difference = 0;
  for (let i = 0; i < expected.length; i++) {
    difference |= expected.charCodeAt(i) ^ actual.charCodeAt(i);
  }
  return difference === 0;
}

function reject(status, error) {
  return Response.json({ error }, { status, headers });
}

export function batchManifest(request, env) {
  if (request.method !== "POST") return reject(405, "method_not_allowed");
  if (!authorized(request, env.BATCH_TOKEN)) return reject(401, "bad_token");
  if (!env.WORKER_VERSION || !env.BATCH_LIMIT) return reject(503, "not_configured");
  const available = [...routes.keys()].filter(model =>
    providerConfig(routes.get(model), env)?.model === model);
  return Response.json({
    worker_version: env.WORKER_VERSION, spec_hash: spec.spec_hash, models: available,
  }, { headers });
}

function validate(body, version) {
  const pinned = body && Object.hasOwn(body, "worker_version");
  if (!body || typeof body !== "object" || Array.isArray(body) ||
      Object.keys(body).length !== fields.length + Number(pinned) || fields.some(k => typeof body[k] !== "string"))
    return reject(400, "bad_body");
  if (pinned && body.worker_version !== version) return reject(409, "worker_mismatch");
  if (!Object.hasOwn(spec.questions, body.item)) return reject(400, "unknown_item");
  if (!routes.has(body.model)) return reject(400, "unknown_model");
  if (!Object.hasOwn(spec.tasks, body.task)) return reject(400, "unknown_task");
  if (body.spec_hash !== spec.spec_hash) return reject(409, "spec_mismatch");
  if (encoder.encode(body.code).length + encoder.encode(body.explanation).length > 16384)
    return reject(413, "too_large");
  return null;
}

function buildQuestion(body, id) {
  const { item, model, code, explanation } = body;
  const { inputs, ...question } = spec.questions[item];
  const task = spec.tasks[body.task];
  const parts = {
    description: "과제\n" + task.description,
    steps: "핵심 단계\n" + task.steps.join("\n"),
    code: inputs.length === 1 ? code : "제출 코드\n" + code,
    explanation: "설명문\n" + explanation,
  };
  const state = inputs.map(field => parts[field]).join("\n\n");
  const questions = { [item]: question };
  return id === "openai"
    ? decisionRequest(state, questions, model, question.criteria)
    : { model, state, questions };
}

function readScore(answer, question, gpt) {
  if (question.type === "noul") {
    if (answer?.type !== (gpt ? "predicate" : "noul")) return null;
    const p = gpt ? answer.probability : answer.noul;
    if (!Number.isFinite(p) || p < 0 || p > 1) return null;
    return { p_yes: p, confidence: Math.max(p, 1 - p) };
  }
  if (answer?.type !== "score") return null;
  const labels = question.criteria;
  const scores = levelProbabilities(gpt ? decisionScores(answer, labels) : answer, labels);
  if (!scores) return null;
  // The shared decoder allows small rounding errors. Preserve original values in raw_response.
  const sum = scores.reduce((a, b) => a + b, 0);
  const probabilities = scores.map(p => p / sum);
  return { probabilities, confidence: Math.max(...probabilities) };
}

// Upstream error messages may echo a key. Do not persist it in research records.
function sanitizeResponse(raw, keyValue) {
  const text = JSON.stringify(raw, (key, value) => {
    if (/^(?:authorization|api[_-]?key)$/i.test(key)) return "[redacted]";
    if (key.includes(keyValue)) return undefined;
    return typeof value === "string" ? value.replaceAll(keyValue, "[redacted]") : value;
  });
  return JSON.parse(text);
}

export async function judgeBatch(request, env, send = fetch) {
  if (request.method !== "POST") return reject(405, "method_not_allowed");
  if (!authorized(request, env.BATCH_TOKEN)) return reject(401, "bad_token");
  const body = await request.json().catch(() => null);
  const invalid = validate(body, env.WORKER_VERSION);
  if (invalid) return invalid;

  const { item, model } = body;
  const id = routes.get(model);
  const config = providerConfig(id, env);
  if (!config || config.model !== model || !env.BATCH_LIMIT || !env.WORKER_VERSION)
    return reject(503, "not_configured");
  try {
    if (!(await env.BATCH_LIMIT.limit({ key: "batch" })).success) return reject(429, "rate_limited");
  } catch {
    return reject(503, "not_configured");
  }

  const question = spec.questions[item];
  const request_body = buildQuestion(body, id);
  const start = Date.now();
  let raw = null;
  const reply = (status, result) => Response.json({
    item, model_requested: model, worker_version: env.WORKER_VERSION, spec_hash: spec.spec_hash,
    type: question.type, request_body, raw_response: raw, elapsed_ms: Date.now() - start,
    usage: raw?.usage ?? null, ...result,
  }, { status, headers });
  const failed = () => reply(502, { error: "provider_error" });
  try {
    const response = await send(config.url, {
      method: "POST",
      redirect: "manual",
      signal: AbortSignal.timeout(15000),
      headers: { ...config.headers, "Content-Type": "application/json" },
      body: JSON.stringify(request_body),
    });
    const text = await response.text();
    const key = config.headers.Authorization.slice("Bearer ".length);
    try {
      raw = sanitizeResponse(JSON.parse(text), key);
    } catch {
      raw = text.replaceAll(key, "[redacted]");
      return failed();
    }
    const gpt = id === "openai";
    const answer = gpt ? raw?.answers?.[0] : raw?.answers?.[item];
    if (gpt && (!Array.isArray(raw?.answers) || raw.answers.length !== 1 ||
        (answer?.name != null && answer.name !== item))) return failed();
    if (answer?.type === "refusal") return reply(422, { error: "refusal" });
    if (!response.ok || typeof raw?.model !== "string" || !raw.model.trim()) return failed();
    const result = readScore(answer, question, gpt);
    if (!result) return failed();
    return reply(200, {
      model_returned: raw.model, provider: modelRecord(config, raw).upstreamProvider,
      model_confidence: Number.isFinite(answer.confidence) ? answer.confidence : null,
      ...result,
    });
  } catch {
    return failed();
  }
}
