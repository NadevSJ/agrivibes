# Deploying AgriVibe on AWS EC2

How the live site runs, and how to build it again from nothing. There are no keys and no server address in this file: the keys live only in the server's `.env`, and the address only in my submission. The containers and how they connect are drawn in [architecture.md](architecture.md).

## What runs where

| Part                       | Choice                                                                                 | Why                                                                                                       |
| -------------------------- | -------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Region                     | ap-southeast-2 (Asia Pacific, Sydney)                                                  | The one region my AWS Free plan account allows; the Pinecone index stays in us-east-1, reached over HTTPS |
| Server                     | One EC2 instance: Ubuntu Server 24.04 LTS, c7i-flex.large (2 vCPUs, 4 GiB), 20 GiB gp3 | Enough to build and run four containers                                                                   |
| Containers                 | frontend, backend, fieldsat and market, with Docker Compose                            | The same compose.yaml as on my laptop and in CI                                                           |
| Public port                | 7860, the frontend only                                                                | The backend has no login, so it must never be public                                                      |
| Security group agrivibe-sg | TCP 22 from my IP; TCP 7860 from anywhere                                              | Nothing else is open                                                                                      |
| Secrets                    | `.env` next to compose.yaml, on the server only                                        | Never in Git, never in an image                                                                           |

## 1. Create the server

1. EC2, Launch instances, in ap-southeast-2 (Sydney). Name: agrivibe. Image: Ubuntu Server 24.04 LTS, 64-bit (x86). Instance type: c7i-flex.large.
2. Key pair: create agrivibe, ED25519, .pem. It stays in `.ssh` on my laptop, readable by me only.
3. Network settings, Edit: create the security group agrivibe-sg, with SSH from My IP and Custom TCP 7860 from Anywhere.
4. Storage: 20 GiB gp3. Launch.

## 2. Connect from Windows

```powershell
icacls $HOME\.ssh\agrivibe.pem /inheritance:r
icacls $HOME\.ssh\agrivibe.pem /grant:r "$($env:USERNAME):(R)"
ssh -o ServerAliveInterval=30 -i $HOME\.ssh\agrivibe.pem ubuntu@SERVER-ADDRESS
```

The first two lines leave the key readable by me only, which `ssh` requires. `ServerAliveInterval=30` keeps a quiet session from dropping. The first time, `ssh` asks whether to trust the server: I type `yes`.

## 3. Install Docker Engine and the Compose plugin

From Docker's official guide for Ubuntu:

```bash
sudo apt update
sudo apt install ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
sudo apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
```

Then log out and in again, so `docker` works without sudo.

## 4. The code and the secrets

```bash
git clone https://github.com/NadevSJ/agrivibes.git
cd agrivibes
cp .env.example .env
nano .env
git check-ignore -v .env
```

`.env` holds OPENAI_API_KEY (the STEM Link course key, which my mentor confirmed for the server and CI), OPENAI_MODERATION_API_KEY (my own key, made only for the moderation check, which my mentor allowed on 10 December), PINECONE_API_KEY, COPERNICUS_CLIENT_ID, COPERNICUS_CLIENT_SECRET, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, MODERATION=true and FRONTEND_PORT=7860. SPECIALIST_TIMEOUT_S and TOOL_CACHE_TTL_S keep their defaults. The last command proves Git ignores the file.

| Container | Reads `.env`?     | What it uses from it                                                                                                          |
| --------- | ----------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| backend   | Yes               | The OpenAI, Pinecone and Langfuse keys, my moderation key and MODERATION                                                      |
| fieldsat  | Yes               | The two Copernicus values                                                                                                     |
| market    | No: no `env_file` | Nothing: it needs no keys                                                                                                     |
| frontend  | No: no `env_file` | Nothing: compose.yaml gives it the backend's address, its mode (`lesson2`, as the demo farmer, farmer-001) and its time limit |

FRONTEND_PORT is read by Compose itself, for the published port: `${FRONTEND_PORT:-7860}`.

## 5. Start

```bash
docker compose up -d --build
docker compose ps
```

All four containers must say `(healthy)`. Compose starts them in order: fieldsat and market first, the backend once both are healthy, then the frontend once the backend is healthy. Only the frontend lists a published port, `0.0.0.0:7860->7860/tcp` and `[::]:7860->7860/tcp`; the others show only their own port, such as `8000/tcp`. The backend's COMMAND starts with `python /app/ssm_env.py`: a small wrapper that would load the keys from AWS SSM Parameter Store if `SSM_PREFIX` were set. On this server it is not set, so the wrapper just starts uvicorn, and the keys come from `.env`.

Then I open the site in a private window, at the server's address on port 7860, and ask one question, such as "What is the urea rate for Bg 352?".

## 6. Update after a merge

```mermaid
flowchart LR
  pr["A pull request into main<br/>on my fork"] --> ci{"CI runs only<br/>the workflows whose<br/>folders changed"}
  ci -->|"backend/"| be["Backend: ruff, a key scan,<br/>pytest, and the eval gate<br/>when backend/src or<br/>backend/evals changed"]
  ci -->|"frontend/"| fe["Frontend:<br/>ruff and pytest"]
  ci -->|"fieldsat/ or market/"| mcp["FieldSat or Market:<br/>ruff and pytest"]
  ci -->|"compose.yaml, a Dockerfile,<br/>pyproject.toml or uv.lock"| cb["Compose build"]
  ci -->|"README.md or docs/ only"| none["No checks"]
  be --> merge["Merge, once<br/>every check is green"]
  fe --> merge
  mcp --> merge
  cb --> merge
  none --> docs["Merge. No server update:<br/>no container changed"]
  merge --> pull["On the server:<br/>git pull"]
  pull --> up["docker compose<br/>up -d --build<br/>rebuilds and restarts<br/>only what changed"]
  up --> ps["docker compose ps:<br/>all four healthy"]
  ps --> ask["One question<br/>on the live site"]
```

