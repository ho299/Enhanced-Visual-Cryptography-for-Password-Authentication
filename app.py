import os
import random
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import io
import base64
import json
import sqlite3
from pathlib import Path

from flask import Flask, jsonify, request, render_template

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "backend" / "db" / "users.db"

#setup db for user info
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
sqliteHandler = conn.cursor()
sqliteHandler.execute("""
    CREATE TABLE IF NOT EXISTS users (
        user_id TEXT unique not null,
        name TEXT not null,
        email TEXT unique,
        choice_word TEXT
    )
""")
#todo make a shares db

app = Flask(__name__)

# In-memory store for user profiles and server-side shares
sqliteHandler.execute("SELECT * FROM users")
rows = sqliteHandler.fetchall()
columns = [desc[0] for desc in sqliteHandler.description]

# 3. Build dictionary keyed by user_id
USER_STORE = {}
for row in rows:
  # Map each column name to its value for the current row
  row_data = dict(zip(columns, row))
  # Remove user_id from the inner dictionary if you want it only as the outer key
  user_id = row_data.pop("user_id")
  USER_STORE[user_id] = row_data
WIDTH, HEIGHT = 200, 70
NUM_GROUPS = 8  # The system uses 8 distinct basis matrix groups for combinatorial complexity[cite: 4]

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['POST'])
def register():
    """
    Registration Phase:
    1. Receives user details and their secret choice word.
    2. Generates a noisy, OCR-resistant target image of the choice word[cite: 6].
    3. For each of the 8 groups, generates 4 shares (Share 1, 2, 3, 4)[cite: 4].
    4. Retains Shares 1, 2, and 3 on the server and deletes them/transmits only Share 4 to the client[cite: 11].
    """
    data = request.json
    name = data.get('name')
    email = data.get('email')
    user_id = int(data.get('user_id'))
    choice_word = data.get('choice_word', 'deneb')
    
    if not user_id or not name or not choice_word:
        return jsonify({"error": "User ID, Name, and Choice Word are required"}), 400
        
    if user_id in USER_STORE:
        return jsonify({"error": "User ID already exists."}), 400

    # Create target image containing the user's choice word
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
    client_shares = {}

    # Generate shares across 8 independent groups[cite: 4]
    for i in range(1, NUM_GROUPS + 1):
        s1 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s2 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        s3 = np.random.randint(0, 256, (HEIGHT, WIDTH), dtype=np.uint8)
        
        # Target = s1 ^ s2 ^ s3 ^ s4  ==>  s4 = Target ^ s1 ^ s2 ^ s3
        s4 = np.bitwise_xor(target_noisy, np.bitwise_xor(s1, np.bitwise_xor(s2, s3)))
        
        # Server stores shares 1, 2, and 3 internally[cite: 11]
        server_shares[f"group_{i}"] = {"s1": s1, "s2": s2, "s3": s3}
        
        # Only Share 4 is transmitted to the client for local secure storage[cite: 4, 11]
        client_shares[f"group_{i}"] = base64.b64encode(s4.tobytes()).decode('utf-8')

    #todo save server_shares
    user_info = (name, email, user_id, choice_word)
    sqliteHandler.execute("INSERT INTO users (name, email, user_id, choice_word) VALUES (?,?,?,?)", user_info)

    print(USER_STORE)
    #todo only db usage
    USER_STORE[user_id] = {
        "name": name,
        "email": email,
        "choice_word": choice_word,
        "server_shares": server_shares
    }
    
    return jsonify({
        "message": f"Registration successful! Secret shares generated for word '{choice_word}'.",
        "client_shares": client_shares
    })

@app.route('/auth/challenge', methods=['POST'])
def auth_challenge():
    """
    Authentication Challenge Generation:
    1. For each of the 8 groups, evaluates the 7 possible XOR combinations of {Share1, Share2, Share3}[cite: 6].
    2. Randomly selects challenge combinations to create 2 rounds of 16 images each (32 total)[cite: 6, 7].
    3. Tracks the "golden" combination (Share1 ^ Share2 ^ Share3) which successfully reveals the text when combined with Share 4[cite: 21, 23].
    """
    data = request.json
    user_id = int(data.get('user_id'))

    print(USER_STORE)
    #todo grab from db
    if user_id not in USER_STORE:
        return jsonify({"error": "User ID not found. Please register first."}), 404
        
    user_record = USER_STORE[user_id]
    server_shares = user_record["server_shares"]
    choice_word = user_record["choice_word"]
    
    rounds_challenges = []
    expected_patterns = []

    def get_candidates(g):
        s1, s2, s3 = g["s1"], g["s2"], g["s3"]
        return [
            ("single", [s1]),
            ("single", [s2]),
            ("single", [s3]),
            ("double", [s1, s2]),
            ("double", [s1, s3]),
            ("double", [s2, s3]),
            ("golden", [s1, s2, s3])  # The winning combination[cite: 23]
        ]

    # Generate 2 rounds of 16 images each[cite: 6, 7]
    for round_idx in range(2):
        round_challenges = []
        round_expected = []
        challenge_counter = 0
        
        for i in range(1, NUM_GROUPS + 1):
            g = server_shares[f"group_{i}"]
            candidates = get_candidates(g)
            # Pick 2 random combinations per group per round (8 groups * 2 = 16 images)[cite: 6]
            chosen_combinations = random.choices(candidates, k=2)
            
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
                
        rounds_challenges.append(round_challenges)
        expected_patterns.append(round_expected)

    USER_STORE[user_id]["expected_patterns"] = expected_patterns
    
    return jsonify({
        "rounds": rounds_challenges,
        "choice_word": choice_word
    })

@app.route('/auth/verify', methods=['POST'])
def verify():
    """
    Verification Phase:
    Compares the user's selected image indices across both rounds against the server's expected answer pattern[cite: 8].
    """
    data = request.json
    user_id = int(data.get('user_id'))
    submitted_rounds = data.get('selected_indices', [])
    
    if user_id not in USER_STORE:
        return jsonify({"status": "fail", "message": "User not found"}), 404
        
    expected_rounds = USER_STORE[user_id].get("expected_patterns", [[], []])
    
    match = True
    for sub, exp in zip(submitted_rounds, expected_rounds):
        if set(sub) != set(exp):
            match = False
            break
            
    if match:
        return jsonify({"status": "success", "message": "Authentication granted successfully!"})
    else:
        return jsonify({"status": "fail", "message": "Authentication failed. Incorrect image selection."}), 401

if __name__ == '__main__':
    app.run(debug=True, port=5000)