import os
import shutil
import sys
import tempfile
import pytest

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PYTH_DIR = os.path.join(BACKEND_DIR, "pyth")

if PYTH_DIR not in sys.path:
    sys.path.insert(0, PYTH_DIR)

_TEMP_DIR = tempfile.mkdtemp(prefix="tether_pytest_")
_TEMP_DB = os.path.join(_TEMP_DIR, "tether_test.db").replace("\\", "/")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_TEMP_DB}")


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TEMP_DIR, ignore_errors=True)


@pytest.fixture
def reset_limiters():
    from auth.routes import authlim, logoutlim
    from diary.security import admin_limiter, sync_limiter
    from kb.security import _admin_limiter as kb_admin_limiter

    limiters = (authlim, logoutlim, admin_limiter, sync_limiter, kb_admin_limiter)
    for lim in limiters:
        lim.history.clear()
    yield
    for lim in limiters:
        lim.history.clear()
