# 판단 모델 테스트 Worker

Cloudflare Workers Builds에서 저장소의 루트 경로를 `/worker`로 설정하고 빌드 명령은 비워 둡니다. 배포 명령은 `npx wrangler deploy`입니다. 최초 배포 뒤 Worker의 **Settings → Variables and Secrets**에서 아래 두 값을 **Secret**으로 추가하고 변경을 배포합니다.

- `JEV_API_KEY` — 이 Worker 전용으로 새로 만든 TypeSafe API 키. Colab에서 쓰는 키와 나누어 두면 문제가 생겼을 때 이 키만 폐기할 수 있습니다.
- `TEST_PASSWORD` — 교사용으로 새로 정한 별도 암호. 20자 이상 무작위 문자열을 권장합니다. 웹 화면에서는 이 암호만 입력합니다.

### OpenRouter와 OpenAI 연결

기존 Worker의 Production 설정에 사용할 공급사의 값만 추가한 뒤 배포합니다. Worker가 호출 주소와 연구용 모델 ID를 지정합니다.

| 공급사 | Secret | 요청 모델 |
| --- | --- | --- |
| OpenRouter | `OPENROUTER_API_KEY` | Worker에서 Microsoft는 `microsoft/microsoft-decision-1.1-20261117`, Gemini는 `google/gemini-decision-1-20261111`을 사용합니다. |
| OpenAI Decisions | `OPENAI_API_KEY` (Decisions 사용 권한이 있는 프로젝트 키) | 모델은 `gpt-6-luna`를 사용합니다. |

같은 가상 답안을 고른 상태에서 모델을 바꿔 각각 판정하면 세션 화면에 모델별 최근 결과가 함께 남습니다. 답안을 바꾸면 비교 결과를 지웁니다. 짝수 합산 여부와 Q2 각각의 요청 모델, 응답 모델, 제공처를 표시합니다. OpenRouter가 제공처를 생략하면 미확인으로 남깁니다. **현재 판정 결과 JSON 저장**으로 현재 답안의 비교 결과와 판정 시각을 내려받을 수 있습니다. GPT는 루브릭 기술어 문장(`description`)이 기본입니다. Worker에 `labelMode`를 생략해도 같은 문장을 사용합니다. 12월 12일 비교 실험을 재현할 때는 숫자(`numeric`)를 선택할 수 있습니다. A와 B 결과는 답안을 바꾸기 전에 각각 저장합니다. 공통 교사 암호와 요청 한도를 모든 모델에 적용합니다.

