"""Downstream Modbus TCP server forwarding opaque PDUs to one controller."""

from __future__ import annotations

import asyncio
import logging
from functools import partial

from .config import TROVIS_VIEW_SEQUENCE_WINDOW_S
from .metrics import GatewayMetrics
from .protocol import encode_tcp_adu, exception_pdu, read_tcp_adu
from .store import ConfigStore
from .trace import GatewayTrace
from .upstream import UpstreamRequestError, UpstreamRouter


class ModbusProxy:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        store: ConfigStore,
        router: UpstreamRouter,
        metrics: GatewayMetrics,
        trace: GatewayTrace,
        trovis_view_port: int | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.trovis_view_port = trovis_view_port
        self.sequence_window_s: float | None = None
        self.store = store
        self.router = router
        self.metrics = metrics
        self.trace = trace
        self._server: asyncio.Server | None = None
        self._trovis_view_server: asyncio.Server | None = None
        self._next_client_id = 1
        self._logger = logging.getLogger("trovis_gateway.proxy")

    @property
    def bound_port(self) -> int | None:
        return self._bound_port(self._server)

    @property
    def bound_trovis_view_port(self) -> int | None:
        return self._bound_port(self._trovis_view_server)

    @staticmethod
    def _bound_port(server: asyncio.Server | None) -> int | None:
        if server is None or not server.sockets:
            return None
        return int(server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            partial(self._handle_client, sequence_window_s=self.sequence_window_s),
            self.host,
            self.port,
            start_serving=False,
        )
        try:
            if self.trovis_view_port is not None:
                self._trovis_view_server = await asyncio.start_server(
                    partial(self._handle_client, sequence_window_s=TROVIS_VIEW_SEQUENCE_WINDOW_S),
                    self.host,
                    self.trovis_view_port,
                    start_serving=False,
                )
                await self._trovis_view_server.start_serving()
            await self._server.start_serving()
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        servers = [item for item in (self._server, self._trovis_view_server) if item is not None]
        self._server = self._trovis_view_server = None
        for server in servers:
            server.close()
        for server in servers:
            await server.wait_closed()
        await self.router.close()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        sequence_window_s: float | None = None,
    ) -> None:
        client_id = self._next_client_id
        self._next_client_id += 1
        self.metrics.increment("downstream_clients")
        try:
            while True:
                try:
                    request = await read_tcp_adu(reader)
                except asyncio.IncompleteReadError:
                    break
                except (ConnectionError, ValueError) as exc:
                    self._logger.warning("Closing invalid downstream connection: %s", exc)
                    break

                self.metrics.increment("requests")
                profile = self.store.active_profile()
                self.trace.emit(
                    "DOWNSTREAM RX",
                    client_id=client_id,
                    transaction_id=request.transaction_id,
                    downstream_unit_id=request.unit_id,
                    upstream_unit_id=profile.upstream_unit_id if profile else None,
                    pdu=request.pdu,
                )
                if profile is None:
                    response_pdu = exception_pdu(request.pdu, 0x0B)
                else:
                    try:
                        response_pdu = await self.router.request(
                            client_id=client_id,
                            transaction_id=request.transaction_id,
                            downstream_unit_id=request.unit_id,
                            pdu=request.pdu,
                            profile=profile,
                            forwarding_allowed=self.store.forwarding_enabled,
                            sequence_window_s=sequence_window_s,
                        )
                    except UpstreamRequestError:
                        response_pdu = exception_pdu(request.pdu, 0x0B)

                self.trace.emit(
                    "DOWNSTREAM TX",
                    client_id=client_id,
                    transaction_id=request.transaction_id,
                    downstream_unit_id=request.unit_id,
                    upstream_unit_id=profile.upstream_unit_id if profile else None,
                    pdu=request.pdu,
                    response_pdu=response_pdu,
                )
                writer.write(
                    encode_tcp_adu(request.transaction_id, request.unit_id, response_pdu)
                )
                try:
                    await writer.drain()
                except ConnectionError:
                    break
        finally:
            await self.router.release_client(client_id)
            self.metrics.increment("downstream_clients", -1)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
