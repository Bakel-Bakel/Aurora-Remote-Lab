# Aurora Student Terminal — Build Specification

A web application that gives students an isolated terminal on a Yahboom ROSMASTER A1
robot. Students open a webapp, type into a terminal, and commands execute on the robot.

This document is the implementation brief. Build it milestone by milestone (M0 to M4).
Each milestone is independently testable. Do not skip ahead: M1 proves the data path
before any auth or container logic is added.

---

## 1. System overview

There are **two deployable programs** plus **one container image**:

1. **`gateway`** — runs on a small cloud VM or a campus server. Serves the webapp,
   authenticates students, brokers robots, and bridges each browser terminal to an SSH
   session inside a container on a robot. This is the only public-facing surface.

2. **`robot-agent`** — runs on every ROSMASTER A1 as a systemd service. Registers the
   robot with the gateway, sends heartbeats, and spawns/destroys per-session Docker
   containers on demand. Reachable only over the private tunnel.

3. **`session-image`** — a Docker image built on each robot. Each student session runs in
   a fresh container from this image, with ROS 2 sourced, a non-root `student` user, an
   SSH server, resource limits, and a scoped ROS domain.

### Data path (one keystroke, end to end)

```
Browser (xterm.js)
  │  binary WebSocket frame, over TLS (wss)
  ▼
Gateway (FastAPI + asyncssh)        relays raw bytes, never parses commands
  │  SSH channel, over the Tailscale/WireGuard tunnel
  ▼
Robot host (sshd of a session container, on a mapped port)
  │  pseudo-terminal (PTY): echo, line buffering, signals
  ▼
bash inside the session container   parses on Enter, then executes
```

Output returns along the same path in reverse. The connection is opened once per session
and stays open; it is a continuous two-way byte stream, not a request/response per command.

### Why the robot needs its own program

The gateway cannot safely manage Docker on the robot over SSH (it would need host shell
access and Docker socket permissions). Instead the `robot-agent` owns container lifecycle
locally. The gateway only ever SSHes into ephemeral session containers, never the host.
This keeps host access off the gateway entirely and gives clean per-student isolation.

---

## 2. Repository structure

Create a monorepo:

```
aurora-terminal/
  README.md
  AURORA_TERMINAL_SPEC.md          # this file

  gateway/
    pyproject.toml
    app/
      main.py                      # FastAPI app: mounts routers + static files
      config.py                    # settings loaded from env
      models.py                    # pydantic models + in-memory stores
      auth.py                      # login + JWT issue/verify
      broker.py                    # robot registry + session allocation
      ssh_bridge.py                # asyncssh PTY bridge (the crux)
      ws.py                        # /ws/terminal/{session_id} endpoint
      api.py                       # REST: login, session, robots
      lifecycle.py                 # idle/lifetime teardown background task
    static/
      index.html                   # login + terminal page
      terminal.js                  # xterm.js client + WS protocol
      style.css
    keys/                          # gateway SSH keypair (gitignored)
    Caddyfile
    .env.example

  robot-agent/
    pyproject.toml
    agent/
      main.py                      # FastAPI app: session API + register loop
      config.py
      docker_sessions.py           # spawn/destroy containers via docker SDK
      register.py                  # registration + heartbeat to gateway
    systemd/
      aurora-robot-agent.service
    .env.example

  session-image/
    Dockerfile
    entrypoint.sh

  scripts/
    gen-gateway-key.sh
    smoke-ttyd.sh
```

---

## 3. Tech stack

**Gateway**
- Python 3.11+, FastAPI, uvicorn
- `asyncssh` (SSH bridge), `pyjwt` (auth), `pydantic` / `pydantic-settings` (config)
- Frontend: vanilla `@xterm/xterm` + `@xterm/addon-fit` via ES modules (no build step).
  A React app is fine later; keep v0.1 dependency-light.
- Caddy in front for automatic HTTPS.

**Robot-agent**
- Python 3.8+ (whatever ships on the Jetson), FastAPI, uvicorn
- `docker` (Docker SDK for Python), `httpx` (heartbeat to gateway)

**Session image**
- Base `ros:${ROS_DISTRO}` (multi-arch, includes arm64 for Jetson). Default `humble`.
  **Confirm the A1's actual ROS distro and match it — see Gotchas.**

**Transport / network**
- Tailscale (WireGuard mesh) connecting the gateway and all robots on one tailnet.

