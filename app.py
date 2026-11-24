import os
import random
import secrets
import string
import time
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import io
import base64
import json
import sqlite3
from pathlib import Path
import ast

from flask import Flask, jsonify, request, render_template, redirect, url_for

# -------------------------------------------------------------------------
# Default mode; users can switch modes from the UI.
# -------------------------------------------------------------------------
CURRENT_MODE = "paper_1994"  # Options: "paper_1994" or "paper_2025"
# -------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "backend" / "db" / "users.db"

#setup db for user info
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
sqliteHandler = conn.cursor()
sqliteHandler.execute("""
    CREATE TABLE IF NOT EXISTS users (
        user_id TEXT unique not null,
        name TEXT not null,
        email TEXT,
        choice_word TEXT,
        inputted_text TEXT,
        server_shares array,
        expected_patterns TEXT,
        timeToClick INTEGER,
        timeToTypeIn INTEGER,
        click_started_at INTEGER,
        type_started_at INTEGER,
        sharePercentage INTEGER
    )
""")

# Add start-time columns for databases created before authentication times were
# stored as histories.
sqliteHandler.execute("PRAGMA table_info(users)")
existing_columns = {row[1] for row in sqliteHandler.fetchall()}
for column in ("click_started_at", "type_started_at"):
    if column not in existing_columns:
        sqliteHandler.execute(f"ALTER TABLE users ADD COLUMN {column} INTEGER")
conn.commit()


def append_auth_time(column, user_id, elapsed_time):
    cursor = conn.cursor()
    cursor.execute(f"SELECT {column} FROM users WHERE user_id = ?", (user_id,))
    stored_times = cursor.fetchone()[0]
    try:
        times = json.loads(stored_times) if stored_times else []
        if not isinstance(times, list):
            times = [times]
    except (json.JSONDecodeError, TypeError):
        times = [stored_times] if stored_times is not None else []
    times.append(int(elapsed_time))
    cursor.execute(
        f"UPDATE users SET {column} = ? WHERE user_id = ?",
        (json.dumps(times), user_id)
    )
    conn.commit()

def load_user_store(db_connection):
    cursor = db_connection.cursor()
    cursor.execute("SELECT * FROM users")
    rows = cursor.fetchall()
    columns = [desc[0] for desc in cursor.description]

    store = {}
    for row in rows:
        row_data = dict(zip(columns, row))
        user_id = int(row_data.pop("user_id"))
        raw_shares = row_data.get("server_shares")
        
        numpy_shares = {}
        if raw_shares:
            try:
                parsed_json = json.loads(raw_shares)
                if CURRENT_MODE == "paper_1994":
                    numpy_shares = {
                        "s1": np.array(parsed_json["s1"], dtype=np.uint8),
                        "s2": np.array(parsed_json["s2"], dtype=np.uint8)
                    }
                else:
                    for group, shares in parsed_json.items():
                        numpy_shares[group] = {
                            "s1": np.array(shares["s1"], dtype=np.uint8),
                            "s2": np.array(shares["s2"], dtype=np.uint8),
                            "s3": np.array(shares["s3"], dtype=np.uint8),
                        }
            except (json.JSONDecodeError, TypeError, KeyError) as e:
                print(f"Warning: Failed to reconstruct array matrix for user {user_id}: {e}")
                numpy_shares = {}
        
        row_data["server_shares"] = numpy_shares
        store[user_id] = row_data
        
    return store

def sharesToBinary(arr):
    out = io.BytesIO()
    np.save(out, arr)
    out.seek(0)
    return sqlite3.Binary(out.read())

def binaryToShares(binary):
    out = io.BytesIO(binary)
    out.seek(0)
    return np.load(out)

app = Flask(__name__)


