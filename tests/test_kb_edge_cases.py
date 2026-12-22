import hmac
import pytest
from fastapi.testclient import TestClient

from kb.database import engine as kb_engine, SessionLocal as KbSessionLocal
from kb.main import app as kb_app
from kb.models import Base as KbBase
from kb.security import _admin_limiter
from kb.seed_kb import seedkb

KbBase.metadata.create_all(bind=kb_engine)
with KbSessionLocal() as _db:
    seedkb(_db)

client = TestClient(kb_app)


def test_kb_health_alias():
    r1 = client.get("/health")
    r2 = client.get("/health/status")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json() == {"status": "ok", "service": "kb"}
    assert r2.json() == {"status": "ok", "service": "kb"}


@pytest.mark.parametrize(
    "query",
    [
        "page=0",
        "page=-1",
        "page_size=0",
        "page_size=101",
        "limit=0",
        "limit=1001",
        "offset=-1",
    ],
)
def test_kb_pagination_invalid_bounds(query):
    assert client.get(f"/kb?{query}").status_code == 422


def test_kb_pagination_beyond_last_page():
    r = client.get("/kb?page=9999&page_size=20")
    assert r.status_code == 200
    assert r.json() == []
    assert int(r.headers["X-Total-Count"]) >= 100
    assert r.headers["X-Has-Next"] == "false"
    assert r.headers["X-Has-Prev"] == "true"

    rp = client.get("/kb/paginated?page=9999&page_size=100")
    assert rp.status_code == 200
    body = rp.json()
    assert body["items"] == []
    assert body["has_next"] is False
    assert body["has_prev"] is True
    assert body["page_size"] == 100

    r_size_only = client.get("/kb?page_size=3")
    assert r_size_only.status_code == 200
    assert len(r_size_only.json()) == 3
    assert r_size_only.headers["X-Page"] == "1"


@pytest.mark.parametrize(
    "raw_q",
    [
        "   ",
        "%%%",
        "___",
        "\\",
        "' OR 1=1 --",
        "несуществующееслово12345",
    ],
)
def test_kb_search_edge_cases_and_wildcards(raw_q):
    r = client.get("/kb/search", params={"q": raw_q})
    assert r.status_code == 200
    assert r.json() == []
    assert r.headers["X-Total-Count"] == "0"


def test_kb_search_literal_percent_and_underscore():
    for ch in ("%", "_"):
        r = client.get("/kb/search", params={"q": ch})
        assert r.status_code == 200
        rows = r.json()
        assert len(rows) > 0
        for item in rows:
            blob = " ".join(
                str(item.get(k) or "") for k in ("question", "answer", "tags", "block")
            )
            assert ch in blob


def test_kb_search_many_words_and_missing_filters():
    many = " ".join([f"слово{i}" for i in range(30)])
    r = client.get("/kb/search", params={"q": many})
    assert r.status_code == 200
    assert r.json() == []

    assert client.get("/kb", params={"category": "no_such_cat"}).json() == []
    assert client.get("/kb", params={"block": "no_such_block"}).json() == []


def test_kb_admin_key_compare_digest_and_limiter(reset_limiters, monkeypatch):
    calls = []
    real_compare = hmac.compare_digest

    def _spy(a, b):
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr(hmac, "compare_digest", _spy)

    payload = {"question": "Проверка ключа?", "answer": "Ответ", "category": "general"}
    for bad_key in ("", "test", "tester ", "TESTER", "tester2"):
        r = client.post("/kb", json=payload, headers={"X-Admin-Key": bad_key})
        assert r.status_code == 403
    assert len(calls) == 5

    # Exceed admin limiter
    for _ in range(_admin_limiter.limit - len(calls)):
        client.post("/kb", json=payload, headers={"X-Admin-Key": "bad"})
    assert client.post("/kb", json=payload, headers={"X-Admin-Key": "bad"}).status_code == 429
