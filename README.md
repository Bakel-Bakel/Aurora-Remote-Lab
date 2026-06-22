# Aurora Student Terminal

A web application that gives students an isolated terminal on a Yahboom ROSMASTER A1 robot. Students open a browser, log in, and get a full interactive shell inside a per-session Docker container on a robot — with ROS 2 pre-sourced and optional access to the live robot's ROS domain.

## Architecture

```
Browser (xterm.js)
  │  binary WebSocket (wss)
  ▼
Gateway (FastAPI + asyncssh)     — public-facing; auth, brokering, SSH bridge
  │  SSH over Tailscale/WireGuard
  ▼
Session container (sshd)       — ephemeral, one per student
  ▲
Robot-agent (FastAPI)          — private; spawns/destroys containers on demand
```

| Component | Where it runs | Purpose |
|-----------|---------------|---------|
| **gateway** | Cloud VM or campus server | Web UI, JWT auth, robot registry, WebSocket→SSH bridge |
| **robot-agent** | Each ROSMASTER A1 (systemd) | Registers with gateway, manages Docker session containers |
| **session-image** | Built on each robot | ROS 2 + sshd + `student` user for each session |

## Prerequisites

### Gateway server
- Ubuntu 22.04+ (or similar Linux)
- Python 3.10+ (3.11+ recommended)
- A public hostname or Tailscale Funnel for HTTPS/WSS
- [Tailscale](https://tailscale.com/) installed and joined to your tailnet

### Each robot (ROSMaster A1)
- Docker installed
- Python 3.8+
- Tailscale on the same tailnet as the gateway
- Confirm ROS distro: `ls /opt/ros` or `printenv ROS_DISTRO` (often `humble`)

---

## Quick start (local development)

Use this to verify the gateway UI and API on your laptop before deploying to production.

### 1. Clone and generate SSH keys

```bash
git clone <your-repo-url> aurora-remote-lab
cd aurora-remote-lab
bash scripts/gen-gateway-key.sh
```

This creates `gateway/keys/gateway` (private) and `gateway/keys/gateway.pub` (public).

### 2. Configure the gateway

```bash
cd gateway
cp .env.example .env
```

Edit `.env` for local dev:

```env
PUBLIC_WS_BASE=ws://localhost:8000
GATEWAY_KEY_PATH=keys/gateway
JWT_SECRET=dev-secret-change-in-production
JWT_TTL=43200
WS_TOKEN_TTL=60
ROBOT_SHARED_SECRET=dev-shared-secret
AGENT_PORT=9000
GATEWAY_USERS=student:student,alice:pass1
IDLE_TIMEOUT=900
MAX_LIFETIME=10800
ROBOT_DOMAIN_ID=0
SESSION_RECORDING=true
PIN_SSH_HOST_KEYS=true
```

### 3. Start the gateway

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Open http://localhost:8000 — log in with `student` / `student`.

> **Note:** Starting a session requires a running robot-agent and session containers. Without a robot, `/api/session` returns **503 no robot available**, which is expected.

---

## Production deployment

### Step 1 — Tailscale (gateway + every robot)

On **each machine**:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Record MagicDNS names (e.g. `gateway`, `a1-01`) or tailnet IPs (`100.x.y.z`):

```bash
tailscale status
```

Robots are **never** exposed to the public internet. Only the gateway is public (via Caddy, Funnel, or Cloudflare Tunnel).

---

### Step 2 — Deploy the gateway

```bash
cd gateway
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

bash ../scripts/gen-gateway-key.sh
cp .env.example .env
```

Edit `gateway/.env`:

| Variable | Description |
|----------|-------------|
| `PUBLIC_WS_BASE` | WebSocket base URL clients receive, e.g. `wss://gw.yourdomain.com` |
| `GATEWAY_KEY_PATH` | Path to gateway SSH private key (`keys/gateway`) |
| `JWT_SECRET` | Long random string for signing JWTs |
| `ROBOT_SHARED_SECRET` | Shared secret — **must match every robot-agent** |
| `GATEWAY_USERS` | Comma-separated `user:password` pairs |
| `ROBOT_MODE_USERS` | Optional comma-separated users allowed to use `robot` mode (empty = all users) |
| `AGENT_PORT` | Port robot-agents listen on (default `9000`) |
| `IDLE_TIMEOUT` | Seconds of no input before auto-teardown (default `900`) |
| `MAX_LIFETIME` | Hard session cap in seconds (default `10800`) |
| `ROBOT_DOMAIN_ID` | Live robot's `ROS_DOMAIN_ID` for `robot` mode |

Start the gateway (use systemd or a process manager in production):

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

#### HTTPS with Caddy

Edit `gateway/Caddyfile` with your domain, then:

```bash
# Install Caddy: https://caddyserver.com/docs/install
sudo caddy run --config Caddyfile
```

Point DNS `gw.yourdomain.com` → gateway public IP. Set `PUBLIC_WS_BASE=wss://gw.yourdomain.com`.

**No public IP?** Use [Tailscale Funnel](https://tailscale.com/kb/1223/tailscale-funnel/) or Cloudflare Tunnel and set `PUBLIC_WS_BASE` to the resulting `wss://` URL.

---

### Step 3 — Prepare each robot

Repeat on **every ROSMASTER A1**.

#### 3a. Install Docker

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
# Log out and back in for group membership
```

#### 3b. Confirm ROS distro and build session image

```bash
ls /opt/ros          # e.g. humble
cd session-image
docker build --build-arg ROS_DISTRO=humble -t aurora/session:latest .
```

> **Critical:** Match `ROS_DISTRO` to what's on the robot. Wrong distro → `ros2: command not found`.

#### 3c. Install and configure robot-agent

```bash
cd ../robot-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env
```

Edit `robot-agent/.env`:

| Variable | Description |
|----------|-------------|
| `GATEWAY_URL` | Gateway HTTPS URL, e.g. `https://gw.yourdomain.com` |
| `ROBOT_ID` | Unique ID, e.g. `a1-01` |
| `ROBOT_SHARED_SECRET` | Same as gateway |
| `TAILNET_HOST` | This robot's MagicDNS name or `100.x` IP |
| `CAPACITY` | Max concurrent sandbox sessions (2–4 on Jetson Nano) |
| `AGENT_BIND` | **Tailnet IP only** — not `0.0.0.0` |
| `AGENT_PORT` | Default `9000` |
| `IMAGE` | `aurora/session:latest` |

Find the tailnet IP:

```bash
tailscale ip -4
```

Test manually:

```bash
chmod +x run-agent.sh
./run-agent.sh
```

Verify health (from gateway or another tailnet machine):

```bash
curl http://100.x.y.z:9000/health
curl -X POST http://100.x.y.z:9000/session \
  -H "X-Agent-Secret: your-shared-secret" \
  -H "Content-Type: application/json" \
  -d '{"mode":"sandbox","domain_id":10,"authorized_key":"ssh-ed25519 AAAA..."}'
# Should return 401 without the secret header
```

#### 3d. Install as systemd service

Create a dedicated user (recommended):

```bash
sudo useradd -m -s /bin/bash aurora
sudo chown -R aurora:aurora /home/aurora/aurora-remote-lab
```

Edit paths in `robot-agent/systemd/aurora-robot-agent.service` if needed, then:

```bash
sudo cp systemd/aurora-robot-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now aurora-robot-agent
sudo systemctl status aurora-robot-agent
```

Confirm registration on the gateway:

```bash
curl https://gw.yourdomain.com/api/robots
# Should show your robot as online
```

---

### Step 4 — M0 smoke test (optional)

Before deploying Aurora, confirm browser→robot shell works on the robot:

```bash
bash scripts/smoke-ttyd.sh
# Open http://<robot-tailnet-ip>:7681 in a browser
```

This is throwaway validation only.

---

## Using the application

1. Open the gateway URL in a browser.
2. Log in with credentials from `GATEWAY_USERS`.
3. Choose a mode:
   - **Sandbox** (default): isolated network, unique `ROS_DOMAIN_ID`. Safe for many students. Cannot see live robot topics.
   - **Robot**: host networking + shared DDS domain. Single occupancy per robot. For supervised introspection only — not motor control.
4. Click **Start terminal session**.
5. Use the terminal normally: `ros2 topic list`, `vim`, `htop`, Ctrl-C, etc.
6. Close the tab or click **End session** — the container is destroyed within ~15 seconds.

---

## WebSocket protocol

Binary frames with a one-byte opcode prefix:

| Opcode | Direction | Payload | Meaning |
|--------|-----------|---------|---------|
| `0x00` | both | raw bytes | terminal data |
| `0x01` | client → server | JSON `{"cols":N,"rows":M}` | resize |
| `0x02` | server → client | JSON `{"msg":"..."}` | status notice |

---

## HTTP API summary

### Gateway (`/api`)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/login` | — | Returns JWT |
| POST | `/api/session` | Bearer | Creates session, returns `ws_url` |
| DELETE | `/api/session/{id}` | Bearer | Ends session |
| POST | `/api/robots/register` | secret in body | Agent registration |
| POST | `/api/robots/heartbeat` | secret in body | Agent heartbeat |
| GET | `/api/robots` | — | Debug: list robots |

### Robot-agent (tailnet only)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/session` | `X-Agent-Secret` | Spawn container |
| DELETE | `/session/{id}` | `X-Agent-Secret` | Destroy container |
| GET | `/health` | — | Robot status |

---

## Security model (v0.1)

- Students never hold SSH credentials; the gateway holds the keypair.
- Each session is a fresh container with CPU/memory/PID limits, dropped capabilities, and `no-new-privileges`.
- Gateway never gets host shell — only SSH into ephemeral containers.
- Robot-agent API is bound to the tailnet IP and requires `X-Agent-Secret`.
- Idle timeout + max lifetime + WebSocket close all trigger container teardown.
- Session PTY traffic can be recorded under `gateway/recordings/` when `SESSION_RECORDING=true`.
- SSH host keys are pinned under `gateway/known_hosts/` when `PIN_SSH_HOST_KEYS=true`.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| `503 no robot available` | No agent registered or heartbeat stale | Check `systemctl status aurora-robot-agent`, tailnet connectivity, `GATEWAY_URL` |
| `ros2: command not found` | Wrong ROS distro in session image | Rebuild with correct `--build-arg ROS_DISTRO=...` |
| `vim`/`htop` garbled | Resize not working | Ensure client sends `0x01` on open and window resize |
| Container leak after tab close | Bridge teardown failed | Check gateway logs; lifecycle task runs every 15s |
| Agent 401 | Secret mismatch | Align `ROBOT_SHARED_SECRET` on gateway and robot |
| Cannot reach agent API | Bound to wrong interface | Set `AGENT_BIND` to tailnet IP, not `0.0.0.0` |
| WebSocket fails behind proxy | Wrong `PUBLIC_WS_BASE` | Must be `wss://` matching your HTTPS front-end |

### Useful debug commands

```bash
# Gateway: list registered robots
curl https://gw.yourdomain.com/api/robots

# Robot: list running session containers
docker ps --filter name=aurora-session

# Robot agent logs
sudo journalctl -u aurora-robot-agent -f
```

---

## Repository layout

```
aurora-remote-lab/
  README.md
  AURORA_TERMINAL_SPEC.md
  gateway/           # Public web app + SSH bridge
  robot-agent/       # Per-robot container manager
  session-image/     # Docker image for student sessions
  scripts/           # Key generation, M0 smoke test
```

---

## Build milestones (reference)

| Milestone | Status | Description |
|-----------|--------|-------------|
| M0 | Script provided | Browser→robot smoke test via ttyd |
| M1 | — | Bare WS→SSH bridge (superseded by full stack) |
| M2 | Implemented | Auth, JWT, robot registry, session API |
| M3 | Implemented | Docker sessions, sandbox + robot modes |
| M4 | Implemented | Idle/lifetime teardown, host-key pinning, session recording |

See `AURORA_TERMINAL_SPEC.md` for the full implementation brief and acceptance criteria.

---

## Acceptance checklist

- [ ] Keystrokes echo; command output renders correctly
- [ ] Window resize works (`vim`, `htop`)
- [ ] Binary-safe output (`ls --color`, `cat` binary files)
- [ ] Ctrl-C interrupts running commands
- [ ] Tab close tears down container within ~15s
- [ ] Idle timeout destroys abandoned sessions
- [ ] `ros2 topic list` works (ROS sourced in `.bashrc`)
- [ ] Two sandbox students get isolated ROS domains
- [ ] Robot mode is single-occupancy
- [ ] Agent API returns 401 without secret; unreachable off tailnet
