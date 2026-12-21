# 가상 답안 등록부터 C1·C2 결과 확인까지

연구자 PC에서 만든 **가상 답안만** 사용한다. 실명과 작성자 코드의 대응표는 따로 보관한다. 이 과정은 모델 API를 호출하지 않는다. 등록 단계에서는 코드를 실행하지 않으며 테스트 명령만 일회용 Docker 컨테이너에서 답안을 실행한다.

## 실행 이미지 준비

Linux 컨테이너를 지원하는 Docker와 uv를 설치한 후 저장소 루트에서 실행한다.

```sh
uv sync --locked
uv run python -m app image build
```

[Dockerfile](../app/grading/image/Dockerfile)은 Python 3.13 기반 이미지를 다이제스트로 고정하고 표준 라이브러리를 미리 컴파일한다. 빌드할 때 답안과 DB를 Docker로 보내지 않는다. 초기 빌드에서 기반 이미지 다운로드가 필요할 수 있다. 이후 답안 실행은 네트워크 없이 읽기 전용 컨테이너에서 진행한다. 사례당 1초, 답안당 5초 제한은 유지한다.

빌드에 성공하면 이 PC에서 만든 이미지의 SHA-256 ID를 `data/runner-*.iid`에 기록한다. 실행 시 이 ID를 사용한다. 다른 PC에 옮겼거나 Docker가 이미지를 정리했거나 빌드 파일이 바뀌면 `image build`를 다시 실행한다. 빌드한 이미지를 외부 레지스트리에 게시할 필요가 없다.

## 점검용 가상 답안 1,200건

