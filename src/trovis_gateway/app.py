"""Modbus Proxy process lifecycle."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from .admin.server import AdminServer
from .config import POLLING_SEQUENCE_WINDOW_S, InfrastructureSettings
from .metrics import GatewayMetrics
from .proxy import ModbusProxy
from .store import ConfigStore
from .trace import GatewayTrace
from .upstream import UpstreamRouter


class GatewayApplication:
    def __init__(self, settings: InfrastructureSettings) -> None:
        self.settings = settings
        self.store = ConfigStore(settings.config_path)
        self.metrics = GatewayMetrics()
        self.trace = GatewayTrace(settings.trace_modbus)
        self.router = UpstreamRouter(self.metrics, self.trace)
        self.proxy = ModbusProxy(
            host=settings.listen_host,
            port=settings.listen_port,
            store=self.store,
            router=self.router,
            metrics=self.metrics,
            trace=self.trace,
            trovis_view_port=settings.trovis_view_port if settings.trovis_view_auto else None,
        )
        self.admin: AdminServer | None = None

    async def start(self) -> None:
        config = self.store.load()
        settings = self.settings
        if config.listener_settings is not None:
            listeners = config.listener_settings
            settings = replace(
                settings,
                listen_port=listeners.other_clients_port,
                trovis_view_port=listeners.trovis_view_port,
                trovis_view_auto=listeners.trovis_view_auto,
            )
        self.proxy.port = settings.listen_port
        auto = settings.trovis_view_auto
        self.proxy.trovis_view_port = settings.trovis_view_port if auto else None
        self.proxy.sequence_window_s = POLLING_SEQUENCE_WINDOW_S if auto else None
        await self.proxy.start()
        self.admin = AdminServer(
            settings,
            self.store,
            self.metrics,
            asyncio.get_running_loop(),
        )
        self.admin.start()
        logging.getLogger("trovis_gateway").info(
            "Modbus Proxy listening on %s:%s; admin on %s:%s",
            self.settings.listen_host,
            self.proxy.bound_port,
            self.settings.admin_host,
            self.admin.bound_port,
        )
        if self.proxy.bound_trovis_view_port is not None:
            logging.getLogger("trovis_gateway").info(
                "TROVIS-VIEW auto listener on %s:%s",
                self.settings.listen_host,
                self.proxy.bound_trovis_view_port,
            )

    async def close(self) -> None:
        if self.admin is not None:
            await asyncio.to_thread(self.admin.close)
            self.admin = None
        await self.proxy.close()

    async def run(self) -> None:
        try:
            await self.start()
            await asyncio.Event().wait()
        finally:
            await self.close()