OpenRouter를 쓰려면 [키 관리](https://openrouter.ai/settings/keys)에서 키를 발급하고, Cloudflare Workers & Pages → rubric-code-grader → Settings → Variables and Secrets에서 **Secret** 유형으로 `OPENROUTER_API_KEY`를 추가한 뒤 배포합니다. 웹페이지에서 기존 교사용 암호를 입력하고 이름에 **(OpenRouter)**가 붙은 모델을 선택하세요. 두 모델은 같은 키로 OpenRouter의 `POST /api/alpha/decisions`를 호출합니다. [OpenRouter Decisions 규격](https://github.com/OpenRouterTeam/typescript-sdk/blob/main/docs/sdks/decisions/README.mdx)

공급사 형식 참고: [Microsoft Decision 실행기](https://github.com/Azure/azure-sdk-for-python/blob/main/sdk/evaluation/azure-ai-evaluation/azure/ai/evaluation/_evaluators/_common/_model_runners.py), [OpenAI Decisions API](https://developers.openai.com/api/docs/guides/decisions).

**T1 → 교사용 모델 API 테스트**에서 배포 결과의 `https://rubric-code-grader.<계정>.workers.dev` 주소를 입력하고 A 또는 B를 판정합니다. 브라우저는 답안 식별자와 모델 선택, GPT의 단계 이름 형식을 전송합니다. Worker가 고정된 짝수 합산 점검용 코드 A·B를 구성합니다.

- 판정 버튼을 한 번 누르면 선택한 공급사에 두 번 요청합니다. 짝수 합산 여부 질문에는 과제와 코드를 함께 보냅니다. Q2에는 코드만 보내며, 역할을 알 수 없는 변수 이름이 절반 이상이면 0단계입니다. 화면과 저장 파일의 `q2.questionSpec`으로 질문 명세 판(`"0.1"`)을 확인하세요. 12월 10일 결과에는 이전 문구와 과제 설명이 쓰였습니다. 화면에 예일 확률과 Q2의 단계별 확률이 함께 나오므로, 확률 반환과 한국어 질문 처리를 한 번에 확인할 수 있습니다.
- 모델은 `wrangler.jsonc`의 `JEV_MODEL`에 버전 ID(`jev-1.13.0`)로 고정했습니다. 별칭(`jev-latest`)은 새 출시 때 다른 버전으로 옮겨집니다. 화면에 나오는 모델 이름은 Jev 응답에 찍힌 값입니다.
- 화면의 시간은 Worker가 두 응답을 모두 읽기까지 걸린 시간입니다.
- 호출 제한은 두 가지입니다. 암호 확인 전에 IP별로 분당 10회(`AUTH_LIMIT`)를 세어 암호 추측을 막고, 암호가 맞은 요청은 Cloudflare 위치별로 분당 12회(`DEMO_LIMIT`)까지 Jev를 부릅니다. 하루 전체 사용량 한도와는 별개입니다.

Q2 문구와 선택지는 [질문 명세](../config/question_spec.yaml)에서 가져옵니다. 설정을 변경하면 저장소 루트에서 `uv run python -m app spec export`를 실행하고 생성된 `worker/src/spec.json`도 함께 커밋합니다.

코드 검증은 이 폴더에서 `npm ci`, `npm test`, `npx wrangler deploy --dry-run`으로 진행합니다.

## 연구자 PC용 일괄 판정 API

`POST /v1/judge`는 가상 답안 **한 건의 한 항목**을 한 모델로 판정합니다. 연구자 PC에서는 [일괄 판정 명령](../docs/judgments.md)으로 개발용 답안을 순서대로 보내고 중단된 작업을 재개할 수 있습니다. 교사용 `/api/judge`와 인증·호출 한도를 분리했습니다. 브라우저용 CORS를 열지 않습니다.

### 설정

1. Cloudflare에서 Workers & Pages → rubric-code-grader → Settings → Variables and Secrets를 엽니다. **Secret** 유형으로 `BATCH_TOKEN`을 등록하고 변경을 배포합니다. 비밀번호 관리자로 생성한 긴 난수 등 교사용 암호와 다른 값을 사용합니다. 등록하지 않으면 일괄 판정은 401로 차단됩니다.
2. 같은 값은 연구자 PC의 환경 변수 `GRADER_BATCH_TOKEN`에만 두고 Worker 기본 주소는 `GRADER_WORKER_URL`에 둡니다. 토큰을 GitHub Pages, 저장소, 명령 기록, 로그 또는 대화에 넣지 마세요. 기존 공급사 키는 Worker에서만 사용합니다.
3. `BATCH_LIMIT`의 초기값은 네 모델 합산 Cloudflare 위치별 분당 30회입니다. 공급사별 지출 한도는 따로 설정해야 합니다. Microsoft와 Gemini는 날짜가 붙은 모델 ID를 사용하며 OpenRouter의 실제 제공처는 응답으로 확인합니다. 제공처 자체는 고정하지 않았습니다.

### 요청과 기록

인증 헤더는 `Authorization: Bearer <BATCH_TOKEN>`, 본문은 `application/json`입니다. [잠금 후](../docs/validation.md)에는 먼저 같은 인증으로 `POST /v1/manifest`에 빈 JSON 객체를 보냅니다. 공급사에 접속하지 않고 Worker 커밋, 명세 해시와 설정된 모델 ID를 확인합니다.

`POST /v1/judge`에는 아래 여섯 필드를 문자열로 보냅니다. 잠금 후에는 `worker_version`도 함께 보내며 배포 커밋이 다르면 공급사를 호출하기 전에 거절합니다. 질문 문구와 API 주소는 서버에서 결정합니다.

| 필드 | 값 |
| --- | --- |
| `spec_hash` | 현재 `worker/src/spec.json`의 `spec_hash`. 전체 설정의 `bundle_hash`와 구분합니다. |
| `item` | G, Q1, Q2, Q3, Q4 중 하나 |
| `model` | `jev-1.13.0`, `microsoft/microsoft-decision-1.1-20261117`, `google/gemini-decision-1-20261111`, `gpt-6-luna` 중 하나 |
| `task` | T1, T2, T3, T4 중 하나 |
| `code` | PC에서 전처리한 가상 답안 코드 |
| `explanation` | 개인정보 점검을 거친 가상 설명문. 설명이 없으면 빈 문자열 |

코드와 설명문의 UTF-8 크기를 합해 최대 16,384바이트까지 허용합니다. 명세의 `inputs`만 모델에 전달합니다. GPT의 점수형 단계 이름은 기술어 문장입니다. 예·아니오형은 GPT의 질문에 양쪽 기준을 붙이고, Jev와 OpenRouter에는 `criteria`로 전달합니다.

응답에는 요청·응답 모델, 실제 제공처(미확인 시 null), 명세 해시, Worker 커밋, 공급사 요청 본문과 원시 응답, 소요 시간과 사용량을 담습니다. 인증 헤더는 기록하지 않습니다. 예·아니오형의 `confidence`는 `p_yes`와 `1 - p_yes` 중 큰 값입니다. 점수형은 단계 순서로 복원한 확률의 최댓값입니다. 합계와 1의 차이가 0.02 이내인 반올림 오차는 합이 1이 되도록 정규화하고 공급사 원본은 `raw_response`에 유지합니다. 공급사가 별도로 준 신뢰도는 `model_confidence`에 남깁니다.

| HTTP | 처리 |
| --- | --- |
| 400·401·405 | 본문 형식, 항목·모델·과제 ID, 토큰, 요청 방법 확인 |
| 409 | `spec_mismatch` 또는 `worker_mismatch`가 나오면 중단하고 PC와 Worker 명세·배포 판을 대조 |
| 413·429 | 입력 크기 초과 또는 일괄 판정 한도 도달 |
| 503 | 공급사 키, 고정 모델 설정, 빌드 정보 또는 호출 제한 설정 확인 |
| 422·502 | 공급사 판정 거절 또는 공급사 오류. 원시 응답을 함께 반환하며 응답을 받지 못하면 null |

Wrangler는 빌드 중 `build-version.mjs`로 `WORKERS_CI_COMMIT_SHA` 또는 로컬 Git HEAD를 읽어 `worker_version`에 넣습니다. 로컬 배포 시 작업 폴더의 변경 사항을 먼저 커밋하세요. `npm test`와 `npx wrangler deploy --dry-run`은 모델을 호출하지 않습니다.
