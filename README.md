# Customer Manager

FastAPI, SQLAlchemy, SQLite로 구현한 고객 및 매출 관리 웹 서비스입니다. 직원 인증, 고객 관리, 매출 대시보드와 자연어 데이터 조회를 지원합니다.

현재 릴리스는 **v1.0.0**입니다. 변경 이력은 [CHANGELOG.md](CHANGELOG.md)를 참고하세요.

## 주요 기능

| 기능 | 설명 |
| --- | --- |
| 직원 인증 | 회원가입, bcrypt 비밀번호 해시, JWT 로그인·로그아웃, 60분 만료 및 만료 5분 전 자동 갱신 |
| 고객 관리 | 고객 등록·수정·상세 조회 및 주문 이력, 숨김 삭제 |
| 고객 검색 | 이름·이메일 부분 일치 검색, 등급·지역 필터, 페이지당 20명, 검색 조건 유지 |
| 매출 대시보드 | 고객 수, 주문 수, 총 매출, 평균 주문 금액, 최근 12개월 매출 차트 및 표 |
| Export | 월별 매출 CSV, Excel, PDF 다운로드 |
| 자연어 질문 | OpenAI를 통한 SQL 생성, 읽기 전용 DB 조회, 한국어 설명 및 결과 표시 |
| AI Insight | 기존 집계값 기반 요약 및 행동 제안, 생성 실패 시 카드 숨김 |

고객 관리와 대시보드는 관리자 승인을 받은 활성 직원이 이용할 수 있습니다. 숨김 고객과 취소 주문은 매출 집계에서 제외됩니다.

## 설치

Python 3.12 이상을 사용합니다(개발·테스트 확인 버전은 Python 3.14.2). 프로젝트는 가상환경 없이 로컬 Python의 사용자 영역에 설치합니다.

```sh
git clone --branch v1.0.0 https://github.com/jungjihyung0227/customer-manager.git
cd customer-manager
python3 -m pip install --user -r requirements.txt
```

Homebrew Python에서 `externally-managed-environment` 오류가 발생하면 다음 명령으로 설치합니다.

```sh
python3 -m pip install --user --break-system-packages -r requirements.txt
```

실제 브라우저 테스트에는 Google Chrome 설치가 필요합니다.

## Database setup

공용 학습용 DB 또는 기존 `customer.db`가 있다면 제공받은 파일을 프로젝트 루트에 두세요. 이미 사용하던 DB는 백업 후 계속 사용합니다.

```text
customer-manager/
├── customer.db
├── database.py
├── main.py
└── requirements.txt
```

DB 파일이 없는 경우 아래 명령으로 빈 데이터베이스와 필요한 테이블을 생성할 수 있습니다. 공용 고객·주문 데이터는 별도로 준비해야 합니다.

```sh
python3 database.py
```

서버 시작 시 누락된 테이블과 직원 인증용 nullable 칼럼을 추가합니다. DB 파일은 Git 및 소스 릴리스에서 제외됩니다.

## 환경 설정 및 실행

기본 기능은 별도의 API 키 설정 없이 사용할 수 있습니다. 자연어 질문과 AI Insight를 이용하려면 프로젝트 루트의 `.env`에 본인의 OpenAI API 키를 설정합니다.

```dotenv
OPENAI_API_KEY=your_openai_api_key
```

앱은 `gpt-5.4-mini`를 사용합니다. `.env`는 Git에서 제외됩니다.

로컬 서버 실행 명령은 다음과 같습니다.

```sh
python3 -m uvicorn main:app --host 127.0.0.1 --port 8000
```

