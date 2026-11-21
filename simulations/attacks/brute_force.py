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

# Real API calls are far more expensive than the old pure-Python set
# comparison (each /auth/challenge renders, PNG-encodes, and base64s 32
# images). Keep this modest and raise it if you want tighter confidence
# intervals -- 300 trials per strategy per mode already takes a while.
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

    # Deliberately NOT copying the real users.db here. This experiment
    # only ever needs the one test user it registers for itself, and
    # app.py's load_user_store() re-scans every row in the table on
    # every call, trying to parse each one under whatever mode is
    # currently active -- any leftover row from the other mode (or
    # from unrelated real usage) fails that parse and prints a warning
    # on every single API call. Starting from a truly empty table
    # avoids that noise entirely and never touches the real file.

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
#
# Everything below talks to the app ONLY through its HTTP routes.
# There is no database back door -- a real attacker doesn't have
# one either, so neither does this script.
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
    Returns just the shape of the challenge: how many images are in
    each round. We deliberately do NOT look at the image contents --
    visually, every share is indistinguishable noise, which is the
    whole point of visual cryptography. A real attacker only gets to
    see this same shape, so that's all the guesser is allowed to use.
    """

    response = client.post("/auth/challenge", json={"user_id": user_id})

    if response.status_code != 200:
        raise RuntimeError(response.get_json())

    rounds = response.get_json()["rounds"]

    return [len(round_) for round_ in rounds]


def submit_guess(client, user_id, selected_indices):

    response = client.post(
        "/auth/verify",
        json={"user_id": user_id, "selected_indices": selected_indices}
    )

    # The real endpoint returns 401 on failure and 200 on success --
    # both are valid, meaningful responses, so we read the body either way.
    return response.get_json()["status"] == "success"


# ============================================================
# GUESSING STRATEGIES
#
# A blind attacker hitting only the public API gets a single
# pass/fail per full submission -- /auth/verify gives no partial
# credit, so there's no legitimate way to probe "share by share"
# and adapt. The best an outside attacker can do is pick a guess
# for every image in every round and submit the whole thing at
# once. These are the guesses worth actually measuring:
# ============================================================

def strategy_select_nothing(round_sizes):
    return [[] for _ in round_sizes]


def strategy_select_everything(round_sizes):
    return [list(range(n)) for n in round_sizes]


def make_strategy_uniform(p):
    """Guess each image independently as 'golden' with probability p."""

    def strategy(round_sizes):
        return [
            [i for i in range(n) if random.random() < p]
            for n in round_sizes
        ]

    strategy.__name__ = f"uniform_guess_p{p}"
    return strategy


STRATEGIES = {
    "select_nothing": strategy_select_nothing,
    "select_everything": strategy_select_everything,
    "uniform_50_50": make_strategy_uniform(0.5),
}

# Mode-calibrated guess: an attacker who has read this paper and
# knows how many visual categories each mode draws from, guessing
# "golden" at the true underlying rate rather than blindly at 50/50.
CALIBRATED_GOLDEN_RATE = {
    "paper_1994": 0.5,     # 2 categories: decoy / golden
    "paper_2025": 1 / 7,   # 7 categories: single x3, double x3, golden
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


def analytical_match_probability(golden_rate, guess_rate, images_per_round=16, rounds=2):
    """
    Closed-form probability that an i.i.d. guess of rate `guess_rate`
    exactly matches an i.i.d. true labeling of rate `golden_rate`,
    across `images_per_round` independent images per round and
    `rounds` independent rounds. Used to sanity-check the empirical
    results above against theory, since empirical success counts at
    these trial counts will mostly be 0.
    """

    per_image_match = guess_rate * golden_rate + (1 - guess_rate) * (1 - golden_rate)
    per_round_match = per_image_match ** images_per_round

    return per_round_match ** rounds


# ============================================================
# RUN
# ============================================================

def run():

    rng = random.Random(RANDOM_SEED)

    for mode in MODES:

        print("\n" + "=" * 70)
        print(f"MODE: {mode}")
        print("=" * 70)

        # Each mode gets its own fresh, isolated app + database. app.py's
        # load_user_store() scans every row in the users table and parses
        # it according to whichever mode is CURRENTLY active -- it has no
        # per-row mode tag. If both modes' users sit in the same table,
        # switching modes makes the other mode's rows unparseable (caught
        # and logged as a warning, but still noise, and still wrong). A
        # fresh DB per mode sidesteps that entirely, rather than relying
        # on distinct user_ids, which does not fix it.
        module, temp = load_application()

        try:
            client = module.app.test_client()

            switch_mode(client, mode)

            user_id = rng.randint(800000000, 899999999)
            register_account(client, user_id)

            golden_rate = CALIBRATED_GOLDEN_RATE[mode]

            mode_strategies = dict(STRATEGIES)
            mode_strategies["calibrated_guess"] = make_strategy_uniform(golden_rate)

            for name, strategy_fn in mode_strategies.items():

                result = run_strategy(client, user_id, strategy_fn, TRIALS_PER_STRATEGY)

                guess_rate = {
                    "select_nothing": 0.0,
                    "select_everything": 1.0,
                    "uniform_50_50": 0.5,
                    "calibrated_guess": golden_rate,
                }[name]

                theory = analytical_match_probability(golden_rate, guess_rate)

                print(f"\nStrategy: {name}")
                print(json.dumps(result, indent=4))
                print(f"    theoretical match probability (per attempt): {theory:.3e}")
                print(
                    f"    expected successes over {result['trials']} trials: "
                    f"{theory * result['trials']:.3e}"
                )

        finally:
            module.conn.close()
            temp.cleanup()


if __name__ == "__main__":
    run()