import json
import os
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
pyth_dir = os.path.join(backend_dir, "pyth")
if pyth_dir not in sys.path:
    sys.path.insert(0, pyth_dir)

from diary.baseproducts import DEFAULT_BASE_PRODUCTS_PATH, load_base_products
from kb.seed_kb import DEFAULT_KB_SEED_PATH, load_seed_articles


def test_default_json_seed_pools_valid():
    assert DEFAULT_KB_SEED_PATH.is_file()
    assert DEFAULT_BASE_PRODUCTS_PATH.is_file()

    articles = load_seed_articles()
    products = load_base_products()

    assert len(articles) == 113
    assert len(products) == 510


def test_custom_json_seed_override_and_validation(tmp_path: Path):
    kb_file = tmp_path / "kb.json"
    kb_file.write_text(
        json.dumps(
            [
                {
                    "question": "Тестовый вопрос по питанию",
                    "answer": "Тестовый развернутый ответ",
                    "category": "general",
                    "block": "Тестовый блок",
                    "tags": "тест",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded_kb = load_seed_articles(kb_file)
    assert len(loaded_kb) == 1
    assert loaded_kb[0]["question"] == "Тестовый вопрос по питанию"

    bad_kb = tmp_path / "bad_kb.json"
    bad_kb.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_seed_articles(bad_kb)

    bad_prod = tmp_path / "bad_prod.json"
    bad_prod.write_text(
        json.dumps([{"name": "Плохой продукт", "product_type": "invalid_cat", "calories": 100, "fats": 1, "proteins": 1, "carbs": 1}]),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        load_base_products(bad_prod)