브라우저에서 [http://127.0.0.1:8000](http://127.0.0.1:8000)을 열어 사용합니다.

로컬 인증용 JWT 서명 키는 최초 사용 시 `.jwt-secret`에 자동 생성되고 이후 재사용됩니다. 루프백 외 배포 환경의 브라우저 인증에는 HTTPS와 UTF-8 기준 32바이트 이상의 `CUSTOMER_MANAGER_JWT_SECRET` 환경 변수가 필요합니다.

서버 상태 확인은 별도 터미널에서 실행합니다.

```sh
curl --fail --include http://127.0.0.1:8000/health
```

정상 응답은 HTTP 200 및 `{"service":"Customer Manager","status":"ok"}`입니다.

## 회원가입 및 관리자 승인

1. 회원가입 화면(`/auth/signup`)에서 직원 계정을 생성합니다.
2. 관리자는 직원과 가입 계정을 확인하고 다음 명령으로 해당 계정을 승인합니다.
3. 로그인 화면(`/auth/login`)에서 로그인하면 고객 목록과 매출 대시보드를 이용할 수 있습니다.

```sh
python3 database.py --approve-customer-access employee@example.com
```

`employee@example.com`은 실제 가입 이메일로 바꿔 입력합니다.

## 고객 관리 및 Export 사용법

고객 목록(`/customers`)에서 검색어와 등급·지역 조건을 적용하고 검색 버튼을 누릅니다. 고객명을 클릭하면 상세와 주문 이력을 확인할 수 있습니다. 고객 등록 및 수정에서 저장을 누르고, 상세 화면에서 숨김 처리할 수 있습니다.

매출 대시보드(`/dashboard`)에서 지표와 월별 매출을 확인하고 원하는 다운로드 버튼을 클릭합니다.

| 버튼 | 파일과 특징 |
| --- | --- |
| CSV 다운로드 | `report_YYYY-MM.csv`, UTF-8 BOM 인코딩 |
| Excel 다운로드 | `report_YYYY-MM.xlsx`, 숫자형 매출 셀과 합계 행 |
| PDF 다운로드 | `report_YYYY-MM.pdf`, A4 가로 및 나눔고딕 한글 폰트 내장 |

보고서에는 최근 12개월 월별 매출을 담으며 최대 10,000행으로 제한합니다. 파일명은 생성 시점의 연월을 사용합니다. CSV·XLSX는 Excel에서, PDF는 PDF 뷰어에서 열 수 있습니다.

자연어 질문 입력창에 예를 들어 `2026년 신규 고객 수`, `이번 달 매출`을 입력하면 생성된 SQL과 결과를 확인할 수 있습니다. AI Insight는 API 키가 설정되어 있고 생성이 성공한 경우에 표시됩니다. 전주 대비 변화와 상위 고객 비중은 현재 집계에 포함되지 않아 해당 수치를 제공하지 않습니다.

## 테스트

| 범위 | 실행 명령 |
| --- | --- |
| Unit | `python3 -m pytest -q tests/unit` |
| Integration | `python3 -m pytest -q tests/integration` |
| API | `python3 -m pytest -q tests/api` |
| Regression | `python3 -m pytest -q -m regression` |
| 브라우저 시나리오 | `python3 -m pytest -q -m browser` |
| 전체 및 커버리지 | `python3 -m pytest -q --cov --cov-report=term-missing` |

DB 테스트는 임시 SQLite를 사용하며 OpenAI 응답은 테스트에서 대체합니다. 전체 줄 커버리지 80% 이상을 기준으로 검사합니다.

## 버전 관리

[Semantic Versioning](https://semver.org/lang/ko/)에 따른 `MAJOR.MINOR.PATCH` 규칙을 사용합니다.

- **MAJOR** — 기존 사용 방식 또는 공개 API와 호환되지 않는 변경
- **MINOR** — 하위 호환성을 유지하는 새로운 기능 추가
- **PATCH** — 하위 호환성을 유지하는 버그 수정

예를 들어 v1.0.0 이후 호환되는 기능 추가 릴리스는 v1.1.0, 버그 수정 릴리스는 v1.0.1입니다. 변경 내역은 CHANGELOG.md의 Unreleased에 기록하고 릴리스 시 버전과 날짜를 명시합니다. 릴리스 버전의 Git 태그는 `vMAJOR.MINOR.PATCH` 형식을 사용합니다.

프로젝트 개발 및 Git 작업 규칙은 [AGENT.md](AGENT.md)를 참고하세요.
