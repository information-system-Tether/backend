from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional, Union

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from kb.models import kbarticle
from kb.schemas import kbcreate

DEFAULT_KB_SEED_PATH = Path(__file__).resolve().parent / "data" / "seed_kb.json"


def load_seed_articles(path: Optional[Union[str, Path]] = None) -> tuple[dict[str, Any], ...]:
    """Load and validate knowledge base seed articles from a UTF-8 JSON array."""
    env_path = os.environ.get("KB_SEED_PATH")
    target = Path(path or env_path or DEFAULT_KB_SEED_PATH)
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"KB seed JSON must be a list of article objects: {target}")
    return tuple(kbcreate.model_validate(item).model_dump() for item in raw)


seed_articles: tuple[dict[str, Any], ...] = load_seed_articles()


def seedkb(db: Session, seed_path: Optional[Union[str, Path]] = None) -> None:
    """Seed or update knowledge base articles in the database from JSON."""
    bind = db.get_bind()
    insp = inspect(bind)
    if "kb_articles" in insp.get_table_names():
        columns = [c["name"] for c in insp.get_columns("kb_articles")]
        if "block" not in columns:
            db.execute(text("ALTER TABLE kb_articles ADD COLUMN block VARCHAR(128)"))
            db.commit()

    articles = (
        load_seed_articles(seed_path)
        if (seed_path is not None or os.environ.get("KB_SEED_PATH"))
        else seed_articles
    )

    added = 0
    updated = 0
    for a in articles:
        existing = db.scalar(select(kbarticle).where(kbarticle.question == a["question"]))
        if not existing:
            db.add(kbarticle(**a))
            added += 1
        else:
            changed = False
            for field in ("answer", "category", "block", "tags"):
                if getattr(existing, field, None) != a.get(field):
                    setattr(existing, field, a.get(field))
                    changed = True
            if changed:
                updated += 1
    db.commit()
    print(f"KB seeded: {added} new articles added, {updated} updated (total pool: {len(articles)}).")