```bash
cd ~/agrivibes
git pull
docker compose up -d --build
docker compose ps
```

Then I ask one question on the live site. The server only ever runs main.

- **Only what changed is rebuilt.** On 15 December, after the frontend fix in pull request #32, only the frontend container was created again; the other three kept running.
- **A docs-only merge needs no update.** It changes no container, so the server can wait for the next code change: one `git pull` then brings in both.
- **Until the viva, the server stays as it is:** no reboot, no `apt upgrade` and no `do-release-upgrade`, even when the login message says "System restart required"; no `docker compose down`; and never a new open port, nor port 22 open to anywhere.

## 7. Production settings (Part C)

- No auto-reload: the backend's Dockerfile runs uvicorn without `--reload`, with one worker (`--workers 1`), because conversations live in that process's memory.
- `LANGFUSE_ENVIRONMENT=production`: compose.yaml sets it for the backend, unless `.env` says otherwise, so live traces stay apart from my laptop's development traces.
- No reverse proxy or load balancer sits in front, so there is no proxy timeout to set. The frontend waits up to 180 seconds for the backend (`AGRIVIBE_TIMEOUT` in compose.yaml).
- `MODERATION=true`: input moderation is on. The course key gets 403 Forbidden from OpenAI's moderation model, so the check uses its own key, `OPENAI_MODERATION_API_KEY`: my own key, made only for moderation, as my mentor allowed on 10 December. Without it, the guardrail fails open, visibly: the chat still answers and the trace records `moderation_unavailable`.
- Every container runs as a non-root user, `app`, has a health check, and restarts unless I stop it (`restart: unless-stopped`).
- Plain HTTP on port 7860, with no domain and no certificate. That is enough for the course demo; a real launch would put HTTPS in front.

## 8. Cost guards

- OpenAI: every model call uses the STEM Link course key. STEM Link manages its allowance, so my mentor confirmed I need no spending limit of my own. I keep its use lean: the site's address is only in my submission, each turn is capped at 12 model calls and 10 tool calls, the cache answers repeated lookups, and CI's eval gate runs only when the agent or the evals change. The moderation check alone uses my own key: OpenAI does not charge for moderation.
- AWS: a monthly cost budget of $10 that emails me at 85% and 100%, or when the forecast passes it.
- A free-tier-eligible instance type.

## 9. Troubleshooting

| What I see                                                                                         | What I do                                                                                                                                                              |
| -------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ssh: connect to host … Connection timed out`                                                      | My home IP changed: set the SSH rule's source to My IP again                                                                                                           |
| `docker compose ps` says `(health: starting)`                                                      | Normal for the first seconds: each health check waits 10 to 30 seconds before it counts. I wait 30 seconds and run it again                                            |
| fieldsat restarts again and again                                                                  | A Copernicus value is missing from `.env`: `docker compose logs fieldsat --since 10m` shows `COPERNICUS_CLIENT_ID and COPERNICUS_CLIENT_SECRET are required.`          |
| The backend is unhealthy                                                                           | `docker compose logs backend --since 10m`: `Field required` names the missing setting                                                                                  |
| `moderation failed, message let through: Error code: 403` in the backend logs                      | The check used the course key: `OPENAI_MODERATION_API_KEY` is missing or misspelled in `.env`. I fix the line with nano, then run `docker compose up -d`               |
| `moderation failed, message let through: Error code: 401` in the backend logs                      | My moderation key is wrong, deleted, or not allowed to call moderation: I check it on my OpenAI API keys page, fix the line in `.env`, then run `docker compose up -d` |
| The chat page says "Backend offline", or "AgriVibe's advisory service is not reachable right now." | `docker compose ps`, then `docker compose start backend`                                                                                                               |
| No data from Market, and "Not available for this answer: the price data."                          | The market container stopped: `docker compose start market`. The next price question gets prices again, with no backend restart                                        |
| Every answer fails with an OpenAI error, such as 429 or “You have no credits remaining”            | The course key's shared allowance, as on the morning of 15 December: I tell my mentor, wait, and never swap in another key without asking                              |
| A stopped server's data still appears in an answer                                                 | The cache answered from memory, as designed, for up to 10 minutes: `docker compose restart backend` empties it before I show a failure                                 |

## 10. Teardown, after the viva

1. `docker compose down` on the server.
2. EC2: terminate the instance agrivibe. Terminate, not stop: a stopped instance keeps its disk, and the disk costs money. The disk goes with the instance, and the server's `.env` with it.
3. Delete the key pair agrivibe and the security group agrivibe-sg.
4. Delete agrivibe.pem from my laptop.
5. Remove the course key from my fork's GitHub Secrets and from my laptop's `.env` files: it is for course work only.
6. Delete my own key agrivibe-moderation on my OpenAI API keys page, and remove its line from my laptop's `.env` files.
7. A day later, check Billing: nothing running, nothing charging.
