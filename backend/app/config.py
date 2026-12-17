from ipaddress import IPv4Network, IPv6Network
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "IronPulse Gym API"
    app_version: str = "1.0.0"
    database_url: str = "postgresql+psycopg://ironpulse:ironpulse@localhost:5432/ironpulse"
    # Days before expiry at which a membership counts as "expiring soon".
    expiring_soon_days: int = 7
    cors_origins: list[str] = []
    staff_password: SecretStr | None = None

    demo_enabled: bool = False
    demo_action_limit: int = Field(default=3, ge=1, le=3)
    demo_session_ttl_seconds: int = Field(default=3600, ge=1, le=3600)
    demo_origin: str = ""
    demo_ip_secret: SecretStr | None = None
    demo_trusted_proxies: list[IPv4Network | IPv6Network] = []

    @model_validator(mode="after")
    def validate_demo_configuration(self):
        if not self.demo_enabled:
            return self
        origin = urlsplit(self.demo_origin)
        if (
            self.demo_origin != f"{origin.scheme}://{origin.netloc}" or not origin.hostname
            or origin.username is not None
            or (origin.scheme != "https" and not (origin.scheme == "http" and origin.hostname == "localhost"))
        ):
            raise ValueError("Set DEMO_ORIGIN to the exact HTTPS origin, or http://localhost for local testing.")
        if not self.demo_ip_secret or len(self.demo_ip_secret.get_secret_value()) < 32:
            raise ValueError("Set DEMO_IP_SECRET to a random secret of at least 32 characters.")
        if not self.staff_password or not self.staff_password.get_secret_value():
            raise ValueError("Set STAFF_PASSWORD before enabling the public demo.")
        if any(network.prefixlen == 0 for network in self.demo_trusted_proxies):
            raise ValueError("DEMO_TRUSTED_PROXIES must identify individual trusted proxies or narrow networks.")
        return self

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)


settings = Settings()
