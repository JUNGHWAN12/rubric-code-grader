# Rubric Lab 학생 화면 데모

연구 과제를 대신하는 가상 연습 문제 4개로 제출 화면을 시험합니다. 모의 결과를 선택하고 코드와 해결 과정을 제출하면 예시 결과와 성찰 질문이 표시됩니다. 제출 내용은 현재 탭의 메모리에만 보관합니다. T1의 교사용 Jev API 테스트는 별도로 고정 답안 A·B를 Worker에 보냅니다. [Worker 설정](../worker/README.md)

## 로컬 실행

Node.js 24에서 저장소의 `web` 디렉터리로 이동해 `npm ci`, `npm run dev`를 실행합니다. 배포본은 `npm run build`로 생성되며 `npm run preview`로 확인할 수 있습니다.

## GitHub Pages 배포

1. GitHub 저장소의 **Settings → Pages → Build and deployment → Source**에서 **GitHub Actions**를 선택합니다.
2. `web/`과 `.github/workflows/pages.yml`을 포함한 변경사항을 `main`에 푸시합니다. 이미 반영했다면 **Actions → Deploy student demo to Pages → Run workflow**로 실행합니다.
3. **deploy** 작업이 성공하면 실행 요약의 **github-pages** 링크에서 과제를 열고 모의 제출을 확인합니다. 공개 대상은 `web/dist`입니다.

이 데모의 빌드와 배포에는 AI API 키가 필요하지 않습니다.
