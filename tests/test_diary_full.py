import os
import subprocess
import sys
import uuid
from datetime import date, timedelta
from decimal import Decimal
import pytest
from fastapi.testclient import TestClient

from auth.database import Base as AuthBase, SessionLocal as AuthSessionLocal, engine as auth_engine
from auth.models import usr
from auth.security import createtokenaccess, hashpass
from diary.baseproducts import seedbase
from diary.calculation import calcbasesteps, calcbmr, calcdata, calcportion, calctotals, getgoal
from diary.database import Base as DiaryBase, SessionLocal as DiarySessionLocal, addcols, engine as diary_engine
from diary.main import app as diary_app
from diary.models import bio, fav, userprod
from diary.security import sync_limiter
from diary.services import prodserv
from diary.schemas import prodcreate

AuthBase.metadata.create_all(bind=auth_engine)
DiaryBase.metadata.create_all(bind=diary_engine)
addcols()
with DiarySessionLocal() as _db:
    seedbase(_db)

client = TestClient(diary_app)


def _create_user_headers(prefix: str = "u"):
    login = f"{prefix}_{uuid.uuid4().hex[:8]}"
    with AuthSessionLocal() as db:
        u = usr(login=login, email=f"{login}@example.com", password_hash=hashpass("Passw0rd1"))
        db.add(u)
        db.commit()
        db.refresh(u)
        uid = u.id
    return uid, {"Authorization": f"Bearer {createtokenaccess(uid)}"}


def _profile_payload(**overrides):
    data = {
        "gender": "m",
        "age": 28,
        "weight": 80.0,
        "height": 1.80,
        "activity_level": 3,
        "target_goal": 4,
        "target_steps": 0,
    }
    data.update(overrides)
    return data


def _product_payload(**overrides):
    data = {
        "name": f"Продукт {uuid.uuid4().hex[:6]}",
        "description": "Тестовое описание",
        "product_type": "meatfish",
        "calories": 200.0,
        "proteins": 20.0,
        "fats": 10.0,
        "carbs": 5.0,
    }
    data.update(overrides)
    return data


def test_diary_health_aliases():
    r1 = client.get("/health")
    r2 = client.get("/health/status")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json() == {"status": "ok", "service": "diary"}
    assert r2.json() == {"status": "ok", "service": "diary"}


def test_health_profile_crud_and_bounds():
    _, h = _create_user_headers("hp")

    assert client.get("/health/me", headers=h).status_code == 404

    r_create = client.post("/health/me", json=_profile_payload(target_steps=12345), headers=h)
    assert r_create.status_code == 201
    body = r_create.json()
    assert body["target_steps"] == 12345
    assert body["target_water"] == pytest.approx(80.0 * 0.033, rel=1e-2)
    assert body["min_target_calories"] < body["max_target_calories"]

    assert client.post("/health/me", json=_profile_payload(), headers=h).status_code == 409

    r_get = client.get("/health/me", headers=h)
    assert r_get.status_code == 200
    assert r_get.json()["id"] == body["id"]

    r_patch = client.patch("/health/me", json={"weight": 70.0, "target_goal": 1, "target_steps": 0}, headers=h)
    assert r_patch.status_code == 200
    patched = r_patch.json()
    assert patched["weight"] == 70.0
    assert patched["target_water"] == pytest.approx(70.0 * 0.033, rel=1e-2)
    assert patched["max_target_calories"] < body["max_target_calories"]
    assert patched["target_steps"] == calcbasesteps(3) + 2500

    assert client.delete("/health/me", headers=h).status_code == 204
    assert client.get("/health/me", headers=h).status_code == 404
    assert client.patch("/health/me", json={"weight": 75.0}, headers=h).status_code == 404
    assert client.delete("/health/me", headers=h).status_code == 404

    for bad in (
        {"age": 11},
        {"age": 126},
        {"weight": 0},
        {"weight": -10},
        {"weight": 401},
        {"height": 0},
        {"height": 2.6},
        {"gender": "x"},
        {"activity_level": 6},
        {"target_goal": 5},
    ):
        assert client.post("/health/me", json=_profile_payload(**bad), headers=h).status_code == 422


