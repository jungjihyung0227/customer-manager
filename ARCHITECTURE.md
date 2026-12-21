# Customer Manager 아키텍처

Customer Manager는 기존 SQLite 데이터베이스를 기반으로 직원 인증, 고객 관리, 매출 분석 및 AI 기능을 제공하는 웹 서비스다. S1부터 S5까지 하나의 프로젝트를 단계적으로 확장했으며, 이 문서는 v1.0.0 기준의 개발 흐름과 구현 구조를 설명한다.

## 1. 시나리오별 개발 흐름

| 단계 | 개발 목표 | 주요 구현 | 완료 결과 |
| --- | --- | --- | --- |
| S1 | 프로젝트 골격 | FastAPI 앱, SQLAlchemy, SQLite 연결, 기능별 라우터, 개발 규칙 | 홈 화면 200 OK와 초기 테스트 |
| S2 | 인증 | 회원가입, bcrypt 해시, JWT 로그인·로그아웃, 만료 안내와 자동 갱신 | 인증 상태 유지 및 보호 라우트 |
| S3 | 고객 관리 | 목록, 페이지네이션, 검색, 필터, 등록·수정·숨김 삭제, 주문 이력 | 고객 관리 TODO 100% |
| S4 | 대시보드 및 AI | 매출 지표·차트, CSV·Excel·PDF Export, 자연어 SQL, AI Insight | 대시보드 TODO 100% |
| S5 | 테스트 및 릴리스 | Unit·Integration·API, Regression, Coverage, 릴리스 문서·태그 | v1.0.0 릴리스, 테스트 139개 통과 |

```mermaid
flowchart LR
    S1["S1 프로젝트 골격"] --> S2["S2 인증"]
    S2 --> S3["S3 고객 관리"]
    S3 --> S4["S4 대시보드·AI"]
    S4 --> S5["S5 테스트·릴리스"]
```

## 2. 시스템 구성

```mermaid
flowchart TD
    Browser["사용자 브라우저<br/>HTML · CSS · Chart.js"] -->|"HTTP 요청 · JWT 쿠키"| App["Uvicorn · FastAPI<br/>main.py"]
    App --> Auth["인증 라우터<br/>routers/auth.py"]
    App --> Customers["고객 라우터<br/>routers/customers.py"]
    App --> Dashboard["대시보드 라우터<br/>routers/dashboard.py"]
    Customers -->|"인증 및 접근 승인 확인"| Auth
    Dashboard -->|"고객·매출 화면 접근 확인"| Auth
    Auth --> DB["SQLAlchemy<br/>database.py · models.py"]
    Customers --> Queries["고객 공통 조회<br/>customer_queries.py"]
    Dashboard --> Queries
    Queries --> DB
    Customers --> DB
    Dashboard --> DB
    DB --> SQLite[("SQLite · customer.db")]
    Dashboard --> Export["리포트 생성<br/>report_exports.py"]
    Dashboard --> Questions["자연어 SQL<br/>dashboard_questions.py"]
    Dashboard --> Insights["AI Insight<br/>dashboard_insights.py"]
    Questions -->|"읽기 전용 sqlite3"| SQLite
    Questions --> OpenAI["OpenAI API<br/>gpt-5.4-mini"]
    Insights --> OpenAI
    Auth --> Views["Jinja2 템플릿<br/>templates/base.html"]
    Customers --> Views
    Dashboard --> Views
    Views -->|"HTML 응답"| Browser
    Export -->|"파일 다운로드"| Browser
```

앱은 단일 FastAPI 프로세스에서 각 기능을 라우터와 모듈로 구성한다. Jinja2 템플릿에서 서버 렌더링한 HTML을 브라우저에 전달하며, 매출 차트와 AI Insight에는 브라우저 측 JavaScript를 사용한다.

