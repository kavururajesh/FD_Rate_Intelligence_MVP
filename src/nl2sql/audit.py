"""One line per question: who, what was asked, what ran, how it ended. Never stores rows or secrets."""

import json
import threading
import time
from pathlib import Path

from src.config import settings as S

_LOCK = threading.Lock()


def record(**event) -> None:
    path = Path(S.NL2SQL_AUDIT_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    event = dict(at=time.strftime("%Y-%m-%d %H:%M:%S"), **{k: (str(v)[:600] if isinstance(v, str) else v) for k, v in event.items()})
    with _LOCK, path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