def test_calculation_bmr_tdee_macros_and_edge_cases():
    bmr_m = calcbmr(Decimal("80"), Decimal("1.80"), 30, "m")
    bmr_f = calcbmr(Decimal("60"), Decimal("1.65"), 30, "f")
    bmr_x = calcbmr(Decimal("70"), Decimal("1.70"), 30, "x")
    assert bmr_m == Decimal("1780.0")
    assert bmr_f == Decimal("1320.25")
    assert bmr_x == Decimal("1534.50")

    # Goal factors and unknown fallback
    for g in (1, 2, 3, 4, 99):
        res = calcdata(Decimal("80"), Decimal("1.80"), 25, "m", actlvl=3, tgoal=g)
        assert res["min_target_calories"] < res["max_target_calories"]
        assert res["target_water"] == Decimal("2.64")
        assert res["target_steps"] > 0
    assert getgoal(99).calcfactor == Decimal("1.00")

    # Very low weight / high protein triggers 50g carb floor and 200 kcal minimum spread
    low = calcdata(Decimal("40"), Decimal("1.40"), 60, "f", actlvl=1, tgoal=1)
    assert low["target_carbs"] >= Decimal("50.00")
    assert low["max_target_calories"] - low["min_target_calories"] >= Decimal("200.00")

    # Very high calorie target clamps spread to 500 kcal
    high = calcdata(Decimal("200"), Decimal("2.10"), 20, "m", actlvl=5, tgoal=2)
    assert high["max_target_calories"] - high["min_target_calories"] == Decimal("500.00")

    p = calcportion(grams=Decimal("250"), cals100=Decimal("100"), prots100=Decimal("10"), fats100=Decimal("4"), carbs100=Decimal("12"))
    assert p == {
        "calories": Decimal("250.00"),
        "proteins": Decimal("25.00"),
        "fats": Decimal("10.00"),
        "carbs": Decimal("30.00"),
    }

    class _Row:
        def __init__(self, calories, proteins, fats, carbs, water=None, product_type=None, quantity_grams=None):
            self.calories = calories
            self.proteins = proteins
            self.fats = fats
            self.carbs = carbs
            self.water = water
            self.product_type = product_type
            self.quantity_grams = quantity_grams

    totals = calctotals([
        _Row(Decimal("100"), Decimal("10"), Decimal("2"), Decimal("5"), water=Decimal("0")),
        _Row(Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), water=None, product_type="beverages", quantity_grams=Decimal("500")),
    ])
    assert totals["total_calories"] == Decimal("100.00")
    assert totals["total_water"] == Decimal("0.50")


def test_base_products_and_admin_sync():
    r = client.get("/products/base")
    assert r.status_code == 200
    items = r.json()
    assert len(items) >= 50
    names = [i["name"] for i in items]
    assert names == sorted(names)

    unique_name = f"SyncBase_{uuid.uuid4().hex[:6]}"
    payload = [{"name": unique_name, "product_type": "other", "calories": 123, "fats": 1, "proteins": 2, "carbs": 3}]

    assert client.post("/products/base/sync", json=payload).status_code in (403, 422)
    assert client.post("/products/base/sync", json=payload, headers={"X-Admin-Key": "wrong"}).status_code == 403
    r_sync = client.post("/products/base/sync", json=payload, headers={"X-Admin-Key": "tester"})
    assert r_sync.status_code == 200
    assert r_sync.json() == {"synchronized": 1}

    # Cleanup inserted base product
    with DiarySessionLocal() as db:
        from diary.models import baseprod
        row = db.query(baseprod).filter(baseprod.name == unique_name).first()
        if row:
            db.delete(row)
            db.commit()