| 기술 | 역할 |
| --- | --- |
| Python, FastAPI, Uvicorn | 웹 요청 처리, 입력 검증, 애플리케이션 실행 |
| SQLAlchemy, SQLite | 모델, DB 연결 및 트랜잭션, 데이터 저장과 조회 |
| Jinja2, CSS, Chart.js | 화면 렌더링, 공통 레이아웃, 월별 매출 차트 |
| bcrypt, PyJWT | 비밀번호 해시 및 JWT 서명·검증 |
| OpenAI Chat Completions | 자연어 질문의 SQL 생성, AI Insight 행동 제안 |
| csv, openpyxl, ReportLab | CSV, Excel, PDF 리포트 생성 |
| pytest, pytest-cov, Playwright | 자동 테스트, 줄 커버리지, 실제 Chrome 시나리오 |

기술 선택의 근거는 ADR 문서에 기록되어 있다.

- [ADR-001 FastAPI 선택](docs/adr/ADR-001-web-framework.md)
- [ADR-002 SQLite 선택](docs/adr/ADR-002-database.md)
- [ADR-003 JWT 선택](docs/adr/ADR-003-auth.md)

## 3. S1 프로젝트 골격

`main.py`가 FastAPI 애플리케이션의 진입점이다. 시작 시 `.env`의 설정을 읽고 `database.init_db()`를 호출하여 누락된 테이블과 필요한 nullable 칼럼을 추가한다.

- `main.py`에서 인증·고객·대시보드 라우터를 등록한다.
- `database.py`에서 SQLAlchemy 엔진과 세션 팩토리를 제공한다.
- `models.py`에서 고객·직원·상품·주문 모델을 관리한다.
- `templates/base.html`에서 공통 내비게이션과 로그인 상태를 표시한다.
- 초기 루트 상태 확인 기능은 후속 작업에서 `/health`로 이동했고, `/`는 메인 HTML 화면을 렌더링한다.
- `AGENT.md`와 `.gitignore`에 실행법, 테스트법, Git 작업 규칙 및 데이터 보호 규칙을 기록했다.

## 4. S2 인증

```mermaid
sequenceDiagram
    participant U as 브라우저
    participant A as 인증 라우터
    participant D as SQLite employees
    U->>A: 회원가입 요청
    A->>A: 입력 검증, bcrypt 해시
    A->>D: 직원 계정 저장
    Note over D: 운영자가 직원 확인 후 접근 승인
    U->>A: 이메일·비밀번호 로그인
    A->>D: 직원 계정 및 해시 조회
    A->>A: 비밀번호 검증, JWT 발급
    A-->>U: httpOnly 쿠키, 고객 목록 또는 홈 이동
    U->>A: 보호 화면 요청 및 JWT 쿠키
    A->>A: 서명·만료 검증
    A->>D: 활성 직원 및 접근 승인 확인
    A-->>U: 인증 결과 또는 만료 안내
```

| 구성 요소 | 책임 |
| --- | --- |
| `routers/auth.py` | 가입, 로그인, 로그아웃, 쿠키 설정, 현재 직원 확인, 접근 승인 검사 |
| `local_auth_key.py` | 로컬 JWT 서명 키의 안전한 생성과 재사용 |
| `main.py` | 인증 성공 응답에 갱신된 JWT 쿠키를 적용하는 미들웨어 |
| `employees` 테이블 | 기존 직원 정보, `password_hash`, `customer_access_approved` 저장 |

- JWT는 60분간 유효하며, 만료 5분 이내의 인증 성공 요청에서 새 토큰을 발급한다.
- 인증은 서버 세션 저장소 없이 JWT로 유지하며, 보호 요청에서 직원의 활성 여부와 접근 승인 상태를 확인한다.
- 만료 토큰을 보낸 브라우저는 로그인 화면으로 이동하고, JSON 요청은 401 응답을 받는다.
- 로그인 실패 시 존재하지 않는 계정과 잘못된 비밀번호에 같은 안내를 표시한다.
- 로그아웃은 브라우저의 인증 쿠키를 삭제하는 방식으로 처리한다.
- 관리자 승인은 운영자가 직원과 가입 계정을 확인한 후 `python3 database.py --approve-customer-access 이메일` 명령으로 처리한다.

