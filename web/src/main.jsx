import JevTest from "./JevTest";
import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { EditorView, basicSetup } from "codemirror";
import { keymap } from "@codemirror/view";
import { indentWithTab } from "@codemirror/commands";
import { indentUnit } from "@codemirror/language";
import { python } from "@codemirror/lang-python";
import { oneDark } from "@codemirror/theme-one-dark";
import {
  Terminal,
  BookOpen,
  History,
  FlaskConical,
  Code2,
  Send,
  FileCode2,
  ChevronRight,
  CircleCheck,
  CircleAlert,
  SlidersHorizontal,
  PanelLeft,
  ClipboardList,
} from "lucide-react";
import { tasks, starter } from "./tasks";
import { Badge } from "@astryxdesign/core/Badge";
import "./style.css";

function Editor({ value, onChange }) {
  const host = useRef(null);
  const notify = useRef(onChange);
  notify.current = onChange;
  useEffect(() => {
    const view = new EditorView({
      parent: host.current,
      doc: value,
      extensions: [
        basicSetup,
        // 파이썬은 4칸 들여쓰기를 쓰고, Tab 키로 들여쓴다. Esc를 누른 뒤 Tab을 누르면 편집기 밖으로 나간다.
        keymap.of([indentWithTab]),
        indentUnit.of("    "),
        python(),
        oneDark,
        EditorView.lineWrapping,
        EditorView.contentAttributes.of({
          "aria-label": "파이썬 코드",
          "aria-describedby": "editor-help",
        }),
        EditorView.updateListener.of((u) => {
          if (u.docChanged) notify.current(u.state.doc.toString());
        }),
      ],
    });
    return () => view.destroy();
  }, []);
  return (
    <>
      <div className="editor" ref={host} />
      <p id="editor-help" className="editorHelp">
        Tab: 4칸 들여쓰기 · Shift+Tab: 내어쓰기 · Esc 다음 Tab: 편집기 밖으로 이동
      </p>
    </>
  );
}

