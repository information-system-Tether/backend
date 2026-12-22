from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional, Union

from sqlalchemy import select
from sqlalchemy.orm import Session

from diary.models import baseprod
from diary.schemas import prodcreate

DEFAULT_BASE_PRODUCTS_PATH = Path(__file__).resolve().parent / "data" / "base_products.json"


def load_base_products(path: Optional[Union[str, Path]] = None) -> tuple[dict[str, Any], ...]:
    """Load and validate default catalog products from a UTF-8 JSON array."""
    env_path = os.environ.get("DIARY_BASE_PRODUCTS_PATH")
    target = Path(path or env_path or DEFAULT_BASE_PRODUCTS_PATH)
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Base products JSON must be a list of product objects: {target}")
    return tuple(prodcreate.model_validate(item).model_dump() for item in raw)


baseprods: tuple[dict[str, Any], ...] = load_base_products()


def seedbase(db: Session, seed_path: Optional[Union[str, Path]] = None) -> None:
    """Seed or update base catalog products in the database from JSON."""
    products = (
        load_base_products(seed_path)
        if (seed_path is not None or os.environ.get("DIARY_BASE_PRODUCTS_PATH"))
        else baseprods
    )
    existing = {p.name: p for p in db.scalars(select(baseprod)).all()}
    for pr in products:
        ex = existing.get(pr["name"])
        if ex is None:
            db.add(baseprod(**pr))
        else:
            for k, v in pr.items():
                setattr(ex, k, v)
    db.commit()