## 5. S3 고객 관리

```mermaid
flowchart LR
    Request["고객 목록 요청<br/>q · grade · region · page"] --> Access["직원 인증·승인"]
    Access --> Query["공통 조회 함수<br/>list_customer_page()"]
    Query --> Filter["숨김 제외 및 검색·필터"]
    Filter --> Count["COUNT · 전체 페이지 수"]
    Filter --> Page["LIMIT 20 · OFFSET"]
    Count --> View["고객 목록 템플릿"]
    Page --> View
```

`routers/customers.py`는 목록 요청과 등록·수정·상세·숨김 처리 요청을 담당한다. `customer_queries.py`는 고객 조회 공통 로직을 제공하며 대시보드의 고객 및 매출 집계에도 재사용된다.

| 구현 | 동작 |
| --- | --- |
| 목록과 페이지네이션 | 페이지당 최대 20명, DB의 LIMIT/OFFSET 적용 |
| 검색 | 이름·이메일 부분 일치, 유니코드 대소문자 정규화, 한글 이름 공백 및 순서 처리 |
| 필터 | 고객 등급과 주소에서 추출한 지역을 조건으로 조회 |
| 검색 조건 유지 | URL 쿼리 파라미터와 페이지 이동 링크에 조건 유지 |
| 등록·수정 | 입력 검증 및 이메일 중복 검사, 등록 결과와 상세 화면 반영 |
| 숨김 삭제 | `customers` 데이터는 보존하고 `hidden_customers`에 고객 ID를 기록 |
| 주문 이력 | 고객 상세 화면에서 해당 고객의 주문 및 상품 정보를 조회 |

숨김 고객 제외는 `customer_is_visible()` 및 `visible_customers()`에서 관리한다. 전체 고객 수와 페이지 데이터는 같은 읽기 트랜잭션에서 조회해 동시 변경 상황에서도 일관성을 유지한다.

## 6. S4 대시보드 및 AI

### 매출 대시보드

`routers/dashboard.py`에서 고객 수, 주문 수, 총 매출 및 평균 주문 금액을 DB 집계 쿼리로 계산한다. 매출은 주문 수량과 주문 당시 단가의 곱을 사용하며 숨김 고객과 취소 주문을 제외한다. 전체 지표와 최근 12개월 월별 매출을 구분하여 표시한다.

최근 12개월 데이터는 재귀 CTE와 월별 GROUP BY를 활용하고 매출이 없는 월은 0원으로 채운다. 결과는 `templates/dashboard.html`의 차트 및 표에 전달된다.

### Export

`monthly_revenue_query()`를 차트와 다운로드가 공유한다. `report_exports.py`에서 조회 결과를 파일 형식으로 변환한다.

| 형식 | 구현 |
| --- | --- |
| CSV | UTF-8 BOM 인코딩 |
| Excel | openpyxl, 숫자 셀과 합계 행 |
| PDF | ReportLab, A4 가로, 나눔고딕 한글 폰트 임베드 |

최대 10,000행 제한을 적용하며 파일명은 `report_YYYY-MM.확장자` 형식이다.

### 자연어 SQL

```mermaid
flowchart TD
    Q["사용자 질문"] --> Schema["실제 SQLite 스키마 조회"]
    Schema --> LLM["OpenAI Chat Completions<br/>JSON 응답 요청"]
    LLM --> Parse["JSON 파싱"]
    Parse --> Available{"실행할 SQL이 있는가?"}
    Available -->|없음| Alternative["한국어로 답변 가능한 대안 표시"]
    Available -->|있음| Check["SELECT 정규화·문장 검사"]
    Check --> Explain["EXPLAIN QUERY PLAN<br/>테이블·칼럼 검증"]
    Explain --> Execute["읽기 전용 SQLite 조회"]
    Execute --> Output["설명 · 생성 SQL · 조회 결과"]
    Check -->|검증 실패| Error["오류 응답"]
    Explain -->|검증 실패| Error
```

