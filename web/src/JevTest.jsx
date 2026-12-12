import React, { useState } from "react";

const modelLabels = {
  jev: "Jev",
  "ms-openrouter": "Microsoft Decision 1.1 (OpenRouter)",
  gemini: "Gemini Decision 1 (OpenRouter)",
  openai: "GPT-6-luna (OpenAI Decisions)",
};

function ModelRecord({ result }) {
  if (!result.modelRequested) return <small>응답 모델 {result.model}</small>;
  return <small>요청 모델 {result.modelRequested} · 응답 모델 {result.model}
    {result.model !== result.modelRequested && " (요청과 다름)"} · 제공처 {result.upstreamProvider || "미확인"}</small>;
}

function saveResults(results) {
  const file = new Blob([JSON.stringify(Object.values(results), null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = `rubric-model-test-${new Date().toISOString().replaceAll(":", "-")}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export default function JevTest() {
  const [address, setAddress] = useState("");
  const [password, setPassword] = useState("");
  const [provider, setProvider] = useState("jev");
  const [labelMode, setLabelMode] = useState("numeric");
  const resultKey = provider === "openai" ? `openai-${labelMode}` : provider;
  const [sample, setSample] = useState("A");
  const [pending, setPending] = useState(false);
  const [results, setResults] = useState({});
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (pending) return;
    setResults((prev) =>
      Object.fromEntries(
        Object.entries(prev).filter(([id]) => id !== resultKey),
      ),
    );
    setError("");
    let url;
    try {
      url = new URL(address.trim());
      if (
        url.protocol !== "https:" ||
        !/^rubric-code-grader\.[a-z0-9-]+\.workers\.dev$/.test(url.hostname) ||
        url.username ||
        url.password ||
        url.port
      )
        throw new Error();
    } catch {
      setError(
        "배포한 rubric-code-grader.<계정>.workers.dev의 HTTPS 주소를 입력하세요.",
      );
      return;
    }
    setPending(true);
    try {
      const response = await fetch(new URL("/api/judge", url.origin), {
        method: "POST",
        redirect: "error",
        signal: AbortSignal.timeout(22000),
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${password}`,
        },
        body: JSON.stringify({ sample, provider, ...(provider === "openai" && { labelMode }) }),
      });
      const data = await response.json();
      if (!response.ok)
        throw new Error(data.error || "Worker 요청이 실패했습니다.");
      if (
        (data.provider ?? "jev") !== provider ||
        data.sample !== sample ||
        (provider === "openai" && (data.q2?.labelMode ?? "numeric") !== labelMode) ||
        !Number.isFinite(data.pYes) ||
        !Number.isFinite(data.elapsedMs) ||
        !Array.isArray(data.q2?.probabilities) ||
        !data.q2.probabilities.every(Number.isFinite) ||
        !Number.isInteger(data.q2.level)
      )
        throw new Error("Worker 응답 형식을 확인하세요.");
      setResults((prev) => ({ ...prev, [resultKey]: data }));
    } catch (err) {
      setError(
        err instanceof TypeError ||
          err instanceof SyntaxError ||
          err.name === "TimeoutError"
          ? "Worker 주소, 배포 상태와 연결을 확인하세요."
          : err.message,
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <details className="card jev-test">
      <summary>교사용 모델 API 테스트</summary>
      <p>
        편집기와 별도로 Colab의 고정 가상 답안을 전송합니다. 짝수 합산 여부는 과제와 코드를, Q2 변수 이름은 코드만 보내 판정합니다.
      </p>
      <form onSubmit={submit}>
        <fieldset disabled={pending}>
          <label>
            Worker 주소
            <input
              type="url"
              required
              value={address}
              placeholder="https://rubric-code-grader.계정.workers.dev"
              onChange={(e) => setAddress(e.target.value)}
            />
          </label>
          <label>
            교사용 테스트 암호
            <input
              type="password"
              required
              autoComplete="off"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          <label>
            판단 모델
            <select
              value={provider}
              onChange={(e) => {
                setProvider(e.target.value);
                setError("");
              }}
            >
              {Object.entries(modelLabels).map(([id, label]) => (
                <option key={id} value={id}>{label}</option>
              ))}
            </select>
          </label>
          {provider === "openai" && (
            <label>
              GPT 단계 이름
              <select value={labelMode} onChange={(e) => { setLabelMode(e.target.value); setError(""); }}>
                <option value="numeric">숫자 (0·1·2)</option>
                <option value="description">루브릭 기술어 문장</option>
              </select>
            </label>
          )}
          <label>
            가상 답안
            <select
              value={sample}
              onChange={(e) => {
                setSample(e.target.value);
                setResults({});
                setError("");
              }}
            >
              <option value="A">A · 짝수만 합산</option>
              <option value="B">B · 홀수만 합산</option>
            </select>
          </label>
          <button className="primary">
            {pending ? "판정 중…" : "선택한 모델로 판정"}
          </button>
        </fieldset>
      </form>
      <div role="status">
        {error}
        {Object.entries(results).map(([id, result]) => (
          <p key={id}>
            {`${modelLabels[result.provider ?? "jev"]} · 답안 ${result.sample} · 판정 ${result.verdict} · P(예) ${result.pYes.toFixed(3)} · ${(result.elapsedMs / 1000).toFixed(2)}초`}
            <br />
            <ModelRecord result={result} />
            <br />
            {`Q2 변수 이름 (${result.q2.questionSpec ? `v${result.q2.questionSpec}` : "버전 미기록"}) · 단계 ${result.q2.level} · 단계별 확률 ${result.q2.probabilities.map((p) => p.toFixed(2)).join(" / ")}`}
            <br />
            {result.q2.labelMode && <small>단계 이름 {result.q2.labelMode === "numeric" ? "숫자" : "기술어 문장"} · </small>}
            <ModelRecord result={result.q2} />
          </p>
        ))}
      </div>
      {Object.keys(results).length > 0 && (
        <button type="button" onClick={() => saveResults(results)}>현재 판정 결과 JSON 저장</button>
      )}
    </details>
  );
}