**State**
- In-memory dicts for v0.1. Note in code where Redis/Postgres would replace them.

---

## 4. The WebSocket protocol

The terminal stream carries two kinds of message. Use **binary frames** with a one-byte
opcode prefix. Terminal data stays raw bytes (no base64, no UTF-8 assumptions); control
messages are small JSON.

| Opcode | Direction | Payload | Meaning |
|--------|-----------|---------|---------|
| `0x00` | both | raw bytes | terminal data (keystrokes one way, output the other) |
| `0x01` | client → server | JSON `{"cols":N,"rows":M}` | terminal resize |
| `0x02` | server → client | JSON `{"msg":"..."}` | optional status/error notice |

Rules:
- Client sends `0x01` resize immediately on open, and on every container/window resize.
- Server forwards `0x00` payloads straight to the PTY stdin; forwards PTY output back as
  `0x00`. Never inspect or rewrite terminal bytes.
- `0x01` resize calls `change_terminal_size` on the SSH process (critical — without it,
  editors and `htop` render as garbage).

---

## 5. HTTP API contracts

### Gateway REST (`/api`)

```
POST /api/login
  body:  { "username": str, "password": str }
  200:   { "token": str }                       # JWT, expires per JWT_TTL
  401:   { "detail": "invalid credentials" }

POST /api/session                                # Bearer token required
  body:  { "mode": "sandbox" | "robot" }         # default "sandbox"
  200:   { "session_id": str, "ws_url": str }    # ws_url includes ?token=<short-lived>
  503:   { "detail": "no robot available" }

DELETE /api/session/{session_id}                 # Bearer token required
  200:   { "ok": true }

POST /api/robots/register                        # called by robot-agent
  body:  { "robot_id": str, "tailnet_host": str, "capacity": int, "secret": str }
  200:   { "ok": true }

POST /api/robots/heartbeat                        # called by robot-agent, every ~10s
  body:  { "robot_id": str, "active": int, "secret": str }
  200:   { "ok": true }

GET  /api/robots                                 # admin/debug
  200:   [ { robot_id, tailnet_host, capacity, active, online, last_heartbeat } ]
```

### Gateway WebSocket

```
GET /ws/terminal/{session_id}?token=<short-lived-jwt>
  Upgrades to WebSocket. Validates token + session ownership, then runs the SSH bridge.
```

### Robot-agent REST (bound to the tailnet interface only, protected by shared secret)

```
POST /session
  headers: X-Agent-Secret: <ROBOT_SHARED_SECRET>
  body:  { "mode": "sandbox"|"robot", "domain_id": int, "authorized_key": str,
           "cpus": float?, "mem": str? }
  200:   { "container_id": str, "port": int }     # port = host port to SSH into
  409:   { "detail": "at capacity" }

DELETE /session/{container_id}
  headers: X-Agent-Secret: <ROBOT_SHARED_SECRET>
  200:   { "ok": true }

GET /health
  200:   { "robot_id": str, "active": int, "capacity": int }
```

---

## 6. Data models (gateway, in-memory for v0.1)

```python
# models.py
from dataclasses import dataclass, field
from time import time

@dataclass
class Robot:
    robot_id: str
    tailnet_host: str           # e.g. "a1-01" (Tailscale MagicDNS) or 100.x IP
    capacity: int               # max concurrent sandbox sessions
    active: int = 0
    last_heartbeat: float = field(default_factory=time)
    @property
    def online(self) -> bool:
        return (time() - self.last_heartbeat) < 30

@dataclass
class Session:
    session_id: str
    user: str
    robot_id: str
    container_id: str
    host: str                   # robot tailnet host
    port: int                   # SSH port of the session container
    mode: str                   # "sandbox" | "robot"
    created_at: float = field(default_factory=time)
    last_active: float = field(default_factory=time)

ROBOTS: dict[str, Robot] = {}     # robot_id -> Robot
SESSIONS: dict[str, Session] = {} # session_id -> Session
# Replace both with Redis/Postgres for multi-gateway or persistence.
```

---

## 7. Component specs

### 7.1 Gateway — SSH bridge (`ssh_bridge.py`)

This is the heart of the system. Implement it exactly as below. It handles binary framing,
resize, raw bytes, and clean teardown of both directions plus the SSH connection.

