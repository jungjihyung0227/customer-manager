# Customer Manager 개발 규칙

## 실행

프로젝트 루트에서 다음 명령을 실행한다. 가상환경 없이 로컬 Python의 사용자 영역에 설치하며, 프로젝트 의존성은 `requirements.txt`로 관리한다.

```sh
python3 -m pip install --user -r requirements.txt
python3 -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Homebrew Python에서 `externally-managed-environment` 오류가 발생하면 설치 명령에 `--break-system-packages` 옵션을 추가한다. `--user` 옵션은 유지한다.

서버는 시작 시 `database.py`의 `init_db()`를 호출해 누락된 테이블을 생성한다.

## 테스트

프로젝트 루트에서 홈 API의 상태 코드와 응답 본문을 자동으로 검증한다.

```sh
python3 -m pytest -q
```

서버를 실행한 상태에서 별도 터미널에서 다음 명령을 실행한다.

```sh
curl --fail --silent --show-error --include http://127.0.0.1:8000/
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