[공개된 AI 생성 자료](../examples/check-answers/README.md)를 이용해 격리 실행기와 전처리를 점검한다. [실행 이미지 준비](#실행-이미지-준비)를 마친 뒤 저장소 루트에서 실행한다.

```sh
uv run python -m app check import
uv run python -m app check run --jobs 4
uv run python -m app check report
```

- `import`는 과제 카드와 원본 테스트의 순서·입력·기대 출력을 확인하고, 과제별 300건을 `data/check-answers.jsonl`로 변환해 `data/check.sqlite3`에 등록한다. 재등록해도 중복으로 저장하지 않는다. 기존 변환 파일이 다르면 덮어쓰지 않고 중단한다.
- `run`은 답안마다 일회용 컨테이너를 사용한다. `--jobs`는 동시 실행 수로 기본값은 1이며 8까지 지정할 수 있다. 중단한 경우 같은 명령으로 저장되지 않은 답안부터 이어서 실행한다.
- `report`는 저장된 결과를 원본의 `C1_detail`·`C2_detail`과 사례별로 대조한다. `run` 종료 시에도 같은 보고서가 나온다. 미실행 답안(`pending`), 판정 차이(`mismatches`), 주석·금지 함수 처리 문제(`preprocessing_issues`)가 하나라도 있으면 `verified`가 false이고 종료 코드는 1이다.

총 6,600사례에서 `passed`는 정답 출력 수이고, `matched`는 의도한 오답까지 포함해 예상 판정과 일치한 수다. 예를 들어 오류가 나도록 만든 답안이 예상대로 실패하면 대조 성공으로 센다. 이 수치는 실행기를 검증하는 데만 쓴다. 점검용 DB는 연구용 분리·실행·내보내기 명령에서 열 수 없고, 이 자료로 모델의 일치도나 임계값을 정하지 않는다.

### 소요 시간 확인

`check report`, `check run`과 `test run`의 JSON에서 `timing`을 확인한다. 컨테이너 준비와 정리 시간은 제외한다.

| 필드 | 의미 |
| --- | --- |
| `slow_cases` | 600 ms를 초과한 사례 수. 정확히 600 ms인 사례는 제외한다. |
| `normal_median_ms` | 실행 오류 없이 끝난 사례의 중앙값. 오답 출력도 포함한다. |
| `runtime_error_median_ms`, `runtime_error_max_ms` | 실행 오류 사례의 중앙값과 최댓값. 문법 오류나 시간 초과는 제외한다. |
| `runtime_error_within_2x` | 실행 오류 중앙값이 정상 중앙값의 두 배 이하인지 표시한다. 비교할 수 없으면 null이다. |

시간 목표는 판정 일치 여부(`verified`)와 따로 확인한다. PC와 동시 실행 수가 다르면 소요 시간도 달라진다. 실행기의 [예외 처리](../app/grading/image/sitecustomize.py)는 단순한 내장 예외에서 기록에 필요한 마지막 줄을 직접 출력한다. 별도 메모가 붙은 예외나 사용자 정의 예외 등은 Python 기본 처리를 사용한다.

## 명령 점검용 예제 14건

[실행 이미지 준비](#실행-이미지-준비)를 마친 뒤 저장소 루트에서 실행한다. [예제 14건](../examples/answers.jsonl)은 명령을 점검하는 용도다. 연구용 자료와 섞이지 않도록 별도 DB를 지정했다.

```sh
uv run python -m app answers import examples/answers.jsonl --db data/demo.sqlite3 --split-seed 20261212
uv run python -m app test run --split dev --db data/demo.sqlite3
uv run python -m app export tests data/demo-results.csv --db data/demo.sqlite3
```

개발용 4건과 검증용 10건으로 고정된다. 이 예제는 작아서 검증용 단계별 15건 미충족 경고가 정상이다. 개발용 답안은 과제마다 한 건씩이며 CSV에는 C1·C2 사례 22행이 나온다. 다시 내보낼 때는 기존 파일을 덮어쓰지 않도록 새 파일명을 쓴다.

## 연구용 설계표

기본 DB는 `data/grader.sqlite3`다. `data/`는 Git에서 제외되며, 폴더를 직접 만들어 원본을 넣어도 된다. CSV는 첫 행에 아래 열 이름을 쓰고, 쉼표와 줄바꿈이 들어간 셀을 큰따옴표로 감싼다. JSONL은 같은 이름의 JSON 객체를 한 줄에 하나씩 쓴다. 두 형식 모두 UTF-8이며 파일 앞의 BOM을 허용한다.

```csv
answer_id,task,author_code,intended_level,error_type,out_of_scope,code,explanation,Q1,Q2,Q3,Q4
```

| 열 | 입력 방법 |
| --- | --- |
| `answer_id` | 전체 자료에서 고유한 답안 번호. 앞자리 0을 보존하려면 문자열로 쓴다. |
| `task` | T1, T2, T3, T4 중 하나 |
| `author_code` | 작성자별 익명 코드. 예를 들어 R1, C1 등 |
| `intended_level` | 설계표의 전체 의도 수준. 예를 들어 상·중·하 등 연구자가 정한 값 |
| `error_type` | 의도한 오류 유형. 없으면 빈 문자열 허용 |
| `out_of_scope` | 범위 밖은 true, 범위 안은 false. 1·0 또는 예·아니오도 허용 |
| `code` | 비어 있지 않은 코드 원문. 문법 오류 답안도 등록 가능 |
| `explanation` | 설명문 원문. 설명이 없으면 빈 문자열 |
| `Q1`, `Q2`, `Q3`, `Q4` | 선택 열. 항목별 의도 단계는 각각 0\~3, 0\~2, 0\~3, 예·아니오. 미정이면 생략하거나 비워 둔다. |

등록 시 설명문에서 이메일·휴대전화·학번·이름 표기 등 개인정보 의심 패턴을 검사한다. 자동 검사가 모든 개인정보를 찾을 수 없으므로 작성자 코드, 코드 원문과 설명문을 직접 확인한다. 파일 한 건이라도 형식 오류, 개인정보 의심, 같은 번호의 내용 충돌이 있으면 **해당 파일 전체**를 등록하지 않는다. 같은 번호로 같은 내용을 다시 등록하면 건수가 늘지 않는다. 다른 번호는 별개 답안으로 취급하므로 번호를 바꿔 중복 등록하지 않는다.

## 분리 전에 확인할 사항

```sh
uv run python -m app answers import data/answers.csv
uv run python -m app answers split --seed 20261212 --preview
```

- 예제 시드 대신 연구용으로 미리 정한 정수를 사용한다. 과제·작성자 코드·범위 안팎별로 묶는다. 전체의 30%를 반올림한 개발용 건수를 층별로 배분한다. 각 층 30%의 정수 부분을 먼저 배정하고 남은 자리는 소수 부분이 큰 층부터 배정한다. 동률과 층 내부 순서는 시드와 층 키 또는 답안 번호의 SHA-256으로 정하므로 원본 파일 순서와 무관하다.
- `--preview`는 답안별 배정을 저장하지 않고 집계만 보여 준다. `validation_levels`는 범위 안 검증용 답안의 항목별 의도 단계 수다. 전체 의도 수준은 `validation_intended_levels`에 따로 집계하며 개별 단계를 추정하는 데 쓰지 않는다. `missing_levels`는 미입력 수, `shortfalls`는 최소 15건까지 더 필요한 수다. 실제 채점 결과의 단계별 분포는 추후 별도로 확인한다.
- 부족한 단계가 있으면 같은 시드로 자료를 보완해 미리보기를 반복한다. 기준 미달은 경고로 표시하며 **확정 명령은 미달이어도 분리를 고정한다.** 번호를 유지한 채 기존 답안을 수정해야 한다면 완성된 원본을 새 DB 경로에 다시 등록한다.

## 분리 고정과 실행

```sh
uv run python -m app answers split --seed 20261212
uv run python -m app test run --split dev
uv run python -m app export tests data/dev-tests.csv
```

분리를 확정하면 같은 시드로 다시 조회할 수 있다. 다른 시드와 새 답안 추가는 거부한다. 종합 설계표가 완성된 경우 등록할 때 `--split-seed`로 분리를 함께 고정할 수 있다. 이 단계는 이후의 연구 설정 잠금(v1.1)과 별개다.

잠금 전에는 개발용 답안만 실행한다. [잠금 후 검증용 실행](validation.md)도 가능하다. 설정 해시(`bundle_hash`)와 실행 환경 해시(`runtime`)가 모두 같을 때만 이미 저장한 결과를 재사용하고, 중단된 경우 남은 답안부터 이어서 실행한다. 실행 환경 해시는 실제 이미지 ID, 실행기 코드, 컨테이너 감독 코드로 계산한다. 이전 DB에서 실행 환경을 구분하지 않았던 결과는 `legacy`로 보존하고 새 환경에서 다시 실행한다. CSV에는 현재 환경의 결과만 담고 마지막 열에 `runtime`을 기록한다. 설정과 결과는 SQLite(WAL)에 보관한다. 백업 시에는 모든 명령 종료 후 DB와 내보낸 파일을 연구 자료 정책에 따라 암호화해 보관한다.

CSV에는 현재 설정의 개발용 테스트가 모두 끝난 뒤에만 한 사례당 한 행을 쓴다. `passed`는 출력 일치 여부이며, `error`가 비어 있어도 출력이 다르면 실패다. `stderr_last_line`은 답안이 출력할 수 있는 진단용 문자열이다. 코드와 출력이 그대로 들어가므로 스프레드시트에서 수식으로 해석하지 않도록 분석 노트북에서 문자열로 읽는다.

```python
import pandas as pd

cases = pd.read_csv("data/dev-tests.csv", encoding="utf-8-sig", dtype=str, keep_default_na=False)
print(cases.groupby(["task", "group", "passed"]).size())
```
