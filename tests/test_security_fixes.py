import os
import sys
from datetime import date, timedelta

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
db_path = os.path.join(backend_dir, "tether.db").replace("\\", "/")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{db_path}")

pyth_dir = os.path.join(backend_dir, "pyth")
if pyth_dir not in sys.path:
    sys.path.insert(0, pyth_dir)

from fastapi.testclient import TestClient

from auth.main import app as auth_app
from auth.models import Base as AuthBase, usr
from auth.security import createtokenaccess, hashpass
from auth.database import engine as auth_engine, SessionLocal as AuthSessionLocal
from diary.main import app as diary_app
from diary.models import Base as DiaryBase
from diary.database import engine as diary_engine, addcols
from kb.main import app as kb_app
from kb.models import Base as KbBase
from kb.database import engine as kb_engine


AuthBase.metadata.create_all(bind=auth_engine)
DiaryBase.metadata.create_all(bind=diary_engine)
KbBase.metadata.create_all(bind=kb_engine)
addcols()

auth_client = TestClient(auth_app)
diary_client = TestClient(diary_app)
kb_client = TestClient(kb_app)


def _get_or_create_user_id(login: str = "test_sec_user") -> int:
    with AuthSessionLocal() as db:
        u = db.query(usr).filter(usr.login == login).first()
        if not u:
            u = usr(login=login, email=f"{login}@example.com", password_hash=hashpass("Passw0rd1"))
            db.add(u)
            db.commit()
            db.refresh(u)
        return u.id


def test_revoked_token_rejected_by_diary_service():
    uid = _get_or_create_user_id()
    tok = createtokenaccess(uid)
    headers = {"Authorization": f"Bearer {tok}"}

    assert auth_client.get("/auth/me", headers=headers).status_code == 200
    assert diary_client.get("/sheets/me", headers=headers).status_code == 200

    logout_resp = auth_client.post("/auth/logout", headers=headers)
    assert logout_resp.status_code == 200

    # After logout, diary service must also reject the revoked token
    revoked_resp = diary_client.get("/sheets/me", headers=headers)
    assert revoked_resp.status_code == 401


def test_cors_blocks_unlisted_origin():
    for client in (auth_client, diary_client, kb_client):
        resp = client.options(
            "/health/status" if client is not auth_client else "/health",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert resp.headers.get("access-control-allow-origin") != "https://evil.example"


def test_future_date_entry_and_extreme_bounds_rejected():
    uid = _get_or_create_user_id()
    headers = {"Authorization": f"Bearer {createtokenaccess(uid)}"}
    tomorrow = (date.today() + timedelta(days=2)).isoformat()

    resp_future = diary_client.post(
        f"/sheets/me/{tomorrow}/entries",
        json={"title": "Тест", "quantity_grams": 100, "calories": 100},
        headers=headers,
    )
    assert resp_future.status_code == 400

    today_str = date.today().isoformat()
    resp_huge = diary_client.post(
        f"/sheets/me/{today_str}/entries",
        json={"title": "Тест", "quantity_grams": 999999, "calories": 100},
        headers=headers,
    )
    assert resp_huge.status_code == 422

    too_many_products = [
        {"name": f"P{i}", "product_type": "other", "calories": 100, "fats": 1, "proteins": 1, "carbs": 1}
        for i in range(205)
    ]
    resp_sync = diary_client.post("/sync/me", json={"products": too_many_products}, headers=headers)
    assert resp_sync.status_code == 422


def test_kb_search_escapes_like_wildcards():
    resp = kb_client.get("/kb/search?q=%25%25%25")
    assert resp.status_code == 200
    assert resp.json() == []