```python
import asyncio, contextlib, json
import asyncssh
from fastapi import WebSocket
from starlette.websockets import WebSocketState

DATA, RESIZE, NOTICE = 0x00, 0x01, 0x02

async def run_bridge(ws: WebSocket, host: str, port: int, key_path: str,
                     username: str = "student", cols: int = 80, rows: int = 24,
                     on_activity=None):
    conn = await asyncssh.connect(
        host, port=port, username=username, client_keys=[key_path],
        known_hosts=None,            # v0.1 only; pin host keys in production
    )
    proc = await conn.create_process(
        term_type="xterm-256color",
        term_size=(cols, rows),
        encoding=None,               # raw bytes, NOT text
        stdin=asyncssh.PIPE,
    )

    async def pty_to_ws():
        with contextlib.suppress(asyncssh.misc.ConnectionLost, asyncio.CancelledError):
            while not proc.stdout.at_eof():
                data = await proc.stdout.read(4096)
                if not data:
                    break
                await ws.send_bytes(bytes([DATA]) + data)

    async def ws_to_pty():
        with contextlib.suppress(Exception):
            while True:
                msg = await ws.receive_bytes()
                if not msg:
                    continue
                op, payload = msg[0], msg[1:]
                if op == DATA:
                    proc.stdin.write(payload)
                    if on_activity:
                        on_activity()
                elif op == RESIZE:
                    d = json.loads(payload.decode())
                    proc.change_terminal_size(d["cols"], d["rows"])

    t1 = asyncio.create_task(pty_to_ws())
    t2 = asyncio.create_task(ws_to_pty())
    try:
        await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in (t1, t2):
            t.cancel()
        proc.close()
        conn.close()
        with contextlib.suppress(Exception):
            await conn.wait_closed()
        if ws.application_state == WebSocketState.CONNECTED:
            await ws.close()
```

### 7.2 Gateway — WebSocket endpoint (`ws.py`)

```python
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from .models import SESSIONS
from .auth import verify_ws_token
from .ssh_bridge import run_bridge
from .config import settings
from .broker import teardown_session
from time import time

router = APIRouter()

@router.websocket("/ws/terminal/{session_id}")
async def terminal(ws: WebSocket, session_id: str, token: str = ""):
    user = verify_ws_token(token)                 # raises/closes on bad token
    sess = SESSIONS.get(session_id)
    if not sess or sess.user != user:
        await ws.close(code=4403); return
    await ws.accept()
    def mark_active(): sess.last_active = time()
    try:
        await run_bridge(ws, sess.host, sess.port, settings.gateway_key_path,
                         on_activity=mark_active)
    except WebSocketDisconnect:
        pass
    finally:
        await teardown_session(session_id)        # destroy the container, free the slot
```

### 7.3 Gateway — broker (`broker.py`)

Responsibilities: pick a free robot, ask its agent to spawn a container, record the
session; on teardown, ask the agent to destroy the container and free the slot.

```python
import httpx, secrets
from pathlib import Path
from .models import ROBOTS, SESSIONS, Session
from .config import settings

def pick_robot(mode: str):
    for r in ROBOTS.values():
        if not r.online:
            continue
        if mode == "robot" and r.active > 0:      # robot mode is single-occupancy
            continue
        if r.active < r.capacity:
            return r
    return None

def _domain_id_for(robot, mode) -> int:
    # sandbox: unique per session within a band; robot: must match the robot's live domain
    return settings.robot_domain_id if mode == "robot" else (10 + robot.active)

async def create_session(user: str, mode: str):
    robot = pick_robot(mode)
    if robot is None:
        return None
    robot.active += 1                              # reserve the slot
    try:
        pub = Path(settings.gateway_key_path + ".pub").read_text().strip()
        async with httpx.AsyncClient(timeout=30) as c:
            resp = await c.post(
                f"http://{robot.tailnet_host}:{settings.agent_port}/session",
                headers={"X-Agent-Secret": settings.robot_shared_secret},
                json={"mode": mode, "domain_id": _domain_id_for(robot, mode),
                      "authorized_key": pub},
            )
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        robot.active -= 1                          # release on failure
        raise
    sid = secrets.token_urlsafe(12)
    SESSIONS[sid] = Session(sid, user, robot.robot_id, data["container_id"],
                            robot.tailnet_host, data["port"], mode)
    return sid

async def teardown_session(session_id: str):
    sess = SESSIONS.pop(session_id, None)
    if not sess:
        return
    robot = ROBOTS.get(sess.robot_id)
    with contextlib.suppress(Exception):
        async with httpx.AsyncClient(timeout=15) as c:
            await c.delete(
                f"http://{sess.host}:{settings.agent_port}/session/{sess.container_id}",
                headers={"X-Agent-Secret": settings.robot_shared_secret},
            )
    if robot and robot.active > 0:
        robot.active -= 1
```
(Add `import contextlib` at the top.)

