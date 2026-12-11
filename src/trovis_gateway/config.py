"""Persistent controller-profile and infrastructure configuration models."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

DEFAULT_LISTEN_PORT = 7112
DEFAULT_TROVIS_VIEW_PORT = 7113
POLLING_SEQUENCE_WINDOW_S = 0.2
TROVIS_VIEW_SEQUENCE_WINDOW_S = 0.8
AddressPreference = Literal["system", "ipv4", "ipv6"]


class TransportType(StrEnum):
    MODBUS_TCP = "modbus_tcp"
    RTU_OVER_TCP = "rtu_over_tcp"
    SERIAL_RTU = "serial_rtu"


class TimingSettings(BaseModel):
    """Communication settings and the independent client scheduling window."""

    model_config = ConfigDict(extra="forbid")

    connect_timeout_s: float = Field(default=3.0, gt=0, le=120)
    response_timeout_s: float = Field(default=2.0, gt=0, le=120)
    total_request_timeout_s: float = Field(default=16.0, gt=0, le=300)
    minimum_request_interval_s: float = Field(default=0.1, ge=0, le=30)
    connect_settle_delay_s: float = Field(default=0.25, ge=0, le=30)
    reconnect_delay_s: float = Field(default=1.0, ge=0, le=120)
    max_connection_age_s: float = Field(default=25.0, ge=0, le=86_400)

    client_burst_idle_s: float = Field(default=POLLING_SEQUENCE_WINDOW_S, ge=0, le=10)


class RetrySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    read_retries: int = Field(default=2, ge=0, le=10)
    write_retries: int = Field(default=0, ge=0, le=3)


class SerialSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device: str = ""
    baudrate: int = Field(default=19200, ge=300, le=4_000_000)
    data_bits: Literal[7, 8] = 8
    parity: Literal["N", "E", "O"] = "N"
    stop_bits: Literal[1, 2] = 1


class ControllerProfile(BaseModel):
    """Only the Modbus Proxy → controller side of the connection."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: uuid4().hex)
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    transport: TransportType = TransportType.RTU_OVER_TCP
    host: str = Field(default="", max_length=253)
    address_preference: AddressPreference = "system"
    port: int = Field(default=502, ge=1, le=65535)
    upstream_unit_id: int = Field(default=247, ge=1, le=247)
    access_key: SecretStr | None = Field(default=None, repr=False)
    key_mode: Literal["pass-through"] = "pass-through"
    timing: TimingSettings = Field(default_factory=TimingSettings)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    serial: SerialSettings = Field(default_factory=SerialSettings)

    @model_validator(mode="after")
    def validate_endpoint(self) -> ControllerProfile:
        if self.transport in {TransportType.MODBUS_TCP, TransportType.RTU_OVER_TCP}:
            if not self.host.strip():
                raise ValueError("host is required for TCP transports")
        elif not self.serial.device.strip():
            raise ValueError("serial device is required for Serial RTU")
        return self

    def connection_fingerprint(self) -> tuple[object, ...]:
        return (
            self.transport,
            self.host,
            self.address_preference,
            self.port,
            self.upstream_unit_id,
            self.serial.device,
            self.serial.baudrate,
            self.serial.data_bits,
            self.serial.parity,
            self.serial.stop_bits,
            self.timing.connect_timeout_s,
            self.timing.response_timeout_s,
            self.timing.connect_settle_delay_s,
            self.timing.max_connection_age_s,
        )

    def target_label(self) -> str:
        if self.transport == TransportType.SERIAL_RTU:
            return self.serial.device
        return f"{self.host}:{self.port}"


class ListenerSettings(BaseModel):
    """Saved settings for the proxy's downstream TCP listeners."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    other_clients_port: int = Field(strict=True, ge=1, le=65535)
    trovis_view_port: int = Field(strict=True, ge=1, le=65535)
    trovis_view_auto: bool = Field(strict=True)

    @model_validator(mode="after")
    def validate_ports(self) -> ListenerSettings:
        if self.trovis_view_auto and self.other_clients_port == self.trovis_view_port:
            raise ValueError("TROVIS-VIEW port must differ from the other clients port")
        return self


class GatewayConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    listener_settings: ListenerSettings | None = None
    forwarding_enabled: bool = True
    active_profile_id: str | None = None
    profiles: list[ControllerProfile] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_profiles(self) -> GatewayConfig:
        identifiers = [profile.id for profile in self.profiles]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("profile IDs must be unique")
        if self.active_profile_id is not None and self.active_profile_id not in identifiers:
            raise ValueError("active profile does not exist")
        return self

    def active_profile(self) -> ControllerProfile | None:
        return next(
            (profile for profile in self.profiles if profile.id == self.active_profile_id),
            None,
        )


@dataclass(frozen=True, slots=True)
class InfrastructureSettings:
    listen_host: str = "0.0.0.0"
    listen_port: int = DEFAULT_LISTEN_PORT
    admin_host: str = "127.0.0.1"
    admin_port: int = 8080
    config_path: Path = Path("/data/config.json")
    trace_modbus: bool = False
    trovis_view_auto: bool = False
    trovis_view_port: int = DEFAULT_TROVIS_VIEW_PORT

    def __post_init__(self) -> None:
        if not 1 <= self.trovis_view_port <= 65535:
            raise ValueError("TROVIS-VIEW port must be between 1 and 65535")
        if self.trovis_view_auto and self.trovis_view_port == self.listen_port:
            raise ValueError("TROVIS-VIEW port must differ from the main Modbus port")

    def listener_document(self) -> dict[str, int | bool]:
        return {
            "other_clients_port": self.listen_port,
            "trovis_view_port": self.trovis_view_port,
            "trovis_view_auto": self.trovis_view_auto,
        }

    @classmethod
    def from_environment(cls) -> InfrastructureSettings:
        return cls(
            listen_host=os.environ.get("LISTEN_ADDRESS", "0.0.0.0"),
            listen_port=int(os.environ.get("LISTEN_PORT", str(DEFAULT_LISTEN_PORT))),
            admin_host=os.environ.get("ADMIN_ADDRESS", "127.0.0.1"),
            admin_port=int(os.environ.get("ADMIN_PORT", "8080")),
            config_path=Path(os.environ.get("GATEWAY_CONFIG_PATH", "/data/config.json")),
            trovis_view_auto=os.environ.get("TROVIS_VIEW_AUTO", "0").casefold()
            in {"1", "true", "yes", "on"},
            trovis_view_port=int(os.environ.get("TROVIS_VIEW_PORT", str(DEFAULT_TROVIS_VIEW_PORT))),
            trace_modbus=os.environ.get("MODBUS_TRACE", "0").casefold()
            in {"1", "true", "yes", "on"},
        )
