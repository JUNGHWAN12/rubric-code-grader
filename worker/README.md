# Jev 테스트 Worker

Cloudflare Workers Builds에서 저장소의 루트 경로를 `/worker`로 설정하고 빌드 명령은 비워 둡니다. 배포 명령은 `npx wrangler deploy`입니다. 최초 배포 뒤 Worker의 **Settings → Variables and Secrets**에서 아래 두 값을 **Secret**으로 추가하고 변경을 배포합니다.

- `JEV_API_KEY` — Colab에서 사용한 TypeSafe API 키
- `TEST_PASSWORD` — 교사용으로 새로 정한 별도 암호. 웹 화면에서는 이 암호만 입력합니다.

**T1 → 교사용 Jev API 테스트**에서 배포 결과의 `https://rubric-code-grader.<계정>.workers.dev` 주소를 입력하고 A 또는 B를 판정합니다. 브라우저는 답안 식별자만 전송하며 Worker가 Colab과 동일한 가상 코드와 질문을 구성합니다. 화면의 시간은 Worker에서 Jev 응답을 읽기까지 걸린 시간입니다. 모델 별칭은 `wrangler.jsonc`의 `JEV_MODEL`에서 변경할 수 있습니다. 호출 제한은 Cloudflare 위치별 분당 12회이며 하루 전체 사용량 한도와는 별개입니다.

코드 검증은 이 폴더에서 `npm ci`, `npm test`, `npx wrangler deploy --dry-run`으로 진행합니다.