### 7.4 Gateway — auth (`auth.py`)

v0.1 auth is intentionally simple and pluggable. Ship a working version:
- Users come from an env-configured map (`GATEWAY_USERS="alice:pass1,bob:pass2"`) or a
  single classroom passcode. Hash with `bcrypt` if you want; plaintext-in-env is acceptable
  for v0.1 behind a TODO to move to a real user store.
- `POST /api/login` verifies and returns a JWT (`sub=username`, `exp` per `JWT_TTL`).
- WS uses a separate short-lived token (60s) minted when `/api/session` is called, passed
  as `?token=`, so the long-lived JWT never rides in a URL.
- Implement `issue_token(user)`, `verify_token(token) -> user`, `issue_ws_token(session_id,
  user)`, `verify_ws_token(token) -> user` with `pyjwt`.

### 7.5 Gateway — REST (`api.py`)

Implement the contracts in section 5. `/api/session` calls `broker.create_session`, then
builds `ws_url = f"{settings.public_ws_base}/ws/terminal/{sid}?token={ws_token}"`. The robot
register/heartbeat endpoints validate `secret == settings.robot_shared_secret` and update
`ROBOTS`.

### 7.6 Gateway — lifecycle (`lifecycle.py`)

A background task (start it in `main.py` via FastAPI lifespan) that every ~15s scans
`SESSIONS` and tears down any where `now - last_active > IDLE_TIMEOUT` or
`now - created_at > MAX_LIFETIME`. This prevents leaked containers, which is the failure
mode that kills a class on a small Jetson.

### 7.7 Gateway — frontend (`static/terminal.js`)

```js
import { Terminal } from "https://esm.sh/@xterm/xterm@5";
import { FitAddon } from "https://esm.sh/@xterm/addon-fit@0.10";

const DATA = 0x00, RESIZE = 0x01;
const enc = new TextEncoder();

export function openTerminal(wsUrl, mountEl) {
  const term = new Terminal({ cursorBlink: true, fontFamily: "monospace", fontSize: 14 });
  const fit = new FitAddon();
  term.loadAddon(fit);
  term.open(mountEl);
  fit.fit();

  const ws = new WebSocket(wsUrl);
  ws.binaryType = "arraybuffer";

  const send = (op, bytes) => {
    const out = new Uint8Array(bytes.length + 1);
    out[0] = op; out.set(bytes, 1);
    if (ws.readyState === WebSocket.OPEN) ws.send(out);
  };
  const sendResize = () =>
    send(RESIZE, enc.encode(JSON.stringify({ cols: term.cols, rows: term.rows })));

  ws.onopen = () => { sendResize(); term.focus(); };
  term.onData((d) => send(DATA, enc.encode(d)));
  ws.onmessage = (e) => {
    const buf = new Uint8Array(e.data);
    if (buf[0] === DATA) term.write(buf.slice(1));   // xterm.write accepts Uint8Array
  };
  ws.onclose = () => term.write("\r\n[session ended]\r\n");

  new ResizeObserver(() => { fit.fit(); sendResize(); }).observe(mountEl);
  return { term, ws };
}
```

`index.html` provides: a login form that POSTs to `/api/login` and stores the JWT, a "Start
session" button that POSTs to `/api/session` (with the mode), and on success calls
`openTerminal(ws_url, document.getElementById("terminal"))`. Include the xterm stylesheet:
`<link rel="stylesheet" href="https://esm.sh/@xterm/xterm@5/css/xterm.css">`.

### 7.8 Robot-agent — container lifecycle (`docker_sessions.py`)