@app.route('/mode', methods=['GET', 'POST'])
def mode_switch():
        global CURRENT_MODE
        if request.method == 'POST':
                requested_mode = (request.json or {}).get('mode')
                if requested_mode not in ("paper_1994", "paper_2025"):
                        return jsonify({"error": "Mode must be paper_1994 or paper_2025."}), 400
                CURRENT_MODE = requested_mode
        return jsonify({"mode": CURRENT_MODE})


@app.after_request
def add_mode_switch_button(response):
        if response.mimetype == 'text/html':
                page = response.get_data(as_text=True)
                switcher = '''<div id="mode-switcher" style="position:fixed;top:12px;right:12px;z-index:9999;background:#fff;padding:8px;border:1px solid #888;border-radius:6px;font:14px sans-serif">
<span id="current-mode"></span> <button type="button" id="switch-mode">Switch mode</button></div>
<script>
(async () => {
    const label = document.getElementById('current-mode');
    const button = document.getElementById('switch-mode');
    const update = async () => {
        const response = await fetch('/mode');
        const data = await response.json();
        label.textContent = data.mode === 'paper_1994' ? '1994 mode' : '2025 mode';
        button.dataset.mode = data.mode === 'paper_1994' ? 'paper_2025' : 'paper_1994';
    };
    button.addEventListener('click', async () => {
        await fetch('/mode', {method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({mode:button.dataset.mode})});
        await update();
    });
    update();
})();
</script>'''
                if '</body>' in page:
                        page = page.replace('</body>', switcher + '</body>', 1)
                else:
                        page += switcher
                response.set_data(page)
        return response

sqlite3.register_adapter(np.ndarray, sharesToBinary)
sqlite3.register_converter("array", binaryToShares)

sqliteHandler.execute("SELECT * FROM users")
rows = sqliteHandler.fetchall()
columns = [desc[0] for desc in sqliteHandler.description]

USER_STORE = {}
for row in rows:
  row_data = dict(zip(columns, row))
  user_id = row_data.pop("user_id")
  USER_STORE[user_id] = row_data

WIDTH, HEIGHT = 200, 70
NUM_GROUPS = 8

@app.route('/')
def redirectToSignup():
    return redirect(url_for('signupRender'))

@app.route('/signup')
def signupRender():
    return render_template('signup.html')

@app.route('/signin')
def signinRender():
    return render_template('signin.html')

@app.route('/signinAlt')
def signin2Render():
    return render_template('signin2.html')