def test_user_products_crud_and_idempotency():
    uid, h = _create_user_headers("prod")

    sql_name = "Курица'; DROP TABLE entries; --"
    r_create = client.post("/products/me", json=_product_payload(name=sql_name), headers=h)
    assert r_create.status_code == 201
    prod = r_create.json()
    assert prod["name"] == sql_name

    r_list = client.get("/products/me", headers=h)
    assert r_list.status_code == 200
    assert any(p["id"] == prod["id"] for p in r_list.json())

    r_patch = client.patch(f"/products/me/{prod['id']}", json={"calories": 250.0, "name": "Обновлённый"}, headers=h)
    assert r_patch.status_code == 200
    assert r_patch.json()["calories"] == 250.0
    assert r_patch.json()["name"] == "Обновлённый"

    # Favorite linked to user product must be removed when product is deleted
    r_fav = client.post("/favorites/me", json={"user_product_id": prod["id"]}, headers=h)
    assert r_fav.status_code == 201
    assert client.delete(f"/products/me/{prod['id']}", headers=h).status_code == 204
    assert client.get("/favorites/me", headers=h).json() == []

    # Service-level idempotency key deduplicates product creation
    with DiarySessionLocal() as db:
        p1 = prodserv.createpr(db, uid, prodcreate(**_product_payload(name="Idemp")), idempotency_key="k-1")
        p2 = prodserv.createpr(db, uid, prodcreate(**_product_payload(name="Idemp2")), idempotency_key="k-1")
        assert p1.id == p2.id


def test_favorites_add_duplicate_and_remove():
    _, h = _create_user_headers("fav")
    base_id = client.get("/products/base").json()[0]["id"]

    r1 = client.post("/favorites/me", json={"base_product_id": base_id}, headers=h)
    assert r1.status_code == 201
    fav_id = r1.json()["id"]

    # Duplicate add returns existing favorite idempotently
    r2 = client.post("/favorites/me", json={"base_product_id": base_id}, headers=h)
    assert r2.status_code == 201
    assert r2.json()["id"] == fav_id

    assert client.post("/favorites/me", json={}, headers=h).status_code == 422
    assert client.post("/favorites/me", json={"base_product_id": base_id, "user_product_id": 1}, headers=h).status_code == 422
    assert client.post("/favorites/me", json={"base_product_id": 999999}, headers=h).status_code == 404

    assert client.delete(f"/favorites/me/{fav_id}", headers=h).status_code == 204
    assert client.delete(f"/favorites/me/{fav_id}", headers=h).status_code == 404


def test_cross_user_isolation():
    _, h_a = _create_user_headers("iso_a")
    _, h_b = _create_user_headers("iso_b")

    prod_a = client.post("/products/me", json=_product_payload(name="UserAOnly"), headers=h_a).json()
    fav_a = client.post("/favorites/me", json={"user_product_id": prod_a["id"]}, headers=h_a).json()
    today_str = date.today().isoformat()
    entry_a = client.post(
        f"/sheets/me/{today_str}/entries",
        json={"user_product_id": prod_a["id"], "quantity_grams": 100},
        headers=h_a,
    ).json()

    # User B cannot access/edit/delete user A's product, favorite, sheet, or entry
    assert all(p["id"] != prod_a["id"] for p in client.get("/products/me", headers=h_b).json())
    assert client.patch(f"/products/me/{prod_a['id']}", json={"calories": 1}, headers=h_b).status_code == 404
    assert client.delete(f"/products/me/{prod_a['id']}", headers=h_b).status_code == 404

    assert client.post("/favorites/me", json={"user_product_id": prod_a["id"]}, headers=h_b).status_code == 404
    assert client.delete(f"/favorites/me/{fav_a['id']}", headers=h_b).status_code == 404

    assert client.post(
        f"/sheets/me/{today_str}/entries",
        json={"user_product_id": prod_a["id"], "quantity_grams": 100},
        headers=h_b,
    ).status_code == 404
    assert client.get(f"/sheets/me/{today_str}", headers=h_b).status_code == 404
    assert client.patch(f"/sheets/me/{today_str}", json={"weight": 60}, headers=h_b).status_code == 404
    assert client.delete(f"/sheets/me/{today_str}", headers=h_b).status_code == 404

    assert client.patch(f"/entries/me/{entry_a['id']}", json={"quantity_grams": 50}, headers=h_b).status_code == 404
    assert client.delete(f"/entries/me/{entry_a['id']}", headers=h_b).status_code == 404