```python
import docker, secrets, socket
from .config import settings

client = docker.from_env()
RUNNING: dict[str, int] = {}   # container_id -> host_port

def _free_port() -> int:
    s = socket.socket(); s.bind(("", 0)); p = s.getsockname()[1]; s.close(); return p

def active_count() -> int:
    return len(RUNNING)

def start_session(mode: str, domain_id: int, authorized_key: str,
                  cpus: float = 1.5, mem: str = "1g") -> dict:
    if active_count() >= settings.capacity:
        raise RuntimeError("at capacity")
    name = f"aurora-session-{secrets.token_hex(4)}"
    port = _free_port()
    common = dict(
        detach=True, remove=True, name=name,
        nano_cpus=int(cpus * 1e9), mem_limit=mem, pids_limit=256,
        cap_drop=["ALL"], cap_add=["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE"],
        security_opt=["no-new-privileges"],
        tmpfs={"/home/student": "rw,size=256m", "/tmp": "rw,size=64m"},
    )
    env = {"ROS_DOMAIN_ID": str(domain_id), "AUTHORIZED_KEY": authorized_key,
           "SSHD_PORT": str(port)}
    if mode == "robot":
        # joins the robot's DDS domain; single occupancy, instructor-gated.
        # host networking means sshd binds the chosen port on the host directly.
        c = client.containers.run(settings.image, network_mode="host",
                                  environment=env, **common)
    else:
        # sandbox: isolated network, container sshd:22 mapped to host `port`.
        env["SSHD_PORT"] = "22"
        c = client.containers.run(settings.image, ports={"22/tcp": port},
                                  environment=env, **common)
    RUNNING[c.id] = port
    return {"container_id": c.id, "port": port}

def stop_session(container_id: str):
    RUNNING.pop(container_id, None)
    with __import__("contextlib").suppress(Exception):
        client.containers.get(container_id).remove(force=True)
```

### 7.9 Robot-agent — registration (`register.py`)

On startup and then every ~10s, POST to the gateway:
- once: `/api/robots/register` with `robot_id`, `tailnet_host`, `capacity`, `secret`
- loop: `/api/robots/heartbeat` with `robot_id`, `active` (= `active_count()`), `secret`

`tailnet_host` is the robot's Tailscale MagicDNS name (e.g. `a1-01`) or `100.x` IP. Get it
from config or `tailscale status --json`.

### 7.10 Robot-agent — app (`main.py`)

FastAPI app exposing the agent REST (section 5), bound to the **tailnet interface only**
(`uvicorn --host <tailnet-ip>`), every route guarded by the `X-Agent-Secret` header. Start
the registration/heartbeat loop in the lifespan handler.

### 7.11 Session image (`session-image/Dockerfile`)

```dockerfile
ARG ROS_DISTRO=humble
FROM ros:${ROS_DISTRO}
ARG ROS_DISTRO
ENV ROS_DISTRO=${ROS_DISTRO}

RUN apt-get update && apt-get install -y --no-install-recommends \
        openssh-server nano vim less iproute2 iputils-ping python3-pip \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash student
# To allow students to apt-install inside their sandbox, uncomment (breaks immutability):
# RUN echo 'student ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/student

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
```

### 7.12 Session image (`session-image/entrypoint.sh`)

```bash
#!/usr/bin/env bash
set -e
: "${SSHD_PORT:=22}"
: "${ROS_DOMAIN_ID:=0}"

# Inject the gateway's public key for the student user (passed at run time).
mkdir -p /home/student/.ssh
printf '%s\n' "${AUTHORIZED_KEY}" > /home/student/.ssh/authorized_keys
chown -R student:student /home/student/.ssh
chmod 700 /home/student/.ssh
chmod 600 /home/student/.ssh/authorized_keys

# Make sure ROS is sourced for every shell (otherwise `ros2` is "command not found").
if ! grep -q 'setup.bash' /home/student/.bashrc; then
  cat >> /home/student/.bashrc <<EOF
source /opt/ros/${ROS_DISTRO}/setup.bash
[ -f /ws/install/setup.bash ] && source /ws/install/setup.bash
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID}
EOF
fi

ssh-keygen -A
mkdir -p /run/sshd
exec /usr/sbin/sshd -D -p "${SSHD_PORT}" \
  -o PasswordAuthentication=no -o PermitRootLogin=no
```

---

## 8. Security model (v0.1)

- **No anonymous access.** Students log in; the SSH key lives on the gateway, never the
  client. Students only ever drive a terminal, they never hold credentials.
- **Per-session container.** Every session is a fresh container with CPU, memory, and PID
  limits, dropped capabilities, and `no-new-privileges`. Students cannot see each other's
  filesystem or processes.
