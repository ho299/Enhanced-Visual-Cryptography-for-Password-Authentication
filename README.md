# Enhanced-Visual-Cryptography-For-Password-Authentication
ECE50877 - Enhanced Visual Cryptography For Password Authentication

## Overview

This app will create visual cryptography shares for testing password authentication and usability on humans as well as blocking bad actors.

## Server

Deloyment of the app which is hosted on the Azure Kubernetes Service with HTTPS certificate. Open https://viscryptauth.northcentralus.cloudapp.azure.com in your browser. Register with your assigned User ID and choice word, then signin.

## Run the application in a browser

Install Python, then from the repository directory run:

```powershell
python -m pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:5000/](http://127.0.0.1:5000/) in your browser. The
root page redirects to signup; the signup and signin pages are also available
at `/signup` and `/signin`. Stop the local server with Ctrl+C.

The authentication mode is selected by `CURRENT_MODE` near the top of
`app.py`; set it to `paper_2025` or `paper_1994` before starting the app.
`python app.py` runs Flask's development server and is intended for local
testing.

### Run with Docker

Install Docker Desktop, then build and start the app from the repository
directory:

```powershell
docker compose up --build
```

Open [http://127.0.0.1:5000/](http://127.0.0.1:5000/) in your browser. The
database directory is mounted from `backend/db`. Stop the container with
Ctrl+C; run `docker compose down` to remove the stopped container.

## Tests and attack simulation

Install the requirements first with `python -m pip install -r requirements.txt`.
The unittest module below and the random-guessing simulation are the test
tools currently present in this repository; there is no separate automated
penetration-test suite configured.

### Information-leakage and API tests

The unittest suite checks that registration and challenge responses do not
echo the choice word or disclose server-only fields, and checks the 1994
challenge image behavior. It also has two 2025-specific checks: registration
returns independent client shares per group, and golden challenge images
reconstruct consistently with their matching client shares. Tests run against
a temporary copy of the app/database, not the repository database.

Run the suite in 2025 mode in PowerShell:

```powershell
$env:VC_TEST_MODE = "paper_2025"
python -m unittest discover -s tests -v
$env:VC_TEST_MODE = $null
```

To check the legacy 1994 behavior, run the same suite with
`$env:VC_TEST_MODE = "paper_1994"`. In PowerShell:

```powershell
$env:VC_TEST_MODE = "paper_1994"
python -m unittest discover -s tests -v
$env:VC_TEST_MODE = $null
```

The two 2025-specific tests are expected to fail in that mode because 1994
uses a different client-share format; the other tests should pass.
`VC_TEST_MODE` only selects the mode in the test copy and does not change
`app.py`.

### Random-guessing attack simulation

Run the available simulation with:

```powershell
python simulations/attacks/brute_force.py
```

It generates a challenge in an isolated temporary app/database, then measures
how often random image selections match the expected selections over one
million trials. It prints the counts and success rate to the console. This is
a random-guessing experiment, not a general-purpose penetration test or
security scanner; it reads the expected selections from the isolated database
as a research oracle, so the result is not an attacker-only success rate. An
example result is saved in `simulations/results/brute-force.txt`.
