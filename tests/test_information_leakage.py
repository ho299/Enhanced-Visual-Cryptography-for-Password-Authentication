import base64
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import numpy as np
from PIL import Image


APP_FILE = Path(__file__).resolve().parents[1] / "app.py"
SECRET_WORD = "unit-test-private-word"
USER_ID = "987654321"


class InformationLeakageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

        temp_path = Path(self.temp_dir.name)
        shutil.copy2(APP_FILE, temp_path / "app.py")
        (temp_path / "backend" / "db").mkdir(parents=True)

        module_name = f"isolated_test_app_{uuid.uuid4().hex}"
        spec = importlib.util.spec_from_file_location(
            module_name, temp_path / "app.py"
        )
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)

        self.module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = self.module
        self.addCleanup(sys.modules.pop, module_name, None)
        spec.loader.exec_module(self.module)
        self.addCleanup(self.module.conn.close)

        test_mode = os.environ.get("VC_TEST_MODE")
        if test_mode is not None:
            self.assertIn(test_mode, {"paper_1994", "paper_2025"})
            self.module.CURRENT_MODE = test_mode

        self.module.app.config["TESTING"] = True
        self.module.WIDTH = 120
        self.module.HEIGHT = 45
        self.client = self.module.app.test_client()

        registration = self.client.post(
            "/register",
            json={
                "name": "Information Leakage Test",
                "email": f"leakage-{uuid.uuid4().hex}@example.test",
                "user_id": USER_ID,
                "choice_word": SECRET_WORD,
            },
        )
        self.assertEqual(registration.status_code, 200)
        self.registration_payload = registration.get_json()

    def test_registration_response_does_not_echo_choice_word(self):
        response = self.client.post(
            "/register",
            json={
                "name": "Second Test User",
                "email": "second@example.test",
                "user_id": "987654322",
                "choice_word": SECRET_WORD,
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertFalse(
            "choice_word" in payload,
            "registration response includes a choice_word field",
        )
        self.assertFalse(
            SECRET_WORD in response.get_data(as_text=True),
            "registration response echoes the choice word",
        )

    def test_challenge_response_does_not_reveal_choice_word(self):
        response = self.client.post(
            "/auth/challenge", json={"user_id": USER_ID}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertFalse(
            "choice_word" in payload,
            "challenge response includes a choice_word field",
        )
        self.assertFalse(
            SECRET_WORD in response.get_data(as_text=True),
            "challenge response echoes the choice word",
        )

    def test_challenge_response_does_not_include_server_only_fields(self):
        response = self.client.post(
            "/auth/challenge", json={"user_id": USER_ID}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertNotIn("server_shares", payload)
        self.assertNotIn("expected_patterns", payload)

    def test_2025_registration_returns_independent_group_shares(self):
        client_shares = self.registration_payload["client_shares"]
        expected_groups = {
            f"group_{group}"
            for group in range(1, self.module.NUM_GROUPS + 1)
        }

        self.assertEqual(
            set(client_shares),
            expected_groups,
            "2025 mode should return one client share per group",
        )
        self.assertEqual(
            len(set(client_shares.values())),
            self.module.NUM_GROUPS,
            "each group should have an independent client share",
        )

    def test_2025_golden_challenges_reconstruct_with_client_shares(self):
        self.module.random.seed(42)
        response = self.client.post(
            "/auth/challenge", json={"user_id": USER_ID}
        )
        self.assertEqual(response.status_code, 200)
        challenge = response.get_json()

        self.module.sqliteHandler.execute(
            "SELECT expected_patterns FROM users WHERE user_id = ?",
            (USER_ID,),
        )
        row = self.module.sqliteHandler.fetchone()
        self.assertIsNotNone(row)
        expected_patterns = json.loads(row[0])

        expected_groups = {
            f"group_{group}"
            for group in range(1, self.module.NUM_GROUPS + 1)
        }
        encoded_client_shares = self.registration_payload["client_shares"]
        self.assertEqual(
            set(encoded_client_shares),
            expected_groups,
            "2025 reconstruction requires one client share per group",
        )
        client_shares = {
            group: np.frombuffer(
                base64.b64decode(encoded_share), dtype=np.uint8
            ).reshape(self.module.HEIGHT, self.module.WIDTH)
            for group, encoded_share in encoded_client_shares.items()
        }
        decoded_golden_images = []

        for round_challenges, expected_indices in zip(
            challenge["rounds"], expected_patterns
        ):
            by_id = {item["id"]: item for item in round_challenges}
            for index in expected_indices:
                item = by_id[index]
                image_bytes = base64.b64decode(item["image"].split(",", 1)[1])
                with Image.open(io.BytesIO(image_bytes)) as image:
                    challenge_image = np.array(image)

                self.assertEqual(
                    challenge_image.shape,
                    (self.module.HEIGHT, self.module.WIDTH),
                )
                group = f"group_{item['group']}"
                decoded_golden_images.append(
                    np.bitwise_xor(challenge_image, client_shares[group])
                )

        self.assertTrue(
            decoded_golden_images,
            "the controlled 2025 challenge should include a golden image",
        )
        for decoded_image in decoded_golden_images[1:]:
            np.testing.assert_array_equal(
                decoded_image, decoded_golden_images[0]
            )

    def test_1994_challenge_does_not_return_combined_secret_image(self):
        self.module.sqliteHandler.execute(
            "DELETE FROM users WHERE user_id = ?", (USER_ID,)
        )
        self.module.conn.commit()
        self.module.CURRENT_MODE = "paper_1994"

        registration = self.client.post(
            "/register",
            json={
                "name": "1994 Mode Leakage Test",
                "email": f"1994-{uuid.uuid4().hex}@example.test",
                "user_id": USER_ID,
                "choice_word": SECRET_WORD,
            },
        )
        self.assertEqual(registration.status_code, 200)

        user = self.module.load_user_store(self.module.conn)[int(USER_ID)]
        shares = user["server_shares"]
        response = self.client.post(
            "/auth/challenge", json={"user_id": USER_ID}
        )

        self.assertEqual(response.status_code, 200)
        challenge = response.get_json()
        self.assertEqual(challenge["mode"], "paper_1994")
        self.module.sqliteHandler.execute(
            "SELECT expected_patterns FROM users WHERE user_id = ?",
            (USER_ID,),
        )
        expected_patterns = json.loads(self.module.sqliteHandler.fetchone()[0])
        combined_images = {
            group: np.maximum(shares["s1"], shares["s2"])
            for group in range(1, self.module.NUM_GROUPS + 1)
        }

        for round_challenges, expected_indices in zip(
            challenge["rounds"], expected_patterns
        ):
            by_id = {item["id"]: item for item in round_challenges}
            for item in round_challenges:
                encoded_image = item["image"].split(",", 1)[1]
                image_bytes = base64.b64decode(encoded_image)
                with Image.open(io.BytesIO(image_bytes)) as image:
                    challenge_image = np.array(image)
                self.assertEqual(challenge_image.shape, shares["s1"].shape)
                self.assertFalse(
                    np.array_equal(
                        challenge_image, combined_images[item["group"]]
                    ),
                    "challenge response contains the combined secret image",
                )

            for index in expected_indices:
                item = by_id[index]
                encoded_image = item["image"].split(",", 1)[1]
                with Image.open(
                    io.BytesIO(base64.b64decode(encoded_image))
                ) as image:
                    challenge_image = np.array(image)
                np.testing.assert_array_equal(
                    np.maximum(challenge_image, shares["s2"]),
                    combined_images[item["group"]],
                )

    def test_failed_authentication_does_not_disclose_secret_state(self):
        challenge = self.client.post(
            "/auth/challenge", json={"user_id": USER_ID}
        )
        self.assertEqual(challenge.status_code, 200)

        response = self.client.post(
            "/auth/verify",
            json={
                "user_id": USER_ID,
                "selected_indices": [[-1], [-1]],
            },
        )

        self.assertEqual(response.status_code, 401)
        payload = response.get_json()
        self.assertNotIn("expected_patterns", payload)
        self.assertNotIn("server_shares", payload)
        self.assertNotIn(SECRET_WORD, response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
