from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gateway_url: str = "http://localhost:8000"
    robot_id: str = "a1-01"
    robot_shared_secret: str = "change-me-shared"
    tailnet_host: str = "a1-01"
    capacity: int = 3
    agent_bind: str = "127.0.0.1"
    agent_port: int = 9000
    image: str = "aurora/session:latest"
    heartbeat_interval: int = 10


settings = Settings()
