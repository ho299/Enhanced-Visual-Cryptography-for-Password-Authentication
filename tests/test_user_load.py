import os
import sys
import json
import time
import shutil
import random
import tempfile
import statistics
import importlib.util

from pathlib import Path


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = next(p for p in Path(__file__).resolve().parents if (p / "app.py").exists())
APP_FILE = BASE_DIR / "app.py"

RANDOM_SEED = 42
CHOICE_WORD = "deneb"

MODES = ["paper_1994", "paper_2025"]

SCALES = [10, 50, 100, 200]
AUTH_SAMPLES = 5


# ============================================================
# ISOLATED APPLICATION
# ============================================================

def load_application():

    temp = tempfile.TemporaryDirectory()
    temp_path = Path(temp.name)

    shutil.copy2(APP_FILE, temp_path / "app.py")

    spec = importlib.util.spec_from_file_location(
        "benchmark_test_app",
        temp_path / "app.py"
    )

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    module.app.config["TESTING"] = True

    return module, temp


class Timed:
    """
    Wraps the app's connection/cursor to time database writes and
    to load only the requesting user instead of the whole table.
    """

    def __init__(self, target, state):
        self._target = target
        self._state = state

    def __getattr__(self, name):
        return getattr(self._target, name)

    def cursor(self):
        return Timed(self._target.cursor(), self._state)

    def execute(self, sql, params=()):

        if sql.strip().upper() == "SELECT * FROM USERS" and self._state["uid"] is not None:
            sql = "SELECT * FROM users WHERE user_id = ?"
            params = (self._state["uid"],)
            self._state["rewrites"] += 1

        start = time.perf_counter()
        self._target.execute(sql, params)

        if not sql.lstrip().upper().startswith("SELECT"):
            self._state["db"] += time.perf_counter() - start

        return self

    def commit(self):

        start = time.perf_counter()
        self._target.commit()
        self._state["db"] += time.perf_counter() - start


# ============================================================
# THIN API HELPERS
# ============================================================

def call(client, state, path, payload):

    state["uid"] = payload["user_id"]
    state["db"] = 0.0

    start = time.perf_counter()
    response = client.post(path, json=payload)
    elapsed = (time.perf_counter() - start) * 1000

    return response, elapsed, state["db"] * 1000


def register(client, state, user_id):

    response, elapsed, db_ms = call(client, state, "/register", {
        "name": "Benchmark User",
        "email": f"bench_{user_id}@example.test",
        "user_id": user_id,
        "choice_word": CHOICE_WORD
    })

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    return elapsed, db_ms, len(response.data)


def authenticate(client, state, real_conn, user_id):

    response, challenge_ms, _ = call(
        client, state, "/auth/challenge", {"user_id": user_id}
    )

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    cursor = real_conn.cursor()
    cursor.execute(
        "SELECT expected_patterns FROM users WHERE user_id = ?", (user_id,)
    )
    answer = json.loads(cursor.fetchone()[0])

    response, verify_ms, _ = call(client, state, "/auth/verify", {
        "user_id": user_id,
        "selected_indices": answer
    })

    if response.status_code != 200:
        raise RuntimeError("Verification failed for a correct answer")

    return challenge_ms, verify_ms


# ============================================================
# EXPERIMENT
# ============================================================

def run_mode(mode):

    module, temp = load_application()

    try:

        state = {"db": 0.0, "uid": None, "rewrites": 0}

        real_conn = module.conn
        module.conn = Timed(real_conn, state)
        module.sqliteHandler = Timed(module.sqliteHandler, state)

        client = module.app.test_client()
        client.post("/mode", json={"mode": mode})

        # warm-up, then reset the database
        register(client, state, 1)
        authenticate(client, state, real_conn, 1)

        if state["rewrites"] == 0:
            raise RuntimeError("Single-user load rewrite did not apply")

        real_conn.execute("DELETE FROM users WHERE user_id = 1")
        real_conn.commit()
        real_conn.execute("VACUUM")

        ids = random.sample(range(800000000, 899999999), max(SCALES))

        reg_all, challenge_all, verify_all, rows = [], [], [], []
        done = 0

        for target in SCALES:

            batch = [register(client, state, u) for u in ids[done:target]]
            done = target
            reg_all += batch

            auth = [
                authenticate(client, state, real_conn, u)
                for u in random.sample(ids[:target], AUTH_SAMPLES)
            ]
            challenge_all += [a[0] for a in auth]
            verify_all += [a[1] for a in auth]

            rows.append({
                "users": target,
                "register_ms": statistics.mean(b[0] for b in batch),
                "db_bytes": os.path.getsize(module.DB_PATH),
                "auth_ms": statistics.mean(a[0] + a[1] for a in auth),
            })

        cursor = real_conn.cursor()
        cursor.execute("SELECT SUM(LENGTH(server_shares)) FROM users")
        share_bytes = cursor.fetchone()[0]

        return {
            "register_ms": statistics.mean(r[0] for r in reg_all),
            "db_save_ms": statistics.mean(r[1] for r in reg_all),
            "challenge_ms": statistics.mean(challenge_all),
            "verify_ms": statistics.mean(verify_all),
            "share_bytes": share_bytes / done,
            "db_bytes_per_user": rows[-1]["db_bytes"] / done,
            "client_bytes": statistics.mean(r[2] for r in reg_all),
            "rows": rows,
        }

    finally:

        real_conn.close()
        temp.cleanup()


# ============================================================
# OUTPUT
# ============================================================

def fmt_bytes(n):

    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.2f} {unit}"
        n /= 1024


def print_table(title, headers, rows):

    print("\n" + title)

    widths = [max(len(str(r[i])) for r in [headers] + rows) for i in range(len(headers))]

    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("  ".join("-" * w for w in widths))

    for r in rows:
        print("  ".join(str(c).ljust(w) for c, w in zip(r, widths)))


def ratio(a, b):
    return f"{b / a:.2f}x"


def run():

    random.seed(RANDOM_SEED)

    results = {}

    for mode in MODES:
        print(f"Running {mode}...", flush=True)
        results[mode] = run_mode(mode)

    a, b = results["paper_1994"], results["paper_2025"]

    metrics = [
        ("Register: generate + save (ms)", "register_ms", lambda v: f"{v:.1f}"),
        ("  DB save only (ms)", "db_save_ms", lambda v: f"{v:.2f}"),
        ("Challenge (ms)", "challenge_ms", lambda v: f"{v:.1f}"),
        ("Verify (ms)", "verify_ms", lambda v: f"{v:.1f}"),
        ("Server storage per user", "share_bytes", fmt_bytes),
        ("DB file per user", "db_bytes_per_user", fmt_bytes),
        ("Client payload at register", "client_bytes", fmt_bytes),
    ]

    print_table(
        "TABLE 1: 1994 vs 2025",
        ["Metric", "1994", "2025", "2025 / 1994"],
        [[label, fmt(a[k]), fmt(b[k]), ratio(a[k], b[k])] for label, k, fmt in metrics]
    )

    print_table(
        "TABLE 2: Scalability (users)",
        ["Users", "Register ms 1994", "Register ms 2025", "DB size 1994",
         "DB size 2025", "Auth ms 1994", "Auth ms 2025"],
        [
            [x["users"], f"{x['register_ms']:.1f}", f"{y['register_ms']:.1f}",
             fmt_bytes(x["db_bytes"]), fmt_bytes(y["db_bytes"]),
             f"{x['auth_ms']:.1f}", f"{y['auth_ms']:.1f}"]
            for x, y in zip(a["rows"], b["rows"])
        ]
    )


if __name__ == "__main__":
    run()