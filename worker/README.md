# 판단 모델 테스트 Worker

Cloudflare Workers Builds에서 저장소의 루트 경로를 `/worker`로 설정하고 빌드 명령은 비워 둡니다. 배포 명령은 `npx wrangler deploy`입니다. 최초 배포 뒤 Worker의 **Settings → Variables and Secrets**에서 아래 두 값을 **Secret**으로 추가하고 변경을 배포합니다.

- `JEV_API_KEY` — 이 Worker 전용으로 새로 만든 TypeSafe API 키. Colab에서 쓰는 키와 나누어 두면 문제가 생겼을 때 이 키만 폐기할 수 있습니다.
- `TEST_PASSWORD` — 교사용으로 새로 정한 별도 암호. 20자 이상 무작위 문자열을 권장합니다. 웹 화면에서는 이 암호만 입력합니다.

### OpenRouter, Microsoft Foundry와 OpenAI 연결

기존 Worker의 Production 설정에 사용할 공급사의 값만 추가한 뒤 배포합니다. 입력한 주소와 모델 이름은 Worker 설정에서만 읽습니다.

| 공급사 | Secret | 텍스트 변수 |
| --- | --- | --- |
| OpenRouter | `OPENROUTER_API_KEY` | Worker에서 Microsoft는 `microsoft/microsoft-decision-1.1`, Gemini는 `google/gemini-decision-1`을 사용합니다. |
| Microsoft Foundry (기존 API 클라이언트 전용) | `MS_API_KEY` (Foundry 리소스 키) | `MS_DEPLOYMENT` (Microsoft-Decision-1의 실제 배포 이름), `MS_SYSTEMONE_URL` (예: `https://<리소스>.services.ai.azure.com/providers/microsoft/v1/systemone`) |
| OpenAI Decisions | `OPENAI_API_KEY` (Decisions 사용 권한이 있는 프로젝트 키) | 모델은 `gpt-6-luna`를 사용합니다. |

같은 가상 답안을 고른 상태에서 모델을 바꿔 각각 판정하면 세션 화면에 모델별 최근 결과가 함께 남습니다. 답안을 바꾸면 비교 결과를 지웁니다. 응답 모델명은 서비스에서 반환한 값입니다. 공통 교사 암호와 요청 한도를 모든 모델에 적용합니다.

OpenRouter를 쓰려면 [키 관리](https://openrouter.ai/settings/keys)에서 키를 발급하고, Cloudflare Workers & Pages → rubric-code-grader → Settings → Variables and Secrets에서 **Secret** 유형으로 `OPENROUTER_API_KEY`를 추가한 뒤 배포합니다. 웹페이지에서 기존 교사용 암호를 입력하고 이름에 **(OpenRouter)**가 붙은 모델을 선택하세요. 두 모델은 같은 키로 OpenRouter의 `POST /api/alpha/decisions`를 호출합니다. [OpenRouter Decisions 규격](https://github.com/OpenRouterTeam/typescript-sdk/blob/main/docs/sdks/decisions/README.mdx)

공급사 형식 참고: [Microsoft Decision 실행기](https://github.com/Azure/azure-sdk-for-python/blob/main/sdk/evaluation/azure-ai-evaluation/azure/ai/evaluation/_evaluators/_common/_model_runners.py), [OpenAI Decisions API](https://developers.openai.com/api/docs/guides/decisions).

**T1 → 교사용 모델 API 테스트**에서 배포 결과의 `https://rubric-code-grader.<계정>.workers.dev` 주소를 입력하고 A 또는 B를 판정합니다. 브라우저는 답안 식별자만 전송하며 Worker가 Colab과 동일한 가상 코드와 질문을 구성합니다.

- 판정 버튼을 한 번 누르면 선택한 공급사에 두 번 요청합니다. 하나는 예/아니오 질문(짝수 합산 여부)이고, 하나는 질문 명세 v0.1의 Q2(변수 이름의 적절성) 점수형 질문입니다. 화면에 예일 확률과 Q2의 단계별 확률이 함께 나오므로, 확률 반환과 한국어 질문 처리를 한 번에 확인할 수 있습니다.
- 모델은 `wrangler.jsonc`의 `JEV_MODEL`에 버전 ID(`jev-1.13.0`)로 고정했습니다. 별칭(`jev-latest`)은 새 출시 때 다른 버전으로 옮겨집니다. 화면에 나오는 모델 이름은 Jev 응답에 찍힌 값입니다.
- 화면의 시간은 Worker가 두 응답을 모두 읽기까지 걸린 시간입니다.
- 호출 제한은 두 가지입니다. 암호 확인 전에 IP별로 분당 10회(`AUTH_LIMIT`)를 세어 암호 추측을 막고, 암호가 맞은 요청은 Cloudflare 위치별로 분당 12회(`DEMO_LIMIT`)까지 Jev를 부릅니다. 하루 전체 사용량 한도와는 별개입니다.

코드 검증은 이 폴더에서 `npm ci`, `npm test`, `npx wrangler deploy --dry-run`으로 진행합니다.