function App() {
  const [page, setPage] = useState("work"),
    [selected, setSelected] = useState(0),
    [drafts, setDrafts] = useState({}),
    [history, setHistory] = useState([]),
    [result, setResult] = useState(null),
    [scenario, setScenario] = useState("pass"),
    [menu, setMenu] = useState(false);
  const resultRef = useRef(null);
  const task = tasks[selected],
    draft = drafts[task.id] ?? { code: starter, reason: "" };
  function edit(field, value) {
    setDrafts((prev) => ({
      ...prev,
      [task.id]: {
        code: starter,
        reason: "",
        ...prev[task.id],
        [field]: value,
      },
    }));
  }
  function choose(index) {
    setSelected(index);
    setPage("work");
    setResult(null);
    setMenu(false);
  }
  function submit(e) {
    e.preventDefault();
    if (!draft.code.trim() || !draft.reason.trim()) return;
    const record = {
      ...draft,
      task,
      scenario,
      time: new Date().toLocaleTimeString("ko-KR", {
        hour: "2-digit",
        minute: "2-digit",
      }),
      id: history.length + 1,
    };
    setHistory((prev) => [record, ...prev]);
    setResult(record);
    requestAnimationFrame(() => resultRef.current?.focus());
  }
  const done = new Set(history.map((h) => h.task.id)).size;
  return (
    <div className="app">
      <header>
        <div className="brand">
          <span className="mark">
            <Terminal size={21} />
          </span>
          Rubric Lab
        </div>
        <div className="headright">
          <span className="demo">
            <i />
            데모 모드
          </span>
          <span className="avatar" aria-label="가상 학생">
            S
          </span>
        </div>
      </header>
      <div className="layout">
        <aside className={menu ? "open" : ""}>
          <button
            className="mobileToggle"
            onClick={() => setMenu(!menu)}
            aria-expanded={menu}
          >
            <PanelLeft size={17} /> 실습 메뉴
          </button>
          <div className="sideBody">
            <p className="sideLabel">워크스페이스</p>
            <button
              className={"nav " + (page === "work" ? "active" : "")}
              onClick={() => {
                setPage("work");
                setMenu(false);
              }}
            >
              <BookOpen />
              과제 실습
            </button>
            <button
              className={"nav " + (page === "history" ? "active" : "")}
              onClick={() => {
                setPage("history");
                setMenu(false);
              }}
            >
              <History />
              제출 기록 <small>{history.length}</small>
            </button>
            <div className="divider" />
            <p className="sideLabel">연습 과제</p>
            {tasks.map((t, i) => (
              <button
                key={t.id}
                className={
                  "tasklink " +
                  (page === "work" && i === selected ? "current" : "")
                }
                onClick={() => choose(i)}
              >
                <b>{t.id}</b>
                {t.title}
              </button>
            ))}
            <div className="progress">
              <div>
                과제 제출 현황 <strong>{done} / 4</strong>
              </div>
              <progress value={done} max="4" aria-label="제출한 과제 수" />
            </div>
          </div>
        </aside>
        <main>
          <div className="crumb">
            실습실 <ChevronRight size={13} />
            {page === "work" ? "과제 실습" : "제출 기록"}
          </div>
          {page === "work" ? (
            <>
              <div className="intro">
                <div>
                  <Badge className="taskid" variant="green" label={task.id} />
                  <span className="topic">{task.topic}</span>
                  <h1>{task.title}</h1>
                </div>
                <span className="python">
                  <Code2 size={16} /> Python 3
                </span>
              </div>
              <div className="columns">
                <section className="card problem">
                  <h2>
                    <BookOpen />
                    문제 설명
                  </h2>
                  <p className="prompt">{task.prompt}</p>
                  <h3>입력</h3>
                  <p>
                    첫째 줄에 한 개 이상의 정수가 공백으로 구분되어 주어집니다.
                  </p>
                  <h3>출력</h3>
                  <p>{task.out}</p>
                  <h3>입출력 예시</h3>
                  <div className="sample">
                    <div>
                      <small>입력</small>
                      <code>{task.input}</code>
                    </div>
                    <div>
                      <small>출력</small>
                      <code>{task.output}</code>
                    </div>
                  </div>
                </section>
                <form className="card solution" onSubmit={submit}>
                  <h2>
                    <FileCode2 />
                    풀이 작성
                  </h2>
                  <div className="filename">
                    <Code2 size={15} />
                    main.py
                  </div>
                  <Editor
                    key={task.id}
                    value={draft.code}
                    onChange={(v) => edit("code", v)}
                  />
                  <label htmlFor="reason">해결 과정</label>
                  <textarea
                    id="reason"
                    value={draft.reason}
                    onChange={(e) => edit("reason", e.target.value)}
                    placeholder="어떤 방법으로 문제를 풀었나요?"
                    required
                  />
                  <div className="scenario">
                    <label htmlFor="scenario">
                      <SlidersHorizontal size={15} />
                      모의 결과
                    </label>
                    <select
                      id="scenario"
                      value={scenario}
                      onChange={(e) => setScenario(e.target.value)}
                    >
                      <option value="pass">모두 통과</option>
                      <option value="edge">경계 테스트 실패</option>
                    </select>
                  </div>
                  <div className="formfoot">
                    <span>코드 실행 없이 선택한 결과를 표시합니다.</span>
                    <button
                      className="primary"
                      disabled={!draft.code.trim() || !draft.reason.trim()}
                    >
                      <Send size={16} />
                      모의 제출
                    </button>
                  </div>
                </form>
              </div>
              {result && (
                <section className="card result" ref={resultRef} tabIndex="-1">
                  <h2>
                    <ClipboardList />
                    모의 제출 결과 <small>#{result.id}</small>
                  </h2>
                  <div className="checks">
                    <span>
                      <CircleCheck /> 기본 테스트 통과
                    </span>
                    <span>
                      {result.scenario === "pass" ? (
                        <CircleCheck />
                      ) : (
                        <CircleAlert />
                      )}{" "}
                      경계 테스트 {result.scenario === "pass" ? "통과" : "실패"}
                    </span>
                  </div>
                  <p>
                    <b>성찰 질문</b>　{result.task.question}
                  </p>
                </section>
              )}
              {task.id === "T1" && <JevTest />}
              <div className="note">
                <FlaskConical size={17} />
                가상 자료를 사용하는 테스트 화면입니다. 입력과 제출 기록은
                새로고침하면 초기화됩니다.
              </div>
            </>
          ) : (
            <>
              <div className="intro">
                <h1>제출 기록</h1>
              </div>
              <section className="card">
                <h2>
                  <History />
                  이번 세션의 제출 <small>{history.length}건</small>
                </h2>
                {history.length === 0 ? (
                  <p>
                    아직 제출 기록이 없습니다. 과제 실습에서 첫 풀이를
                    제출하세요.
                  </p>
                ) : (
                  history.map((r) => (
                    <details key={r.id}>
                      <summary>
                        #{r.id} · {r.task.title}
                        <span>
                          {r.time} ·{" "}
                          {r.scenario === "pass"
                            ? "모두 통과"
                            : "경계 테스트 실패"}
                        </span>
                      </summary>
                      <pre>{r.code}</pre>
                      <p>{r.reason}</p>
                    </details>
                  ))
                )}
              </section>
            </>
          )}
        </main>
      </div>
    </div>
  );
}
createRoot(document.getElementById("root")).render(<App />);