@app.route('/register', methods=['POST'])
def register():
    data = request.json
    name = data.get('name')
    email = data.get('email')
    user_id = int(data.get('user_id'))
    choice_word = data.get('choice_word', 'deneb')
    
    if not user_id or not name or not choice_word:
        return jsonify({"error": "User ID, Name, and Choice Word are required"}), 400
        
    if user_id in USER_STORE:
        return jsonify({"error": "User ID already exists."}), 400

    # ==================== PAPER 1994 MODE ====================
    if CURRENT_MODE == "paper_1994":
        img = Image.new('L', (WIDTH, HEIGHT), color=255)
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 22)
        except IOError:
            font = ImageFont.load_default()
        d.text((45, 20), choice_word, fill=0, font=font)
        
        target_arr = np.array(img, dtype=np.uint8)
        binary_target = np.where(target_arr < 128, 1, 0).astype(np.uint8)
        
        # Naor-Shamir (2,2) 2x2 subpixel expansion
        h, w = binary_target.shape
        s1 = np.zeros((h * 2, w * 2), dtype=np.uint8)
        s2 = np.zeros((h * 2, w * 2), dtype=np.uint8)
        pattern_a = np.array([[255, 0], [0, 255]], dtype=np.uint8)
        pattern_b = np.array([[0, 255], [255, 0]], dtype=np.uint8)

        for r in range(h):
            for c in range(w):
                pixel = binary_target[r, c]
                pat = pattern_a if random.random() < 0.5 else pattern_b
                s1[r*2:r*2+2, c*2:c*2+2] = pat
                s2[r*2:r*2+2, c*2:c*2+2] = pat if pixel == 0 else 255 - pat

        shares_json = json.dumps({"s1": s1.tolist(), "s2": s2.tolist()})
        sqliteHandler.execute("INSERT INTO users (name, email, user_id, choice_word, server_shares) VALUES (?,?,?,?,?)", 
                              (name, email, user_id, choice_word, shares_json))
        conn.commit()

        return jsonify({
            "message": "Registration successful (1994 Mode).",
            "client_shares": {"share_2": base64.b64encode(s2.tobytes()).decode('utf-8')}
        })

    # ==================== PAPER 2025 MODE ====================
    img = Image.new('L', (WIDTH, HEIGHT), color=180)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except IOError:
        font = ImageFont.load_default()
    
    d.text((45, 20), choice_word, fill=80, font=font)
    target_arr = np.array(img, dtype=np.uint8)
    
    noise = np.random.randint(-30, 30, (HEIGHT, WIDTH), dtype=np.int16)
    target_noisy = np.clip(target_arr.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    target_noisy[::2, :] = np.clip(target_noisy[::2, :] * 0.9, 0, 255)

    server_shares = {}
    client_shares = {}

    for i in range(1, NUM_GROUPS + 1):
        s1 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s2 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s3 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        
        s4 = np.bitwise_xor(target_noisy, np.bitwise_xor(s1, np.bitwise_xor(s2, s3)))
        
        server_shares[f"group_{i}"] = {"s1": s1, "s2": s2, "s3": s3}
        client_shares[f"group_{i}"] = base64.b64encode(s4.tobytes()).decode('utf-8')

    serializable_shares = {}
    for group, shares in server_shares.items():
        serializable_shares[group] = {
            "s1": shares["s1"].tolist(),
            "s2": shares["s2"].tolist(),
            "s3": shares["s3"].tolist()
        }
    shares_json = json.dumps(serializable_shares)

    user_info = (name, email, user_id, choice_word, shares_json)
    sqliteHandler.execute("INSERT INTO users (name, email, user_id, choice_word, server_shares) VALUES (?,?,?,?,?)", user_info)
    conn.commit()
    
    return jsonify({
        "message": "Registration successful! Secret shares generated.",
        "client_shares": client_shares
    })

@app.route('/auth/challenge', methods=['POST'])
def auth_challenge():
    data = request.json
    user_id = int(data.get('user_id'))
    USER_STORE = load_user_store(conn)
    
    if user_id not in USER_STORE:
        return jsonify({"error": "User ID not found. Please register first."}), 404
        
    user_record = USER_STORE[user_id]
    choice_word = user_record["choice_word"]
    server_shares = user_record["server_shares"]

    rounds_challenges = []
    expected_patterns = []

    # ==================== PAPER 1994 MODE ====================
    if CURRENT_MODE == "paper_1994":
        s1 = server_shares["s1"]
        s2 = server_shares["s2"]
        
        for round_idx in range(2):
            round_challenges = []
            round_expected = []
            challenge_counter = 0
            
            for i in range(1, NUM_GROUPS + 1):
                # Create decoy shares vs the correct combination (bitwise OR / maximum superposition)
                decoy_arr = np.random.randint(0, 256, s1.shape, dtype=np.uint8)
                correct_arr = s1
                
                candidates = [
                    ("decoy", [decoy_arr]),
                    ("golden", [correct_arr])
                ]
                chosen_combinations = random.choices(candidates, k=2)
                
                for cand_type, cand_shares in chosen_combinations:
                    c_arr = cand_shares[0]
                    if cand_type == "golden":
                        round_expected.append(challenge_counter)
                    
                    img_out = Image.fromarray(c_arr, mode='L')
                    buffered = io.BytesIO()
                    img_out.save(buffered, format="PNG")
                    img_b64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
                    
                    round_challenges.append({
                        "id": challenge_counter,
                        "group": i,
                        "image": f"data:image/png;base64,{img_b64}"
                    })
                    challenge_counter += 1
                    
            rounds_challenges.append(round_challenges)
            expected_patterns.append(round_expected)

        sqliteHandler.execute(
            "UPDATE users SET expected_patterns = ? WHERE user_id = ?",
            (json.dumps(expected_patterns), user_id)
        )

        # Record starting time for authentication
        millis = time.time_ns() // 1_000_000

        sqliteHandler.execute(
            "UPDATE users SET click_started_at = ? WHERE user_id = ?",
            (millis, user_id)
        )

        conn.commit()

        return jsonify({
            "mode": CURRENT_MODE,
            "rounds": rounds_challenges
        })

    # ==================== PAPER 2025 MODE ====================
    def get_candidates(g):
        s1, s2, s3 = g["s1"], g["s2"], g["s3"]
        return [
            ("single", [s1]),
            ("single", [s2]),
            ("single", [s3]),
            ("double", [s1, s2]),
            ("double", [s1, s3]),
            ("double", [s2, s3]),
            ("golden", [s1, s2, s3])
        ]

    for round_idx in range(2):
        round_challenges = []
        round_expected = []
        challenge_counter = 0
        
        for i in range(1, NUM_GROUPS + 1):
            g = server_shares[f"group_{i}"]
            candidates = get_candidates(g)
            chosen_combinations = random.choices(candidates, k=2)
            
            for cand_type, cand_shares in chosen_combinations:
                c_arr = cand_shares[0].copy()
                for s in cand_shares[1:]:
                    c_arr = np.bitwise_xor(c_arr, s)
                
                if cand_type == "golden":
                    round_expected.append(challenge_counter)
                
                img_out = Image.fromarray(c_arr, mode='L')
                buffered = io.BytesIO()
                img_out.save(buffered, format="PNG")
                img_b64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
                
                round_challenges.append({
                    "id": challenge_counter,
                    "group": i,
                    "image": f"data:image/png;base64,{img_b64}"
                })
                challenge_counter += 1
                
        rounds_challenges.append(round_challenges)
        expected_patterns.append(round_expected)
    updateUser = (json.dumps(expected_patterns), user_id)
    millis = time.time_ns() // 1_000_000
    updateTimestamp = (millis, user_id)
    sqliteHandler.execute("UPDATE users SET expected_patterns = ? WHERE user_id = ?",updateUser)
    sqliteHandler.execute("UPDATE users SET click_started_at = ? WHERE user_id = ?", updateTimestamp)
    conn.commit()

    # USER_STORE[user_id]["expected_patterns"] = expected_patterns
    
    return jsonify({
        "mode": CURRENT_MODE,
        "rounds": rounds_challenges
    })

@app.route('/auth/verify', methods=['POST'])
def verify():
    USER_STORE = load_user_store(conn)
    data = request.json
    user_id = int(data.get('user_id'))
    
    if user_id not in USER_STORE:
        return jsonify({"status": "fail", "message": "User not found"}), 404

    submitted_rounds = data.get('selected_indices', [])
    expected_rounds = USER_STORE[user_id].get("expected_patterns", [[], []])
    converted_expected = ast.literal_eval(expected_rounds)
    
    match = True
    for sub, exp in zip(submitted_rounds, converted_expected):
        if set(sub) != set(exp):
            match = False
            break
    end_time = time.time_ns() // 1_000_000
    start_time = USER_STORE[user_id].get("click_started_at", 0) or 0
    elapsed_time = end_time - start_time
    append_auth_time("timeToClick", user_id, elapsed_time)
    if match:
        return jsonify({"status": "success", "message": "Authentication granted successfully!"})
    else:
        return jsonify({"status": "fail", "message": "Authentication failed. Incorrect image selection."}), 401

@app.route('/auth/challenge2', methods=['POST'])
def auth_challenge2():
    """
    Authentication Challenge Generation:
    1. For each of the 8 groups, evaluates the 7 possible XOR combinations of {Share1, Share2, Share3}[cite: 6].
    2. Randomly selects challenge combinations to create 2 rounds of 16 images each (32 total)[cite: 6, 7].
    3. Tracks the "golden" combination (Share1 ^ Share2 ^ Share3) which successfully reveals the text when combined with Share 4[cite: 21, 23].
    """
    
    data = request.json
    user_id = int(data.get('user_id'))
    USER_STORE = load_user_store(conn)
    print(USER_STORE)
    #todo grab from db
    if user_id not in USER_STORE:
        return jsonify({"error": "User ID not found. Please register first."}), 404
        
    user_record = USER_STORE[user_id]
    allowed_letters = [
        ch for ch in string.ascii_letters if ch.lower() not in ('l', 'i')
    ]

    # Generate an 8-letter string
    random_letters = ''.join(secrets.choice(allowed_letters) for _ in range(8))
    choice_word = random_letters
    # Create target image containing the user's choice word

    rounds_challenges = []
    expected_patterns = []

    # ==================== PAPER 1994 MODE ====================
    if CURRENT_MODE == "paper_1994":
        img = Image.new('L', (WIDTH, HEIGHT), color=255)
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 22)
        except IOError:
            font = ImageFont.load_default()
        d.text((45, 20), choice_word, fill=0, font=font)
        
        target_arr = np.array(img, dtype=np.uint8)
        binary_target = np.where(target_arr < 128, 1, 0).astype(np.uint8)
        
        # Naor-Shamir (2,2) 2x2 subpixel expansion
        h, w = binary_target.shape
        s1 = np.zeros((h * 2, w * 2), dtype=np.uint8)
        s2 = np.zeros((h * 2, w * 2), dtype=np.uint8)
        pattern_a = np.array([[255, 0], [0, 255]], dtype=np.uint8)
        pattern_b = np.array([[0, 255], [255, 0]], dtype=np.uint8)

        for r in range(h):
            for c in range(w):
                pixel = binary_target[r, c]
                pat = pattern_a if random.random() < 0.5 else pattern_b
                s1[r*2:r*2+2, c*2:c*2+2] = pat
                s2[r*2:r*2+2, c*2:c*2+2] = pat if pixel == 0 else 255 - pat
        
        for round_idx in range(1,2):
            round_challenges = []
            round_expected = []
            challenge_counter = 0
            
            for i in range(1, 2):
                # Create decoy shares vs the correct combination (bitwise OR / maximum superposition)
                decoy_arr = np.random.randint(0, 256, s1.shape, dtype=np.uint8)
                correct_arr = s1
                
                candidates = [
                    ("golden", [correct_arr])
                ]
                chosen_combinations = random.choices(candidates, k=2)
                
                for cand_type, cand_shares in chosen_combinations:
                    c_arr = cand_shares[0]
                    if cand_type == "golden":
                        round_expected.append(challenge_counter)
                    
                    img_out = Image.fromarray(c_arr, mode='L')
                    buffered = io.BytesIO()
                    img_out.save(buffered, format="PNG")
                    img_b64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
                    
                    round_challenges.append({
                        "id": challenge_counter,
                        "group": i,
                        "image": f"data:image/png;base64,{img_b64}"
                    })
                    challenge_counter += 1
                    
            rounds_challenges.append(round_challenges)
            expected_patterns.append(round_expected)

        updateUser = (choice_word, user_id)
        millis = time.time_ns() // 1_000_000
        updateTimestamp = (millis, user_id)
        sqliteHandler.execute("UPDATE users SET inputted_text = ? WHERE user_id = ?",updateUser)
        sqliteHandler.execute("UPDATE users SET type_started_at = ? WHERE user_id = ?", updateTimestamp)
        conn.commit()
        print({
            "rounds": rounds_challenges,
            "choice_word": choice_word
        })

    # ==================== PAPER 2025 MODE ====================
    img = Image.new('L', (WIDTH, HEIGHT), color=180)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except IOError:
        font = ImageFont.load_default()
    
    d.text((45, 20), choice_word, fill=80, font=font)
    target_arr = np.array(img, dtype=np.uint8)
    
    # Add noise and scanlines for OCR resistance[cite: 6]
    noise = np.random.randint(-30, 30, (HEIGHT, WIDTH), dtype=np.int16)
    target_noisy = np.clip(target_arr.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    target_noisy[::2, :] = np.clip(target_noisy[::2, :] * 0.9, 0, 255)

    server_shares = {}

    # Generate shares across 8 independent groups[cite: 4]
    for i in range(1, 2):
        s1 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s2 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s3 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        # Target = s1 ^ s2 ^ s3 ^ s4  ==>  s4 = Target ^ s1 ^ s2 ^ s3
        s4 = np.bitwise_xor(target_noisy, np.bitwise_xor(s1, np.bitwise_xor(s3, s2)))
        server_shares[f"group_{i}"] = {"s1": s1, "s2": s2, "s3": s3, "s4":s4}

    rounds_challenges = []
    expected_patterns = []
    def get_candidates2(g):
        s1, s2, s3, s4 = g["s1"], g["s2"], g["s3"], g["s4"]
        return [
            ("golden", [s1, s2, s3, s4])  # The winning combination[cite: 23]
        ]

    for round_idx in range(1,2):
        round_challenges = []
        round_expected = []
        challenge_counter = 0
        
        for i in range(1,2):
            g = server_shares[f"group_{i}"]
            candidates = get_candidates2(g)
            # Pick 2 random combinations per group per round (8 groups * 2 = 16 images)[cite: 6]
            chosen_combinations = candidates
            
            for cand_type, cand_shares in chosen_combinations:
                c_arr = cand_shares[0].copy()
                for s in cand_shares[1:]:
                    c_arr = np.bitwise_xor(c_arr, s)
                
                # If it's the golden combination, record its index as the expected correct answer
                if cand_type == "golden":
                    round_expected.append(challenge_counter)
                
                img_out = Image.fromarray(c_arr, mode='L')
                buffered = io.BytesIO()
                img_out.save(buffered, format="PNG")
                img_b64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
                
                round_challenges.append({
                    "id": challenge_counter,
                    "group": i,
                    "image": f"data:image/png;base64,{img_b64}"
                })
                challenge_counter += 1
            print(i)
                
        rounds_challenges.append(round_challenges)
        expected_patterns.append(round_expected)
    updateUser = (choice_word, user_id)
    millis = time.time_ns() // 1_000_000
    updateTimestamp = (millis, user_id)
    sqliteHandler.execute("UPDATE users SET inputted_text = ? WHERE user_id = ?",updateUser)
    sqliteHandler.execute("UPDATE users SET type_started_at = ? WHERE user_id = ?", updateTimestamp)
    conn.commit()
    print({
        "rounds": rounds_challenges,
        "choice_word": choice_word
    })
    # USER_STORE[user_id]["expected_patterns"] = expected_patterns
    return jsonify({
        "mode": CURRENT_MODE,
        "rounds": rounds_challenges
    })

    #old
    img = Image.new('L', (WIDTH, HEIGHT), color=180)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except IOError:
        font = ImageFont.load_default()
    
    d.text((45, 20), choice_word, fill=80, font=font)
    target_arr = np.array(img, dtype=np.uint8)
    
    # Add noise and scanlines for OCR resistance[cite: 6]
    noise = np.random.randint(-30, 30, (HEIGHT, WIDTH), dtype=np.int16)
    target_noisy = np.clip(target_arr.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    target_noisy[::2, :] = np.clip(target_noisy[::2, :] * 0.9, 0, 255)

    server_shares = {}

    # Generate shares across 8 independent groups[cite: 4]
    for i in range(1, NUM_GROUPS + 1):
        s1 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s2 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s3 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        
        # Target = s1 ^ s2 ^ s3 ^ s4  ==>  s4 = Target ^ s1 ^ s2 ^ s3
        s4 = np.bitwise_xor(target_noisy, np.bitwise_xor(s1, np.bitwise_xor(s3, s2)))
        
        # Server stores shares 1, 2, and 3 internally[cite: 11]
        server_shares[f"group_{i}"] = {"s1": s1, "s2": s2, "s3": s3, "s4":s4}
    
    rounds_challenges = []
    expected_patterns = []

    def get_candidates2(g):
        s1, s2, s3, s4 = g["s1"], g["s2"], g["s3"], g["s4"]
        return [
            ("golden", [s1, s2, s3, s4])  # The winning combination[cite: 23]
        ]

    for round_idx in range(1,2):
        round_challenges = []
        round_expected = []
        challenge_counter = 0
        
        for i in range(1,2):
            g = server_shares[f"group_{i}"]
            candidates = get_candidates2(g)
            # Pick 2 random combinations per group per round (8 groups * 2 = 16 images)[cite: 6]
            chosen_combinations = candidates
            
            for cand_type, cand_shares in chosen_combinations:
                c_arr = cand_shares[0].copy()
                for s in cand_shares[1:]:
                    c_arr = np.bitwise_xor(c_arr, s)
                
                # If it's the golden combination, record its index as the expected correct answer
                if cand_type == "golden":
                    round_expected.append(challenge_counter)
                
                img_out = Image.fromarray(c_arr, mode='L')
                buffered = io.BytesIO()
                img_out.save(buffered, format="PNG")
                img_b64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
                
                round_challenges.append({
                    "id": challenge_counter,
                    "group": i,
                    "image": f"data:image/png;base64,{img_b64}"
                })
                challenge_counter += 1
            print(i)
                
        rounds_challenges.append(round_challenges)
        expected_patterns.append(round_expected)
    updateUser = (choice_word, user_id)
    millis = time.time_ns() // 1_000_000
    updateTimestamp = (millis, user_id)
    sqliteHandler.execute("UPDATE users SET inputted_text = ? WHERE user_id = ?",updateUser)
    sqliteHandler.execute("UPDATE users SET type_started_at = ? WHERE user_id = ?", updateTimestamp)
    conn.commit()
    print({
        "rounds": rounds_challenges,
        "choice_word": choice_word
    })
    # USER_STORE[user_id]["expected_patterns"] = expected_patterns
    return jsonify({
        "mode": CURRENT_MODE,
        "rounds": rounds_challenges
    })

@app.route('/auth/verify2', methods=['POST'])
def verify2():
    """
    Verification Phase:
    Compares the user's selected image indices across both rounds against the server's expected answer pattern[cite: 8].
    """
    USER_STORE = load_user_store(conn)
    data = request.json
    user_id = int(data.get('user_id'))
    submitted_text = data.get('inputted_text', "")
    
    if user_id not in USER_STORE:
        return jsonify({"status": "fail", "message": "User not found"}), 404
        
    expected_rounds = USER_STORE[user_id].get("inputted_text", "")
    converted_expected = expected_rounds
    print("compare below")
    print(converted_expected, type(converted_expected))
    print(submitted_text, type(submitted_text))
    match = True
    if submitted_text != converted_expected:
        match = False
    end_time = time.time_ns() // 1_000_000
    start_time = USER_STORE[user_id].get("type_started_at", 0) or 0
    elapsed_time = end_time - start_time
    append_auth_time("timeToTypeIn", user_id, elapsed_time)
    if match:
        return jsonify({"status": "success", "message": "Authentication granted successfully!"})
    else:
        return jsonify({"status": "fail", "message": "Authentication failed. Incorrect image selection."}), 401

if __name__ == '__main__':
    app.run(debug=True, port=5000)