- **Two ROS modes:**
  - `sandbox` (default): isolated network, its own `ROS_DOMAIN_ID`. Students learn ROS 2
    against nodes they launch themselves. Safe for many concurrent students. Cannot see the
    live robot's topics.
  - `robot` (opt-in, instructor-gated, single occupancy): host networking + the robot's DDS
    domain, so the session can introspect the real robot. Hardware access (cameras, lidar,
    motors via `--device`) and actuator command topics are **out of scope for v0.1** and
    must stay gated. Do not wire `/cmd_vel` to student sessions by default.
- **Gateway never gets host shell.** It only SSHes into ephemeral containers.
- **Agent is private.** Bound to the tailnet, every call requires the shared secret.
- **Teardown is enforced** by both WS close and the idle/lifetime background task.

Hardening to add in M4: pin SSH host keys (drop `known_hosts=None`), per-session keypairs,
read-only rootfs (needs care with sshd), session recording (log the PTY byte stream per
session for replay/audit), real user store, secrets via a manager not env files.

---

## 9. Build milestones

Implement and test in order. Do not add auth or containers before M1 passes.

- **M0 — Smoke test (no code).** Run `scripts/smoke-ttyd.sh` on one robot, open it in a
  browser over Tailscale. Confirms browser-terminal-to-robot-shell works end to end.
  Throwaway.
- **M1 — Bare bridge.** Frontend + gateway WS bridge that SSHes into **one hardcoded robot
  host user** (no auth, no broker, no containers). Verify keystrokes, output, resize
  (open `vim`), Ctrl-C, and clean teardown on tab close.
- **M2 — Auth + broker.** Add login/JWT, the robot registry, `/api/session`, and the
  robot-agent register/heartbeat loop. Still SSH into a host user. Verify a student gets
  routed to an online robot and rejected with 503 when none are free.
- **M3 — Containers + modes.** Agent spawns/destroys session containers; gateway SSHes into
  the container port. Implement `sandbox` and `robot` modes and ROS sourcing. Verify two
  students get two containers and cannot see each other's ROS topics in sandbox mode.
- **M4 — Hardening.** Idle/lifetime teardown, host-key pinning, session recording, tighter
  limits, secrets management.

---

## 10. Setup and deployment

### 10.1 Tailscale (both sides)

On the gateway and every robot:
```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```
Note each machine's MagicDNS name (e.g. `gateway`, `a1-01`, `a1-02`). The agent reports its
name to the gateway; the gateway uses it as the SSH/agent host. No robot is ever exposed to
the public internet.

### 10.2 Gateway

```bash
cd gateway
python -m venv .venv && source .venv/bin/activate
pip install -e .                         # or: uv sync

bash ../scripts/gen-gateway-key.sh       # creates keys/gateway and keys/gateway.pub
cp .env.example .env                      # then edit (see section 11)

uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Put Caddy in front for HTTPS. `gateway/Caddyfile`:
```
gw.yourdomain.com {
    reverse_proxy localhost:8000
}
```
Point a DNS A record at the gateway's public IP, then `caddy run`. If the gateway has no
public IP, expose it with Tailscale Funnel or a Cloudflare Tunnel instead, and set
`PUBLIC_WS_BASE` accordingly (`wss://...`).

### 10.3 Robot (repeat per A1)

```bash
# 1. Docker
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER   # re-login after this

# 2. Build the session image (CONFIRM the ROS distro first — see Gotchas)
cd session-image
docker build --build-arg ROS_DISTRO=humble -t aurora/session:latest .

# 3. Robot-agent
cd ../robot-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env             # edit: GATEWAY_URL, ROBOT_ID, ROBOT_SHARED_SECRET,
                                 #       TAILNET_HOST, CAPACITY, AGENT_BIND (tailnet IP)

# 4. Install as a service
sudo cp systemd/aurora-robot-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now aurora-robot-agent
```

