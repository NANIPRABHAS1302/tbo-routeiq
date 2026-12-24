"""Sanitized Environment Configuration Loader for External Travel Providers (Phase 3.7).

Supports existing `.env` variable names (`TBO_HOTEL_BASE_URL`, `TBO_HOTEL_USERNAME`,
`TBO_HOTEL_PASSWORD`, `TBO_HOTEL_ENABLED`) as well as optional TBO Air and operational
flags without forcing users to rename keys. NEVER logs or prints secret values.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_PATH = REPO_ROOT / ".env"

DOCUMENTED_TBO_HOTEL_HOSTS: frozenset[str] = frozenset(
    {
        "api.tbotechnology.in",
        "apiwr.tboholidays.com",
        "api.tektravels.com",
    }
)
DOCUMENTED_TBO_AIR_HOSTS: frozenset[str] = frozenset(
    {
        "xmloutapi.tboair.com",
        "api.tektravels.com",
    }
)


class DataSourceMode(str, Enum):
    SYNTHETIC = "SYNTHETIC"
    TBO_API = "TBO_API"
    HYBRID_EVALUATION = "HYBRID_EVALUATION"


def _parse_bool(val: str | bool | None, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None or str(val).strip() == "":
        return default
    return str(val).strip().lower() in {"1", "true", "yes", "on"}


def _parse_float(val: str | float | None, default: float) -> float:
    try:
        v = float(val) if val is not None and str(val).strip() != "" else default
        return max(1.0, min(30.0, v))
    except (TypeError, ValueError):
        return default


def _read_dotenv_safe(env_path: Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not env_path.exists() or not env_path.is_file():
        return parsed
    try:
        for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key:
                parsed[key] = val
    except OSError:
        return {}
    return parsed


def _is_valid_url(url: str) -> bool:
    if not url:
        return False
    u = urlparse(url)
    return bool(u.scheme in ("http", "https") and u.netloc)


def _infer_environment(base_url: str, explicit_env: str) -> str:
    if explicit_env:
        low = explicit_env.strip().lower()
        if low in ("sandbox", "staging", "test", "uat"):
            return "sandbox"
        if low in ("production", "prod", "live"):
            return "production"
    host = urlparse(base_url).netloc.lower()
    if "tbotechnology.in" in host:
        return "sandbox"
    if "tboholidays.com" in host:
        return "production"
    return "unconfirmed"


@dataclass
class TBOHotelConfig:
    base_url: str = ""
    username: str = ""
    password: str = ""
    enabled: bool = False
    environment: str = "unconfirmed"  # sandbox | production | unconfirmed
    connect_timeout_s: float = 4.0
    read_timeout_s: float = 10.0
    booking_enabled: bool = False  # ALWAYS False in read-only validation mode

    @property
    def url_valid(self) -> bool:
        return _is_valid_url(self.base_url)

    @property
    def hostname(self) -> str:
        return urlparse(self.base_url).netloc.lower() if self.base_url else ""

    @property
    def host_matches_docs(self) -> bool:
        return self.hostname in DOCUMENTED_TBO_HOTEL_HOSTS

    @property
    def configured(self) -> bool:
        return bool(self.url_valid and self.username and self.password)

    @property
    def inventory_label(self) -> str:
        if self.environment == "production":
            return "TBO API INVENTORY"
        return "TBO SANDBOX INVENTORY"


@dataclass
class TBOAirConfig:
    auth_url: str = ""
    username: str = ""
    password: str = ""
    client_id: str = ""
    enabled: bool = False
    connect_timeout_s: float = 4.0
    read_timeout_s: float = 8.0

    @property
    def url_valid(self) -> bool:
        return _is_valid_url(self.auth_url)

    @property
    def hostname(self) -> str:
        return urlparse(self.auth_url).netloc.lower() if self.auth_url else ""

    @property
    def host_matches_docs(self) -> bool:
        return self.hostname in DOCUMENTED_TBO_AIR_HOSTS

    @property
    def configured(self) -> bool:
        return bool(self.url_valid and self.username and self.password)


@dataclass
class IntegrationsConfig:
    hotel: TBOHotelConfig
    air: TBOAirConfig
    default_mode: DataSourceMode = DataSourceMode.SYNTHETIC

    def redact(self, text: str) -> str:
        out = str(text or "")
        for secret in (
            self.hotel.password,
            self.hotel.username,
            self.air.password,
            self.air.username,
            self.air.client_id,
        ):
            if secret and len(secret) >= 2:
                out = out.replace(secret, "[REDACTED]")
        return out

    def sanitized_report(self) -> dict[str, Any]:
        """Return strictly sanitized configuration status (ZERO credentials or raw tokens)."""
        return {
            "hotel_url": "CONFIGURED" if self.hotel.base_url else "MISSING",
            "hotel_url_valid": self.hotel.url_valid,
            "hotel_host": self.hotel.hostname or None,
            "hotel_host_documented": self.hotel.host_matches_docs,
            "hotel_username": "CONFIGURED" if self.hotel.username else "MISSING",
            "hotel_password": "CONFIGURED" if self.hotel.password else "MISSING",
            "hotel_enabled": self.hotel.enabled,
            "hotel_environment": self.hotel.environment,
            "hotel_booking_enabled": False,
            "air_url": "CONFIGURED" if self.air.auth_url else "MISSING",
            "air_url_valid": self.air.url_valid,
            "air_host": self.air.hostname or None,
            "air_host_documented": self.air.host_matches_docs,
            "air_username": "CONFIGURED" if self.air.username else "MISSING",
            "air_password": "CONFIGURED" if self.air.password else "MISSING",
            "air_enabled": self.air.enabled,
            "default_mode": self.default_mode.value,
        }


def load_integrations_config(env_path: Path = DEFAULT_ENV_PATH) -> IntegrationsConfig:
    """Load TBO Hotel & Air configs from local `.env` + `os.environ` without exposing secrets."""
    file_env = _read_dotenv_safe(env_path)

    def _get(*keys: str, default: str = "") -> str:
        for k in keys:
            if k in os.environ and os.environ[k] is not None and str(os.environ[k]).strip() != "":
                return str(os.environ[k]).strip()
            if k in file_env and file_env[k].strip() != "":
                return file_env[k].strip()
        return default

    hotel_url = _get("TBO_HOTEL_BASE_URL", "TBO_HOTEL_URL").rstrip("/")
    hotel_user = _get("TBO_HOTEL_USERNAME", "TBO_USERNAME")
    hotel_pass = _get("TBO_HOTEL_PASSWORD", "TBO_PASSWORD")
    hotel_enabled = _parse_bool(_get("TBO_HOTEL_ENABLED", default="false"))
    explicit_env = _get("TBO_PROVIDER_ENV", "TBO_ENVIRONMENT")
    env_cls = _infer_environment(hotel_url, explicit_env)
    read_to = _parse_float(_get("TBO_API_TIMEOUT_SECONDS", default="10.0"), 10.0)
    conn_to = _parse_float(_get("TBO_API_CONNECT_TIMEOUT_SECONDS", default="4.0"), 4.0)

    air_url = _get("TBO_AIR_AUTH_URL", "TBO_AIR_URL").rstrip("/")
    air_user = _get("TBO_AIR_USERNAME")
    air_pass = _get("TBO_AIR_PASSWORD")
    air_client = _get("TBO_AIR_CLIENT_ID")
    air_enabled = _parse_bool(_get("TBO_AIR_ENABLED", default="false"))

    mode_raw = _get("ROUTEIQ_DATA_SOURCE_MODE", default="SYNTHETIC").upper()
    try:
        default_mode = DataSourceMode(mode_raw)
    except ValueError:
        default_mode = DataSourceMode.SYNTHETIC

    return IntegrationsConfig(
        hotel=TBOHotelConfig(
            base_url=hotel_url,
            username=hotel_user,
            password=hotel_pass,
            enabled=hotel_enabled,
            environment=env_cls,
            connect_timeout_s=conn_to,
            read_timeout_s=read_to,
            booking_enabled=False,  # Hard-disabled for read-only validation
        ),
        air=TBOAirConfig(
            auth_url=air_url,
            username=air_user,
            password=air_pass,
            client_id=air_client,
            enabled=air_enabled,
            connect_timeout_s=conn_to,
            read_timeout_s=min(read_to, 8.0),
        ),
        default_mode=default_mode,
    )