`dashboard_questions.py`가 전체 흐름을 담당한다. 모델에 전달하는 스키마는 DB에서 런타임에 조회한다. SQLite authorizer와 읽기 전용 연결로 데이터 변경 구문 및 비밀번호 해시 조회를 차단하며, 조회 전 스키마 검증과 결과 최대 200행 제한을 적용한다.

스키마에서 확인할 수 없는 개념은 대안을 안내한다. 예를 들어 탈퇴 기록이 없는 경우 숨김 고객 수를 보여줄지 질문한다.

### AI Insight

```mermaid
flowchart LR
    Metrics["이미 계산된 대시보드 집계값"] --> Snapshot["서명된 집계 스냅샷"]
    Snapshot --> Browser["대시보드 HTML"]
    Browser -->|"Insight 요청"| Verify["스냅샷 및 로그인 세션 검증"]
    Verify --> LLM["OpenAI 행동 제안 선택"]
    LLM --> Summary["서버에서 집계 수치 사용<br/>한국어 요약 완성"]
    Summary --> Card["AI Insight 카드 표시"]
    LLM -->|"실패"| Hide["카드 숨김"]
```

`dashboard_insights.py`는 기존 집계값을 재사용하며 Insight 생성을 위한 추가 DB 집계를 실행하지 않는다. OpenAI가 허용된 행동 제안의 ID를 선택하면 서버가 실제 입력 수치로 요약문을 만든다. 현재 집계에는 전주 대비 변화와 상위 고객 매출 비중이 포함되지 않으며, 해당 수치는 임의로 생성하지 않는다.

## 7. 데이터 구조

```mermaid
erDiagram
    customers ||--o{ orders : 주문
    product ||--o{ orders : 상품
    employees ||--o{ orders : 담당
    customers ||--o| hidden_customers : 숨김

    customers {
        integer customer_id PK
        text customer_name
        text email UK
        text grade
        text created_at
    }
    employees {
        integer employee_id PK
        text email UK
        text password_hash
        boolean customer_access_approved
        integer is_active
    }
    product {
        integer product_id PK
        text product_name
        integer unit_price
    }
    orders {
        integer order_id PK
        integer customer_id FK
        integer product_id FK
        integer employee_id FK
        integer quantity
        integer unit_price_at_order
        text status
        text ordered_at
    }
    hidden_customers {
        integer customer_id PK, FK
    }
```

관계와 핵심 칼럼을 나타낸 구조이며 전체 스키마 정의는 [models.py](models.py)에 있다.

기존 `customer.db`를 재사용하고 테이블과 기존 데이터는 보존한다. S2에서 직원 비밀번호 해시용 nullable 칼럼을 추가했고, S3에서 고객 관리 접근 승인용 nullable 칼럼과 숨김 고객 테이블을 추가했다. 숨김 처리 후에도 기존 고객과 주문 데이터를 유지한다.

## 8. S5 테스트 및 릴리스

### 테스트 피라미드

| 테스트 층 | 폴더 | 테스트 수 | 검증 범위 |
| --- | --- | ---: | --- |
| Unit | `tests/unit` | 73 | 검색 정규화, 페이지 수, 주문 금액, JWT, AI 응답 파싱 등 함수 단위 |
| Integration | `tests/integration` | 24 | 실제 SQLite 쿼리·스키마 검증, 마이그레이션, 브라우저 시나리오 |
| API | `tests/api` | 42 | FastAPI HTTP 요청과 응답, 인증, 고객 관리, 매출 지표, Export |

Unit 테스트는 개별 함수의 다양한 조건을 검증한다. Integration 테스트는 실제 DB 및 서비스 구성 요소 간 연동을 확인하며, API 테스트는 인증과 요청·응답 처리까지 확인한다.

