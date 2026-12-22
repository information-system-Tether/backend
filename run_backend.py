import os
import sys
import subprocess
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

backend_dir = os.path.dirname(os.path.abspath(__file__))
pyth_dir = os.path.join(backend_dir, "pyth")
db_path = os.path.join(backend_dir, "tether.db").replace("\\", "/")
database_url = os.environ.get("DATABASE_URL") or f"sqlite:///{db_path}"

env = os.environ.copy()
env["PYTHONIOENCODING"] = "utf-8"
env["DATABASE_URL"] = database_url
env["PYTHONPATH"] = pyth_dir

print("Бэкенд-сервер включается...")
print("БД (SQLite):", database_url)

init_steps = [
    ("auth", [sys.executable, os.path.join(pyth_dir, "auth", "testuser.py")]),
    ("diary", [sys.executable, os.path.join(pyth_dir, "diary", "init_db.py")]),
    ("kb", [sys.executable, os.path.join(pyth_dir, "kb", "init_db.py")]),
]

failed_steps = []
for name, cmd in init_steps:
    try:
        subprocess.run(cmd, env=env, check=True)
    except Exception as e:
        print(f"{name} init failed: {e}", file=sys.stderr)
        failed_steps.append(name)

if failed_steps:
    print(f"\nBackend initialization failed: {', '.join(failed_steps)}", file=sys.stderr)
    sys.exit(1)

if "--init-only" in sys.argv or "--check" in sys.argv:
    print("\nBackend initialization verified successfully.")
    sys.exit(0)

print("\nБэкенд ВКЛ:")
print("  - Auth Service       : http://localhost:8001  (Docs: http://localhost:8001/docs)")
print("  - Diary Service      : http://localhost:8002  (Docs: http://localhost:8002/docs)")
print("  - Knowledge Base (KB): http://localhost:8003  (Docs: http://localhost:8003/docs)")
print("  - Test User          : login 'tester', password 'tester'\n")

auth_proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "auth.main:app", "--host", "0.0.0.0", "--port", "8001"],
    env=env,
    cwd=pyth_dir
)

diary_proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "diary.main:app", "--host", "0.0.0.0", "--port", "8002"],
    env=env,
    cwd=pyth_dir
)

kb_proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "kb.main:app", "--host", "0.0.0.0", "--port", "8003"],
    env=env,
    cwd=pyth_dir
)

try:
    while True:
        time.sleep(1)
        if auth_proc.poll() is not None or diary_proc.poll() is not None or kb_proc.poll() is not None:
            break
except KeyboardInterrupt:
    print("\nStopping services...")
finally:
    auth_proc.terminate()
    diary_proc.terminate()
    kb_proc.terminate()
    print("Services stopped.")
