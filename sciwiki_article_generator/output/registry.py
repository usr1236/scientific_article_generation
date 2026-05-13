"""
Registry and diff tracker.

Persists a hash of every published article. On re-run, articles whose
rendered text is unchanged are skipped.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def load_registry(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("registry unreadable (%s); starting fresh", e)
        return {}


def save_registry(path: Path, registry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(registry, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def should_publish(
    qid: str,
    article_text: str,
    registry: dict[str, Any],
    update_mode: str,
) -> bool:
    """Return True if the article should be re-published."""
    if update_mode == "force":
        return True
    prev = registry.get(qid)
    new_hash = sha256_text(article_text)
    return prev is None or prev.get("render_hash") != new_hash


def update_registry(
    qid: str,
    title: str,
    domain: str,
    article_text: str,
    registry: dict[str, Any],
) -> None:
    registry[qid] = {
        "title":      title,
        "domain":     domain,
        "render_hash": sha256_text(article_text),
        "updated_at":  datetime.now(timezone.utc).isoformat(),
    }