def test_sheets_and_entries_totals_recalculation():
    _, h = _create_user_headers("sh")
    d1 = (date.today() - timedelta(days=1)).isoformat()
    d_future = (date.today() + timedelta(days=1)).isoformat()

    assert client.post("/sheets/me", json={"sheet_date": d_future, "weight": 80}, headers=h).status_code == 422
    assert client.post("/sheets/me", json={"sheet_date": "bad-date", "weight": 80}, headers=h).status_code == 422
    assert client.get("/sheets/me/bad-date", headers=h).status_code == 400

    r_sheet = client.post("/sheets/me", json={"sheet_date": d1, "weight": 82.5, "steps": 4000}, headers=h)
    assert r_sheet.status_code == 201
    assert client.post("/sheets/me", json={"sheet_date": d1, "weight": 82.0}, headers=h).status_code == 409

    r_upd = client.patch(f"/sheets/me/{d1}", json={"weight": 81.2, "steps": 9500}, headers=h)
    assert r_upd.status_code == 200
    assert r_upd.json()["weight"] == 81.2
    assert r_upd.json()["steps"] == 9500

    # Create custom product (200 kcal/100g) and add 150g entry -> 300 kcal
    prod = client.post("/products/me", json=_product_payload(calories=200, proteins=20, fats=10, carbs=5), headers=h).json()
    e1 = client.post(f"/sheets/me/{d1}/entries", json={"user_product_id": prod["id"], "quantity_grams": 150}, headers=h)
    assert e1.status_code == 201
    assert e1.json()["calories"] == 300.0
    e1_id = e1.json()["id"]

    # Beverage with explicit water and no calories allowed
    e_water = client.post(
        f"/sheets/me/{d1}/entries",
        json={"title": "Вода", "product_type": "beverages", "water": 0.75},
        headers=h,
    )
    assert e_water.status_code == 201
    assert e_water.json()["water"] == 0.75
    e_water_id = e_water.json()["id"]

    # Entry validation errors
    assert client.post(f"/sheets/me/{d1}/entries", json={"base_product_id": 1, "user_product_id": prod["id"], "quantity_grams": 100}, headers=h).status_code == 422
    assert client.post(f"/sheets/me/{d1}/entries", json={"user_product_id": prod["id"]}, headers=h).status_code == 422
    assert client.post(f"/sheets/me/{d1}/entries", json={"title": "Без ккал"}, headers=h).status_code == 422
    assert client.post(f"/sheets/me/{d1}/entries", json={"title": "Вода", "product_type": "beverages", "water": -1}, headers=h).status_code == 422

    sheet = client.get(f"/sheets/me/{d1}", headers=h).json()
    assert sheet["total_calories"] == 300.0
    assert sheet["total_water"] == 0.75

    # Update product entry quantity to 200g -> 400 kcal
    r_e1_upd = client.patch(f"/entries/me/{e1_id}", json={"quantity_grams": 200}, headers=h)
    assert r_e1_upd.status_code == 200
    assert r_e1_upd.json()["calories"] == 400.0
    assert client.get(f"/sheets/me/{d1}", headers=h).json()["total_calories"] == 400.0

    # Delete entries recalculates sheet totals back to 0
    assert client.delete(f"/entries/me/{e1_id}", headers=h).status_code == 204
    assert client.delete(f"/entries/me/{e_water_id}", headers=h).status_code == 204
    sheet_after = client.get(f"/sheets/me/{d1}", headers=h).json()
    assert sheet_after["total_calories"] == 0.0
    assert sheet_after["total_water"] == 0.0

    # Delete sheet
    assert client.delete(f"/sheets/me/{d1}", headers=h).status_code == 204
    assert client.get(f"/sheets/me/{d1}", headers=h).status_code == 404


