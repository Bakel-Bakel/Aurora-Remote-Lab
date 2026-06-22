from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    public_ws_base: str = "ws://localhost:8000"
    gateway_key_path: str = "keys/gateway"
    jwt_secret: str = "change-me-long-random"
    jwt_ttl: int = 43200
    ws_token_ttl: int = 60
    robot_shared_secret: str = "change-me-shared"
    agent_port: int = 9000
    gateway_users: str = "student:student"
    robot_mode_users: str = ""
    idle_timeout: int = 900
    max_lifetime: int = 10800
    robot_domain_id: int = 0
    session_recording: bool = True
    recordings_dir: str = "recordings"
    known_hosts_dir: str = "known_hosts"
    pin_ssh_host_keys: bool = True

    @property
    def gateway_key_path_resolved(self) -> Path:
        return Path(self.gateway_key_path).resolve()

    def parse_users(self) -> dict[str, str]:
        users: dict[str, str] = {}
        for pair in self.gateway_users.split(","):
            pair = pair.strip()
            if not pair or ":" not in pair:
                continue
            username, password = pair.split(":", 1)
            users[username.strip()] = password.strip()
        return users

    def robot_mode_allowed(self, username: str) -> bool:
        if not self.robot_mode_users.strip():
            return True
        allowed = {u.strip() for u in self.robot_mode_users.split(",") if u.strip()}
        return username in allowed


settings = Settings()