Regression은 기존 테스트에 `@pytest.mark.regression`을 지정해 와일드카드, JWT 만료·갱신, 자연어 SQL 환각 차단 등의 기능을 검증한다. Chrome E2E 테스트는 로그인 → 고객 등록 → 검색 → 로그아웃의 핵심 시나리오 한 건을 Integration 테스트에 포함한다.

릴리스 시점 검증 결과는 다음과 같다.

- 전체 테스트 139개 통과
- Regression 31개 통과
- Python 줄 커버리지 95.27%, 기준 80% 달성

```sh
python3 -m pytest -q --cov --cov-report=term-missing
```

### 릴리스 흐름

```mermaid
flowchart LR
    Develop["작업 브랜치에서 개발·커밋"] --> Test["전체 테스트·커버리지 확인"]
    Test --> PR["Pull Request"]
    PR --> Main["main 병합"]
    Main --> Tag["v1.0.0 주석 태그"]
    Tag --> Release["GitHub Release"]
```

이후 버전은 SemVer를 따른다. 호환성을 깨는 변경은 MAJOR, 호환되는 기능 추가는 MINOR, 호환되는 버그 수정은 PATCH를 올린다.

## 9. 파일 및 진입 경로

주요 파일 구조는 다음과 같다.

```text
customer-manager/
├── main.py                     # FastAPI 실행 진입점, 홈 및 health
├── database.py                 # DB 연결, 초기화, 직원 승인
├── models.py                   # SQLAlchemy 모델
├── routers/
│   ├── auth.py                  # S2 직원 인증과 접근 승인
│   ├── customers.py             # S3 고객 관리
│   └── dashboard.py             # S4 대시보드, Export, AI API
├── local_auth_key.py            # 로컬 JWT 서명 키
├── customer_queries.py          # 공통 고객 조회와 페이지네이션
├── report_exports.py            # CSV, Excel, PDF 생성
├── dashboard_questions.py       # 자연어 SQL 생성, 검증, 조회
├── dashboard_insights.py        # AI Insight 생성
├── templates/                   # 공통 레이아웃 및 각 화면
├── assets/fonts/                # PDF 한글 폰트
├── tests/
│   ├── unit/
│   ├── integration/
│   └── api/
├── docs/adr/                    # 아키텍처 결정 기록
├── README.md                    # 설치, 실행, 사용 방법
├── CHANGELOG.md                 # 변경 이력
├── AGENT.md                     # 개발 규칙
├── ARCHITECTURE.md              # 아키텍처 설명
├── TODO.md                      # 작업 진행률
├── requirements.txt            # Python 의존성
├── pytest.ini                   # 테스트 마커
└── .coveragerc                  # 커버리지 기준
```

| HTTP 경로 | 기능 |
| --- | --- |
| GET `/`, `/health` | 메인 화면과 서비스 상태 확인 |
| GET·POST `/auth/signup`, `/auth/login` | 회원가입과 로그인 |
| POST `/auth/logout` | 로그아웃 |
| GET `/customers` | 고객 목록·검색·필터·페이지네이션 |
| GET·POST `/customers/new` | 고객 등록 |
| GET `/customers/{customer_id}` | 고객 상세와 주문 이력 |
| GET·POST `/customers/{customer_id}/edit` | 고객 수정 |
| POST `/customers/{customer_id}/hide` | 고객 숨김 삭제 |
| GET `/dashboard` | 매출 지표·차트 |
| GET `/dashboard/export/{file_format}` | CSV·XLSX·PDF 다운로드 |
| POST `/dashboard/ask` | 자연어 SQL 질문 |
| POST `/dashboard/insight` | 서명된 집계 스냅샷 기반 AI Insight |

로컬 실행 및 DB 준비는 [README.md](README.md), 개발·테스트 규칙은 [AGENT.md](AGENT.md), 릴리스 변경 이력은 [CHANGELOG.md](CHANGELOG.md)에서 확인할 수 있다.
