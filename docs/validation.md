# 검증 전 잠금과 분석용 CSV

연구자가 작성한 가상 답안을 [등록하고 분리](answers.md)한 뒤 [개발용 판정](judgments.md)과 [임계값 비교](thresholds.md)를 마친다. 실제 학생 자료와 공개 점검용 1,200건은 사용하지 않는다. 명령은 저장소 루트에서 실행한다.

## 1. 설정 고정

모델별로 결정한 임계값을 `data/thresholds.json`에 작성한다. 아래 값은 형식 예시다. 연구용 설정은 전문가 검토 뒤 확정한다.

```json
{
  "jev-1.13.0": {"G": 0.8, "Q1": 0.7, "Q2": 0.7, "Q3": 0.7, "Q4": 0.8},
  "gpt-6-luna": {"G": 0.8, "Q1": 0.7, "Q2": 0.7, "Q3": 0.7, "Q4": 0.8}
}
```

사용할 모델만 넣는다. 허용 목록은 [Worker 문서](../worker/README.md)에 있다. 각 모델의 관문 G와 Q1~Q4는 모두 0~1의 수여야 한다. `WORKER_COMMIT`에는 실제 배포된 Worker 빌드의 Git 커밋 40자리를 넣는다. Worker는 `POST /v1/manifest`를 지원하는 판이 필요하다.

```sh
uv run python -m app lock --thresholds data/thresholds.json --worker-version "$WORKER_COMMIT"
uv run python -m app lock --check
```

첫 명령은 로컬에서 실행한다. `locks/v1.1.json`에 설정 묶음과 질문 명세의 해시, Worker 커밋, 허용 모델별 임계값, UTC 시각과 변경 사유를 저장한다. 임계값 원본 파일을 수정해도 잠금은 유지된다. 같은 설정은 다시 저장하지 않는다. 변경이 필요하면 첫 명령에 `--change "변경 사유"`를 추가한다. 원본 파일과 잠금 이력을 백업한다. 변경 사유에 답안, 개인정보, 토큰을 넣지 않는다.

`--check`는 연구자 PC의 `GRADER_WORKER_URL`과 `GRADER_BATCH_TOKEN`을 사용한다. 답안을 보내지 않고 Worker 배포 판, 명세와 모델 설정을 확인한다. 공급사 키 유효성, 잔액, 실제 응답 모델까지 확인하려면 별도 호출이 필요하다. 해시로 파일의 우발적인 수정을 감지하며, 과거 파일로의 복원이나 이력 전체의 재작성은 별도 버전 기록과 대조해야 한다.

## 2. 검증용 채점

```sh
uv run python -m app test run --split validation
uv run python -m app judge run --split validation --runs 3 --dry-run
uv run python -m app judge run --split validation --runs 3
```

- 첫 명령은 Docker에서 C1·C2를 실행한다. AI 관문 판정과 관계없이 테스트한다.
- `--dry-run`은 Worker에 접속하지 않는다. 아직 G 판정이 없는 건은 5항목으로 계산하므로 표시된 남은 수는 상한이다.
- 마지막 명령은 **유료 호출이 발생할 수 있다**. 잠금에 포함한 모델 중 일부만 실행할 때는 `--model`로 고른다. 미완료 작업이 있으면 답안 전송 전에 Worker 설정을 확인하고 각 판정 요청에서도 배포 커밋을 확인한다. 잠금과 다른 모델이 응답하면 해당 시도를 실패로 남기고 멈춘다.
- 검증용은 모델·회차마다 G를 먼저 판정한다. ‘예’ 확률이 임계값 이상이거나 동점·거절이면 나머지 4건은 호출하지 않고 검토로 보낸다. 실행 요약의 `skipped`에 건수가 표시된다. 관문을 통과한 항목은 신뢰도가 임계값 이상일 때 자동 처리한다. 개발용은 후보 비교를 위해 5개 항목을 모두 수집한다.
- 같은 잠금에서 재개하면 최종 판정을 재사용한다. **새 잠금은 별도 작업**이다. 변경 전 결과는 DB에 보존하며 새 잠금에서는 다시 호출될 수 있다. 잠금 전 개발용 분석은 잠금 생성 전에 내보낸다. 기존 DB는 첫 쓰기 시 판정 기록에 빈 잠금 ID가 추가된다.

## 3. CSV 내보내기

```sh
uv run python -m app export analysis data/validation.csv --split validation --runs 3
uv run python -m app export analysis data/with-reference.csv --split validation --runs 3 --reference data/reference.csv
```

기본 자료는 `dev`다. DB 위치가 다르면 `--db`를 추가한다. 현재 설정과 잠금에 해당하는 완료 판정만 읽으며, 외부 호출은 없다. 모델과 회차 지정은 [임계값 비교](thresholds.md)와 같다. 모든 답안이 문법 오류나 크기 제한으로 제외된 경우에는 `--runs`와 모델 범위가 필요하다. 미완료 항목이 섞이면 중단한다. UTF-8 BOM으로 새 파일을 만들며 기존 파일을 덮어쓰지 않는다.

각 행의 단위는 답안 × 항목(G 포함 5개) × 요청 모델 × 회차다. 거절과 관문에서 건너뛴 항목도 남긴다. 코드, 설명문, 작성자, 원시 응답은 제외한다. 번호와 결과가 있는 연구 자료이므로 Git에서 제외된 `data/` 또는 저장소 밖에 보관한다.

| 열 | 의미 |
| --- | --- |
| `gate_level`, `gate_p_yes`, `gate_decision` | 최고 확률 단계, 범위 밖일 확률, 임계값을 적용한 관문 처리 결과 |
| `decision`, `review_reason` | 관문 통과 pass, 자동 처리 automatic, 교사 검토 review, 잠금 전 미확정 unlocked와 검토 사유 |
| `reference_level` | 선택한 자료 전체에 대해 [기준 점수 형식](thresholds.md#기준-점수)으로 제공한 값. 생략 시 빈칸 |
| `level`, `confidence`, `model_confidence` | 선택한 단계, 최대 확률, 공급사가 별도로 준 신뢰도 |
| `model_requested`, `model_returned`, `provider` | 요청한 모델, 실제 응답 모델, 확인된 제공처 |
| `cost_usd`, `estimated_input_usd` | 공급사가 보고한 usage.cost와 [계획서](plan.md) 단가로 계산한 입력 비용 추정치. 두 값을 더하지 않는다. 입력 100만 토큰당 Jev·Microsoft 0.042달러, GPT·Gemini 0.10달러를 적용한다. |
| `elapsed_ms`, `finished_at` | Worker에서 측정한 공급사 응답 시간과 DB 저장 완료 시각(UTC) |

미호출 또는 미제공 값은 빈칸이다. 비용과 시간은 최종 판정 기준이며 재시도 비용은 공급사 청구 내역에서 확인한다. 스프레드시트 수식으로 해석될 수 있는 문자열 앞에는 작은따옴표를 붙인다.
