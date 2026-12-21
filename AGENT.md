# Customer Manager 개발 규칙

## 실행

최초 설치 시 프로젝트 루트에서 의존성을 설치한다. 가상환경 없이 로컬 Python의 사용자 영역에 설치하며, 프로젝트 의존성은 `requirements.txt`로 관리한다.

```sh
python3 -m pip install --user -r requirements.txt
```

Homebrew Python에서 `externally-managed-environment` 오류가 발생하면 설치 명령에 `--break-system-packages` 옵션을 추가한다. `--user` 옵션은 유지한다.

로컬 서버는 다음 명령으로 실행한다. 환경 변수에 키가 없으면 루프백 주소의 로컬 로그인에 `.jwt-secret`을 만들고 이후 실행에서 재사용한다. 키 파일은 Git에서 제외한다.

```sh
python3 -m uvicorn main:app --host 127.0.0.1 --port 8000
```

OpenAI API 키를 설정할 때는 프로젝트 루트의 `.env`에 `OPENAI_API_KEY`를 저장한다. 서버가 시작할 때 이 파일을 읽으며, 이미 설정된 환경 변수가 우선한다. `.env`는 Git에서 제외한다.

대시보드 질문은 `gpt-5.4-mini`의 Chat Completions에 질문과 SQLite 스키마를 전달한다. 생성된 SQL은 읽기 전용 연결에서 실행하고, 조회 결과는 서버에서 화면에 표시한다.

서버는 시작 시 `database.py`의 `init_db()`를 호출해 누락된 테이블을 생성하고, 필요한 경우 `employees.password_hash`와 `employees.customer_access_approved`를 nullable 칼럼으로 추가한다.

브라우저에서 `/auth/signup`으로 가입하고 `/auth/login`에서 로그인한다. 배포 환경에서 uvicorn을 직접 실행할 때는 UTF-8 기준 32바이트 이상의 서명 키를 `CUSTOMER_MANAGER_JWT_SECRET` 환경 변수로 제공한다. 여러 인스턴스에는 같은 키를 사용한다. 루프백 외 환경의 브라우저 인증에는 HTTPS가 필요하다.

고객 목록·상세·변경 기능을 사용하려면 직원 계정에 대한 관리자 승인이 필요하다. 운영자가 해당 직원과 가입 계정을 직접 확인한 뒤 프로젝트 폴더에서 다음 명령으로 승인한다.

```sh
python3 database.py --approve-customer-access employee@example.com
```

JWT는 60분 동안 유효하다. 유효 기간이 5분 이하로 남았을 때 인증된 요청이 성공하면 새 JWT를 발급한다. 보호 화면에 만료 토큰을 보낸 브라우저는 만료 안내가 있는 로그인 화면으로 이동한다. `Accept: application/json` 요청의 인증 실패는 401 JSON으로 응답한다.

## 테스트

프로젝트 루트에서 테스트를 층별로 실행한다.

| 층 | 검증 범위 | 실행 명령 |
| --- | --- | --- |
| Unit | 이름 검색, 페이지 수 계산, 주문 금액, 응답 파싱, 서명 키 등 함수 단위 동작 | `python3 -m pytest -q tests/unit` |
| Integration | SQLite 쿼리, 스키마 마이그레이션, 읽기 전용 SQL 검증 및 브라우저 시나리오 | `python3 -m pytest -q tests/integration` |
| API | FastAPI 요청·응답, 인증 상태 코드, 고객 목록과 페이지 경계, 대시보드와 내보내기 | `python3 -m pytest -q tests/api` |

E2E는 설치된 Google Chrome을 헤드리스 모드로 열고 임의의 로컬 포트에서 Uvicorn을 시작한다. DB를 사용하는 테스트에는 임시 SQLite DB를 사용한다. 자연어 질문과 AI Insight의 OpenAI 응답은 테스트에서 대체한다.

세 층을 한 번에 실행할 수도 있다.

```sh
python3 -m pytest -q
```

기존 오류의 재발 방지 테스트(와일드카드, JWT 만료·갱신, 스키마에 없는 SQL 등)와 브라우저 테스트는 각각 마커로 실행할 수 있다.

```sh
python3 -m pytest -q -m regression
python3 -m pytest -q -m browser
```

서비스의 Python 소스 줄 커버리지를 측정한다. 테스트 파일은 측정에서 제외되며 전체 커버리지가 80% 미만이면 실패한다. 미실행 줄 번호는 터미널에 표시된다.

```sh
python3 -m pytest -q --cov --cov-report=term-missing
```

서버를 실행한 상태에서 별도 터미널에서 다음 명령을 실행한다.

```sh
curl --fail --silent --show-error --include http://127.0.0.1:8000/health
```

HTTP 상태 코드가 `200 OK`이고 응답 JSON이 `{"service":"Customer Manager","status":"ok"}`인지 확인한다.

## Git 작업 규칙

- `main`에서 직접 작업하거나 커밋하지 않는다. 변경은 별도 작업 브랜치에서 커밋하고 PR을 통해 `main`에 반영한다.
- Python 바이트코드와 테스트 캐시, 로컬 환경 파일, `customer.db` 및 SQLite 보조 파일은 커밋하지 않는다. 각 개발 환경의 기존 DB 파일은 프로젝트 루트에 둔다.

## 재사용 및 금지 규칙

- S1부터 S5까지 같은 프로젝트를 확장한다. 기존 `models.py`의 모델과 `database.py`의 연결 및 세션 설정, 기존 `customer.db`를 재사용한다.
- 칼럼 삭제, 기존 칼럼 타입 변경, 테이블 삭제, DB 파일 교체·초기화 등 데이터 손실을 일으키는 작업은 금지한다. 스키마 확장은 nullable 칼럼이나 새 테이블을 추가하는 방식으로 진행한다.
- 기존 DB를 변경하는 테스트는 복사본에서 실행한다. 원본에 테스트 데이터를 쓰지 않는다.
- 가상환경을 생성하거나 사용하지 않는다. 의존성을 추가하거나 변경할 때는 `requirements.txt`를 함께 갱신한다.
