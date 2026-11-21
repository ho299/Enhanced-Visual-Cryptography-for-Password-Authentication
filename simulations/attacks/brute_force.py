
import sys
import json
import time
import shutil
import random
import tempfile
import importlib.util

from pathlib import Path
from collections import Counter

import numpy as np


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parents[2]
APP_FILE = BASE_DIR / "app.py"
DB_FILE = BASE_DIR / "backend" / "db" / "users.db"

NUM_TRIALS = 1000000
RANDOM_SEED = 42

USER_ID = str(random.Random(RANDOM_SEED).randint(
    800000000, 899999999
))

CHOICE_WORD = "deneb"


# ============================================================
# ISOLATED APPLICATION
# ============================================================

def load_application():

    temp = tempfile.TemporaryDirectory()
    temp_path = Path(temp.name)

    shutil.copy2(APP_FILE, temp_path / "app.py")

    db_dir = temp_path / "backend" / "db"
    db_dir.mkdir(parents=True, exist_ok=True)

    if DB_FILE.exists():
        shutil.copy2(DB_FILE, db_dir / "users.db")

    spec = importlib.util.spec_from_file_location(
        "random_guess_test_app",
        temp_path / "app.py"
    )

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    module.app.config["TESTING"] = True

    return module, temp


# ============================================================
# REGISTER TEST ACCOUNT
# ============================================================

def register_account(client):

    response = client.post(
        "/register",
        json={
            "name": "Random Guess Research",
            "email": f"random_{USER_ID}@example.test",
            "user_id": USER_ID,
            "choice_word": CHOICE_WORD
        }
    )

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    return response.get_json()


# ============================================================
# CONTROLLED RANDOM-SELECTION EXPERIMENT
# ============================================================


def random_selection_experiment(expected_rounds, trials=1000, seed=42):

    rng = random.Random(seed)

    successes = 0
    failures = 0

    guess_sizes = []

    for _ in range(trials):

        guessed_rounds = []

        for _round in expected_rounds:

            # Randomly choose the number of images (0-16).
            number_to_select = rng.randint(0, 16)

            # Select that many distinct images.
            selection = sorted(
                rng.sample(range(16), number_to_select)
            )

            guessed_rounds.append(selection)
            guess_sizes.append(number_to_select)

        # Match the application's exact set-comparison rule.
        match = (
            len(guessed_rounds) == len(expected_rounds)
            and all(
                set(guess) == set(expected)
                for guess, expected in zip(
                    guessed_rounds, expected_rounds
                )
            )
        )

        if match:
            successes += 1
        else:
            failures += 1

    return {
        "attack": "Random subset selection",
        "trials": trials,
        "successes": successes,
        "failures": failures,
        "success_rate_percent": round(
            successes / trials * 100, 4
        ),
        "failure_rate_percent": round(
            failures / trials * 100, 4
        ),
        "average_images_selected": round(
            sum(guess_sizes) / len(guess_sizes), 2
        )
    }



# ============================================================
# ACTUAL ENDPOINT CHALLENGE GENERATION
# ============================================================

def get_actual_challenge(client):

    response = client.post(
        "/auth/challenge",
        json={"user_id": USER_ID}
    )

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    data = response.get_json()

    # Research-only oracle: read the expected pattern from
    # the isolated test database, not from attacker-visible data.
    cursor = client.application.config.get(
        "RESEARCH_CURSOR"
    )

    if cursor is None:
        raise RuntimeError("Research cursor unavailable")

    cursor.execute(
        "SELECT expected_patterns FROM users WHERE user_id = ?",
        (USER_ID,)
    )

    row = cursor.fetchone()

    if not row:
        raise RuntimeError("Expected pattern not found")

    expected = json.loads(row[0])

    return data, expected


# ============================================================
# RUN
# ============================================================

def run():

    module, temp = load_application()

    try:

        client = module.app.test_client()

        module.app.config["RESEARCH_CURSOR"] = (
            module.conn.cursor()
        )

        register_account(client)

        print("\nRANDOM IMAGE-SELECTION EXPERIMENT")
        print("=" * 55)

        challenge, expected = get_actual_challenge(client)

        print(
            "Actual challenge rounds:",
            len(challenge["rounds"])
        )

        print(
            "Images per round:",
            [len(r) for r in challenge["rounds"]]
        )

        print(
            "Expected golden selections per round:",
            [len(r) for r in expected]
        )

        # Controlled random-guess measurement.
        result = random_selection_experiment(
            expected,
            NUM_TRIALS
        )

        print("\nRESULTS")
        print("=" * 55)

        print(json.dumps(result, indent=4))

    finally:

        module.conn.close()
        temp.cleanup()


if __name__ == "__main__":
    run()