`systemd/aurora-robot-agent.service` (template — adjust paths/user):
```ini
[Unit]
Description=Aurora Robot Agent
After=network-online.target docker.service tailscaled.service
Wants=network-online.target

[Service]
User=aurora
WorkingDirectory=/home/aurora/aurora-terminal/robot-agent
EnvironmentFile=/home/aurora/aurora-terminal/robot-agent/.env
ExecStart=/home/aurora/aurora-terminal/robot-agent/.venv/bin/uvicorn agent.main:app --host ${AGENT_BIND} --port ${AGENT_PORT}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Bind the agent to the tailnet IP (`AGENT_BIND`), not `0.0.0.0`, so the session API is
unreachable off the tunnel.

### 10.4 Smoke test script (`scripts/smoke-ttyd.sh`)

```bash
#!/usr/bin/env bash
# M0: prove browser terminal -> robot shell, end to end. Run ON the robot. Throwaway.
set -e
docker run --rm -p 7681:7681 tsl0922/ttyd ttyd -W bash
echo "Open http://<this-robot-tailnet-ip>:7681 in a browser."
```

---

## 11. Configuration reference

### Gateway `.env`

```
PUBLIC_WS_BASE=wss://gw.yourdomain.com   # base for ws_url returned to clients
GATEWAY_KEY_PATH=keys/gateway            # private key; .pub is read alongside
JWT_SECRET=change-me-long-random
JWT_TTL=43200                            # seconds (12h)
ROBOT_SHARED_SECRET=change-me-shared     # must match every robot-agent
AGENT_PORT=9000                          # port the agents listen on (on the tailnet)
GATEWAY_USERS=alice:pass1,bob:pass2      # v0.1 user store; replace later
IDLE_TIMEOUT=900                         # seconds of no input before teardown
MAX_LIFETIME=10800                       # hard cap per session (seconds)
ROBOT_DOMAIN_ID=0                        # the live robot's ROS_DOMAIN_ID (robot mode)
```

### Robot-agent `.env`

```
GATEWAY_URL=https://gw.yourdomain.com
ROBOT_ID=a1-01
ROBOT_SHARED_SECRET=change-me-shared     # must match the gateway
TAILNET_HOST=a1-01                       # this robot's MagicDNS name or 100.x IP
CAPACITY=3                               # max concurrent sandbox sessions on this Jetson
AGENT_BIND=100.x.y.z                     # this robot's tailnet IP
AGENT_PORT=9000
IMAGE=aurora/session:latest
```

---

## 12. Acceptance criteria

A milestone is done when these hold (cumulatively):

- [ ] Keystrokes echo and command output renders correctly.
- [ ] Window resize works: `vim` and `htop` render without corruption.
- [ ] Binary-safe: `ls --color` shows colors; `cat` of a binary does not crash the session.
- [ ] Ctrl-C interrupts a running command (e.g. `ping`), it is not pasted as text.
- [ ] Closing the browser tab tears down the container within ~15s; the broker frees the slot
      (`docker ps` on the robot shows it gone).
- [ ] Idle timeout tears a session down after `IDLE_TIMEOUT`.
- [ ] `ros2 topic list` works inside a session (ROS is sourced).
- [ ] Two students get two separate containers and cannot see each other's ROS topics in
      sandbox mode.
- [ ] `robot` mode is single-occupancy and only available when explicitly requested.
- [ ] The robot-agent's session API returns 401 without the shared secret and is unreachable
      from outside the tailnet.

---

## 13. Known gotchas (read before coding)

1. **Match the A1's ROS distro.** ROSMASTER A1 kits ship with different combos depending on
   the Jetson image. Run `ls /opt/ros` (or `printenv ROS_DISTRO`) on the robot and build the
   session image with that `--build-arg ROS_DISTRO=...`. Building against the wrong distro is
   the most likely "it doesn't work" cause.
2. **ROS sourcing.** A non-login SSH shell often does not source ROS, so `ros2` appears
   missing. The entrypoint writes the source lines into `.bashrc`; verify they run.
3. **DDS vs container isolation is a real tension.** DDS discovery prefers host networking,
   which is the opposite of isolation. That is exactly why `sandbox` (isolated, own domain)
   is the default and `robot` (host network, shared domain) is the gated exception. Do not
   "fix" sandbox mode by giving it host networking.
4. **Resize and binary framing are not optional.** Skipping `change_terminal_size` breaks
   every full-screen program; using text frames mangles control sequences. Both are handled
   in the snippets above — keep them.
5. **Teardown leaks kill small Jetsons.** If a pump coroutine is not cancelled on disconnect,
   the SSH connection and the container leak. The bridge's `finally` block and the lifecycle
   task both exist to prevent this. One leaked container per abandoned tab will exhaust a Nano
   quickly.
6. **Jetson concurrency is low.** Set `CAPACITY` conservatively (2 to 4) per robot alongside
   the robot's own ROS stack. This is why the broker matters even at v0.1: you will have far
   more students than robot slots.
7. **A working terminal can drive the robot.** Keep actuator topics out of student reach by
   default; `robot` mode is for supervised introspection, not open motor control.