def test_dynamics_validation_and_advice_branches():
    _, h = _create_user_headers("adv")

    # Advice without health profile
    r_noprof = client.get("/advice", headers=h)
    assert r_noprof.status_code == 200
    assert r_noprof.json()["calories_target"] is None
    assert any(i["tag"] == "Профиль" for i in r_noprof.json()["recommendations"])

    # Invalid dynamics dates return 400 instead of 500
    assert client.get("/sheets/me/dynamics?start_date=not-a-date", headers=h).status_code == 400
    assert client.get("/sheets/me/dynamics?start_date=2026-05-10&end_date=2026-05-01", headers=h).status_code == 400

    today_str = date.today().isoformat()
    client.post("/health/me", json=_profile_payload(weight=80.0, target_goal=4), headers=h)
    client.post(f"/sheets/me/{today_str}/entries", json={"title": "Обед", "calories": 5000, "proteins": 10}, headers=h)

    r_adv = client.get(f"/advice?target_date={today_str}", headers=h)
    assert r_adv.status_code == 200
    titles = " ".join(i["title"] for i in r_adv.json()["recommendations"])
    assert "превышен" in titles
    assert "белка" in titles

    r_dyn = client.get(f"/sheets/me/dynamics?start_date={today_str}&end_date={today_str}", headers=h)
    assert r_dyn.status_code == 200
    assert r_dyn.json()["days_count"] == 1
    assert r_dyn.json()["average_calories"] == 5000.0


def test_sync_round_trip_and_rate_limiter(reset_limiters):
    _, h = _create_user_headers("sync")
    base_id = client.get("/products/base").json()[0]["id"]
    today_str = date.today().isoformat()

    # Partial health on new profile must return 400, not 500
    r_partial = client.post("/sync/me", json={"health": {"weight": 75.0}}, headers=h)
    assert r_partial.status_code == 400

    payload = {
        "health": _profile_payload(weight=78.0, target_steps=9500),
        "products": [_product_payload(name="СинкПродукт", calories=150, proteins=12, fats=4, carbs=15)],
        "favorites": [{"base_product_id": base_id}],
        "sheets": [{"sheet_date": today_str, "weight": 78.0, "steps": 6000}],
        "entries": [{"title": "Завтрак", "calories": 400, "proteins": 20, "fats": 10, "carbs": 50, "entry_date": today_str}],
    }
    r_sync = client.post("/sync/me", json=payload, headers=h)
    assert r_sync.status_code == 200
    assert r_sync.json() == {"status": "synchronized"}

    r_get = client.get("/sync/me", headers=h)
    assert r_get.status_code == 200
    data = r_get.json()
    assert data["health"]["weight"] == 78.0
    assert data["health"]["target_steps"] == 9500
    assert any(p["name"] == "СинкПродукт" for p in data["products"])
    assert any(f.get("base_product_id") == base_id for f in data["favorites"])
    assert any(s["sheet_date"] == today_str and s["total_calories"] == 400.0 for s in data["sheets"])

    # Sync rate limiter triggers 429
    for _ in range(sync_limiter.limit):
        client.post("/sync/me", json={}, headers=h)
    assert client.post("/sync/me", json={}, headers=h).status_code == 429


def test_run_backend_check_exit_codes(tmp_path):
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    script = os.path.join(backend_dir, "run_backend.py")

    ok_db = str(tmp_path / "ok.db").replace("\\", "/")
    env_ok = os.environ.copy()
    env_ok["DATABASE_URL"] = f"sqlite:///{ok_db}"
    res_ok = subprocess.run([sys.executable, script, "--check"], env=env_ok, capture_output=True, text=True)
    assert res_ok.returncode == 0, res_ok.stderr

    env_bad = os.environ.copy()
    env_bad["DATABASE_URL"] = "sqlite:////nonexistent_dir_xyz/fail.db"
    res_bad = subprocess.run([sys.executable, script, "--check"], env=env_bad, capture_output=True, text=True)
    assert res_bad.returncode != 0
