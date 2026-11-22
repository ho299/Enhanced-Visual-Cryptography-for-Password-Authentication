
import sys
import json
import time
import shutil
import random
import tempfile
import importlib.util

from pathlib import Path


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parents[2]
APP_FILE = BASE_DIR / "app.py"
DB_FILE = BASE_DIR / "backend" / "db" / "users.db"

RANDOM_SEED = 42
CHOICE_WORD = "deneb"

TRIALS_PER_STRATEGY = 10000

MODES = ["paper_1994", "paper_2025"]


# ============================================================
# ISOLATED APPLICATION
# ============================================================

def load_application():

    temp = tempfile.TemporaryDirectory()
    temp_path = Path(temp.name)

    shutil.copy2(APP_FILE, temp_path / "app.py")

    db_dir = temp_path / "backend" / "db"
    db_dir.mkdir(parents=True, exist_ok=True)

    spec = importlib.util.spec_from_file_location(
        "brute_force_test_app",
        temp_path / "app.py"
    )

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    module.app.config["TESTING"] = True

    return module, temp


# ============================================================
# THIN API HELPERS
# ============================================================

def switch_mode(client, mode):

    response = client.post("/mode", json={"mode": mode})

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    return response.get_json()["mode"]


def register_account(client, user_id):

    response = client.post(
        "/register",
        json={
            "name": "Brute Force Research",
            "email": f"brute_{user_id}@example.test",
            "user_id": user_id,
            "choice_word": CHOICE_WORD
        }
    )

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    return response.get_json()


def fetch_challenge(client, user_id):
    """
    Returns only the shape of the challenge:
    the number of images in each round.

    Image contents are never inspected.
    """

    response = client.post(
        "/auth/challenge",
        json={"user_id": user_id}
    )

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    rounds = response.get_json()["rounds"]

    return [len(round_) for round_ in rounds]


def submit_guess(client, user_id, selected_indices):

    response = client.post(
        "/auth/verify",
        json={
            "user_id": user_id,
            "selected_indices": selected_indices
        }
    )

    return response.get_json()["status"] == "success"


# ============================================================
# GUESSING STRATEGIES
# ============================================================

def strategy_select_nothing(round_sizes):

    return [[] for _ in round_sizes]


def strategy_select_everything(round_sizes):

    return [
        list(range(n))
        for n in round_sizes
    ]


def make_strategy_uniform(p):
    """
    Guess each image independently as golden
    with probability p.
    """

    def strategy(round_sizes):

        return [
            [
                i for i in range(n)
                if random.random() < p
            ]
            for n in round_sizes
        ]

    strategy.__name__ = f"uniform_guess_p{p}"

    return strategy


STRATEGIES = {
    "select_nothing": strategy_select_nothing,
    "select_everything": strategy_select_everything,
    "uniform_50_50": make_strategy_uniform(0.5),
}


# ============================================================
# EXPERIMENT RUNNER
# ============================================================

def run_strategy(client, user_id, strategy_fn, trials):

    successes = 0
    started = time.time()

    for _ in range(trials):

        round_sizes = fetch_challenge(client, user_id)

        guess = strategy_fn(round_sizes)

        if submit_guess(client, user_id, guess):
            successes += 1

    elapsed = time.time() - started

    return {
        "trials": trials,
        "successes": successes,
        "success_rate": successes / trials,
        "seconds": round(elapsed, 2),
    }


# ============================================================
# RUN
# ============================================================

def run():

    rng = random.Random(RANDOM_SEED)

    for mode in MODES:

        print("\n" + "=" * 70)
        print(f"MODE: {mode}")
        print("=" * 70)

        module, temp = load_application()

        try:

            client = module.app.test_client()

            switch_mode(client, mode)

            user_id = rng.randint(800000000, 899999999)

            register_account(client, user_id)

            for name, strategy_fn in STRATEGIES.items():

                result = run_strategy(
                    client,
                    user_id,
                    strategy_fn,
                    TRIALS_PER_STRATEGY
                )

                print(f"\nStrategy: {name}")

                print(json.dumps(result, indent=4))

        finally:

            module.conn.close()
            temp.cleanup()


if __name__ == "__main__":
    run()
