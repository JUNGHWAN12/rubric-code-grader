import React, { useState } from "react";

const modelLabels = {
  jev: "Jev",
  "ms-openrouter": "Microsoft Decision 1.1 (OpenRouter)",
  gemini: "Gemini Decision 1 (OpenRouter)",
  openai: "GPT-6-luna (OpenAI Decisions)",
  microsoft: "Microsoft-Decision-1 (Foundry)",
};

export default function JevTest() {
  const [address, setAddress] = useState("");
  const [password, setPassword] = useState("");
  const [provider, setProvider] = useState("jev");
  const [sample, setSample] = useState("A");
  const [pending, setPending] = useState(false);
  const [results, setResults] = useState({});
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (pending) return;
    setResults((prev) =>
      Object.fromEntries(
        Object.entries(prev).filter(([id]) => id !== provider),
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
        body: JSON.stringify({ sample, provider }),
      });
      const data = await response.json();
      if (!response.ok)
        throw new Error(data.error || "Worker 요청이 실패했습니다.");
      if (
        (data.provider ?? "jev") !== provider ||
        data.sample !== sample ||
        !Number.isFinite(data.pYes) ||
        !Number.isFinite(data.elapsedMs) ||
        !Array.isArray(data.q2?.probabilities) ||
        !data.q2.probabilities.every(Number.isFinite) ||
        !Number.isInteger(data.q2.level)
      )
        throw new Error("Worker 응답 형식을 확인하세요.");
      setResults((prev) => ({ ...prev, [provider]: data }));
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
        편집기와 별도로 Colab의 고정 가상 답안을 전송합니다. 예/아니오 질문과 Q2
        점수형 질문을 따로 보내 단계별 확률을 함께 확인합니다.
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
            {`${modelLabels[id]} · 답안 ${result.sample} · 판정 ${result.verdict} · P(예) ${result.pYes.toFixed(3)} · ${result.model} · ${(result.elapsedMs / 1000).toFixed(2)}초`}
            <br />
            {`Q2 변수 이름 · 단계 ${result.q2.level} · 단계별 확률 ${result.q2.probabilities.map((p) => p.toFixed(2)).join(" / ")} · ${result.q2.model}`}
          </p>
        ))}
      </div>
    </details>
  );
}
