"""Command-line entry point for infrastructure-only Modbus Proxy settings."""

from __future__ import annotations

import argparse
import asyncio
import logging
from dataclasses import replace
from pathlib import Path

from . import __version__
from .app import GatewayApplication
from .config import InfrastructureSettings


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description="Generic TROVIS Modbus Proxy")
    try:
        defaults = InfrastructureSettings.from_environment()
    except ValueError as exc:
        command.error(str(exc))
    command.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    command.add_argument("--listen-host", default=defaults.listen_host)
    command.add_argument("--listen-port", type=int, default=defaults.listen_port)
    command.add_argument(
        "--trovis-view-auto",
        action=argparse.BooleanOptionalAction,
        default=defaults.trovis_view_auto,
        help="enable a dedicated Modbus TCP listener for TROVIS-VIEW scheduling",
    )
    command.add_argument(
        "--trovis-view-port",
        type=int,
        default=defaults.trovis_view_port,
        help="port of the optional TROVIS-VIEW listener (default: 7113)",
    )
    command.add_argument("--admin-host", default=defaults.admin_host)
    command.add_argument("--admin-port", type=int, default=defaults.admin_port)
    command.add_argument("--config-path", type=Path, default=defaults.config_path)
    command.add_argument("--modbus-trace", action="store_true", default=defaults.trace_modbus)
    command.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING"), default="INFO")
    return command


def main(argv: list[str] | None = None) -> int:
    command = parser()
    arguments = command.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, arguments.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        settings = replace(
            InfrastructureSettings.from_environment(),
            listen_host=arguments.listen_host,
            listen_port=arguments.listen_port,
            admin_host=arguments.admin_host,
            admin_port=arguments.admin_port,
            config_path=arguments.config_path,
            trace_modbus=arguments.modbus_trace,
            trovis_view_auto=arguments.trovis_view_auto,
            trovis_view_port=arguments.trovis_view_port,
        )
    except ValueError as exc:
        command.error(str(exc))
    try:
        asyncio.run(GatewayApplication(settings).run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
