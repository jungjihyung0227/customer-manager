import os
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

KEY_PATH = Path(__file__).resolve().with_name(".jwt-secret")


def load_or_create_key(path: Path) -> str:
    if not path.exists():
        # 권한이 제한된 임시 파일에 기록한 뒤 완성된 키를 공개한다.
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent) as key_file:
            key_file.write(secrets.token_urlsafe(32))
            key_file.flush()
            try:
                os.link(key_file.name, path)
            except FileExistsError:
                pass
    return path.read_text(encoding="utf-8").strip()
