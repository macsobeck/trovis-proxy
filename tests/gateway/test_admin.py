from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from trovis_gateway.admin.server import AdminServer
from trovis_gateway.app import GatewayApplication
from trovis_gateway.config import InfrastructureSettings
from trovis_gateway.metrics import GatewayMetrics
from trovis_gateway.store import ConfigStore


class AdminTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.store = ConfigStore(Path(self.temporary.name) / "config.json")
        settings = InfrastructureSettings(
            listen_host="0.0.0.0",
            listen_port=7112,
            admin_host="127.0.0.1",
            admin_port=0,
            config_path=self.store.path,
        )
        self.server = AdminServer(
            settings,
            self.store,
            GatewayMetrics(),
            asyncio.get_running_loop(),
        )
        self.server.start()
        self.base = f"http://127.0.0.1:{self.server.bound_port}"

    async def asyncTearDown(self) -> None:
        await asyncio.to_thread(self.server.close)
        self.temporary.cleanup()

    async def fetch(
        self,
        path: str,
        payload: dict[str, object] | None = None,
        *,
        content_type: str = "application/json",
        method: str | None = None,
    ) -> tuple[int, str]:
        def request() -> tuple[int, str]:
            data = json.dumps(payload).encode() if payload is not None else None
            req = urllib.request.Request(
                self.base + path,
                data=data,
                method=method or ("POST" if payload is not None else "GET"),
                headers={"Content-Type": content_type},
            )
            with urllib.request.urlopen(req, timeout=3) as response:
                return response.status, response.read().decode()

        return await asyncio.to_thread(request)

    async def test_api_masks_key_and_keeps_listener_out_of_profile(self) -> None:
        status, _ = await self.fetch(
            "/api/profiles",
            {
                "name": "Admin Test",
                "transport": "modbus_tcp",
                "host": "127.0.0.1",
                "address_preference": "ipv4",
                "access_key": "secret-value",
            },
        )
        self.assertEqual(status, 201)
        _, body = await self.fetch("/api/config")
        document = json.loads(body)
        profile = document["profiles"][0]
        self.assertEqual(profile["access_key"], "")
        self.assertTrue(profile["access_key_configured"])
        self.assertEqual(profile["address_preference"], "ipv4")
        reloaded = ConfigStore(self.store.path).load()
        assert reloaded.profiles
        self.assertEqual(reloaded.profiles[0].address_preference, "ipv4")
        self.assertNotIn("secret-value", body)
        self.assertNotIn("listen_port", profile)
        self.assertNotIn("compatibility", profile)
        self.assertEqual(profile["timing"]["max_connection_age_s"], 25)
        self.assertEqual(profile["timing"]["client_burst_idle_s"], 0.2)
        self.assertEqual(profile["timing"]["total_request_timeout_s"], 16)
        _, status_body = await self.fetch("/api/status")
        self.assertNotIn("secret-value", status_body)
        status_document = json.loads(status_body)
        self.assertEqual(status_document["version"], "1.2.6")
        self.assertIsNone(status_document["trovis_view_listener"])

    async def test_status_reports_enabled_trovis_view_listener_separately(self) -> None:
        self.server.settings = replace(
            self.server.settings, trovis_view_auto=True, trovis_view_port=17113
        )
        _, body = await self.fetch("/api/status")
        status = json.loads(body)
        self.assertEqual(status["listener"], {"address": "0.0.0.0", "port": 7112})
        self.assertEqual(status["trovis_view_listener"], {"address": "0.0.0.0", "port": 17113})
        _, body = await self.fetch("/api/config")
        self.assertNotIn("trovis_view_listener", json.loads(body))

    async def test_saved_listeners_take_effect_at_startup(self) -> None:
        hold_main = await asyncio.start_server(lambda *_: None, "127.0.0.1", 0)
        hold_view = await asyncio.start_server(lambda *_: None, "127.0.0.1", 0)
        main_port = hold_main.sockets[0].getsockname()[1]
        view_port = hold_view.sockets[0].getsockname()[1]
        for server in (hold_main, hold_view):
            server.close()
            await server.wait_closed()

        listeners = {
            "other_clients_port": main_port,
            "trovis_view_port": view_port,
            "trovis_view_auto": True,
        }
        request = {
            "profile": {
                "name": "Example Modbus controller",
                "host": "modbus.example.test",
                "port": 1502,
                "timing": {"client_burst_idle_s": 0.35},
            },
            "listener_settings": listeners,
        }
        invalid = request | {"listener_settings": listeners | {"trovis_view_port": main_port}}
        with self.assertRaises(urllib.error.HTTPError) as response:
            await self.fetch("/api/settings", invalid, method="PUT")
        self.assertEqual(response.exception.code, 400)
        self.assertFalse(self.store.path.exists())

        with patch("trovis_gateway.store.os.replace", side_effect=OSError):
            with self.assertRaises(urllib.error.HTTPError) as response:
                await self.fetch("/api/settings", request, method="PUT")
        self.assertEqual(response.exception.code, 500)
        self.assertIsNone(self.store.listener_settings())
        self.assertEqual(self.store.snapshot().profiles, [])

        status, _ = await self.fetch("/api/settings", request, method="PUT")
        self.assertEqual(status, 200)
        _, body = await self.fetch("/api/status")
        self.assertTrue(json.loads(body)["listener_restart_required"])
        self.assertIsNone(json.loads(body)["trovis_view_listener"])
        _, body = await self.fetch("/api/config")
        saved = json.loads(body)
        self.assertEqual(saved["listener_settings"], listeners)
        self.assertNotIn("listener_settings", saved["profiles"][0])
        self.assertEqual(saved["profiles"][0]["port"], 1502)
        self.assertEqual(saved["profiles"][0]["timing"]["client_burst_idle_s"], 0.35)

        application = GatewayApplication(replace(self.server.settings, listen_host="127.0.0.1"))
        try:
            await application.start()
            self.assertEqual(application.proxy.bound_port, main_port)
            self.assertEqual(application.proxy.bound_trovis_view_port, view_port)
            self.assertEqual(application.proxy.sequence_window_s, 0.2)
            self.base = f"http://127.0.0.1:{application.admin.bound_port}"
            _, body = await self.fetch("/api/status")
            live = json.loads(body)
            self.assertFalse(live["listener_restart_required"])
            self.assertEqual(live["trovis_view_listener"]["port"], view_port)
            self.assertEqual(live["listener"]["port"], main_port)
        finally:
            await application.close()

    def test_trovis_view_listener_defaults_and_rejects_conflicting_port(self) -> None:
        defaults = InfrastructureSettings()
        self.assertFalse(defaults.trovis_view_auto)
        self.assertEqual(defaults.trovis_view_port, 7113)
        for port in (0, 7112, 71120):
            with self.subTest(port=port), self.assertRaises(ValueError):
                replace(defaults, trovis_view_auto=True, trovis_view_port=port)

    async def test_forwarding_state_can_be_changed_and_is_reported(self) -> None:
        status, body = await self.fetch(
            "/api/forwarding",
            {"enabled": False},
        )
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["forwarding_enabled"])

        _, status_body = await self.fetch("/api/status")
        state = json.loads(status_body)
        self.assertFalse(state["forwarding_enabled"])
        self.assertNotIn("disabled_request_policy", state)
        self.assertNotIn("buffer_retention_s", state)

        _, config_body = await self.fetch("/api/config")
        self.assertFalse(json.loads(config_body)["forwarding_enabled"])

    async def test_metrics_reset_clears_counters_and_preserves_live_status(self) -> None:
        self.store.upsert_profile({"name": "Example", "host": "controller.invalid"})
        self.store.set_forwarding_enabled(False)
        config_before = self.store.path.read_bytes()
        counters = {"requests": 27, "timeouts": 3, "retries": 4, "reconnects": 2}
        live_status = {
            "downstream_clients": 3,
            "queue_depth": 2,
            "upstream_connected": True,
            "upstream_target": "controller.invalid:502",
        }
        for field, value in (counters | live_status).items():
            self.server.metrics.set(field, value)

        _, body = await self.fetch("/api/status")
        previous_status = json.loads(body)
        self.assertEqual(previous_status["metrics"], counters | live_status)

        self.assertEqual(await self.fetch("/api/metrics/reset", {}), (204, ""))
        _, body = await self.fetch("/api/status")
        cleared = dict.fromkeys(counters, 0)
        self.assertEqual(
            json.loads(body), previous_status | {"metrics": cleared | live_status}
        )
        self.assertEqual(self.store.path.read_bytes(), config_before)

        for field in counters:
            self.server.metrics.increment(field)
        _, body = await self.fetch("/api/status")
        self.assertEqual(json.loads(body)["metrics"], dict.fromkeys(counters, 1) | live_status)

    async def test_metrics_reset_rejects_get_and_invalid_post_bodies(self) -> None:
        self.server.metrics.increment("requests", 5)
        for payload, content_type, code in (
            (None, "application/json", 404),
            ({}, "text/plain", 415),
            ({"requests": 25}, "application/json", 400),
        ):
            with self.subTest(payload=payload, content_type=content_type):
                with self.assertRaises(urllib.error.HTTPError) as failure:
                    await self.fetch("/api/metrics/reset", payload, content_type=content_type)
                with failure.exception as response:
                    self.assertEqual(response.code, code)
                self.assertEqual(self.server.metrics.snapshot()["requests"], 5)

    async def test_ui_shows_separate_scheduling_and_controller_settings(self) -> None:
        _, html = await self.fetch("/")
        self.assertIn('<html lang="en">', html)
        self.assertIn('<option value="en" lang="en" selected>English</option>', html)
        self.assertIn('<option value="de" lang="de">Deutsch</option>', html)
        self.assertIn('<script src="/i18n.js" defer>', html)
        _, translations = await self.fetch("/i18n.js")
        self.assertIn('"controllerConnection": "Reglerverbindung"', translations)
        self.assertIn('"custom": "Benutzerdefiniert"', translations)
        self.assertIn("TROVIS Modbus Proxy", html)
        self.assertNotIn("TROVIS Proxy Gateway", html)
        self.assertNotIn("TROVIS Communication Gateway", html)
        self.assertIn("Modbus Proxy status", html)
        self.assertNotIn("Gateway status", html)
        self.assertIn("Controller connection", html)
        self.assertIn('<h2>Modbus Proxy</h2>', html)
        self.assertNotIn('<h2>Gateway</h2>', html)
        self.assertIn("Design by macsobeck", html)
        self.assertIn('<span id="release-version">1.2.6</span>', html)
        self.assertIn("Main Modbus listener", html)
        self.assertNotIn('id="trovis-view-auto-status"', html)
        self.assertIn('class="brand-mark" aria-hidden="true">TP</span>', html)
        self.assertIn('data-i18n="transportAndTarget">Modbus Host</span>', html)
        panels = ("profile", "scheduling", "transport", "access", "retries")
        locations = [
            html.index(f'id="{name}-panel" data-remember-panel open')
            for name in panels
        ]
        self.assertEqual(locations, sorted(locations))
        self.assertIn('class="parameter-row"', html)
        self.assertIn('class="parameter-label"', html)
        self.assertIn('class="parameter-value"', html)
        self.assertNotIn('id="fc01-translation-enabled"', html)
        self.assertNotIn('id="fc01-address-offset"', html)
        self.assertIn('id="max-connection-age"', html)
        self.assertIn('id="client-burst-idle"', html)
        self.assertIn('id="forwarding-toggle"', html)
        self.assertIn('id="reset-counters" data-i18n="resetCounters">Reset counters</button>', html)
        self.assertIn('id="reset-counters-message"', html)
        self.assertNotIn('id="refresh-status"', html)
        self.assertNotIn('id="disabled-request-policy"', html)
        self.assertNotIn('id="buffer-retention"', html)
        self.assertIn('id="timing-preset"', html)
        self.assertIn('id="address-preference"', html)
        self.assertIn(
            '<option value="system" data-i18n="systemOrder">System order (default)</option>', html
        )
        self.assertIn('<option value="ipv4" data-i18n="preferIpv4">Prefer IPv4</option>', html)
        self.assertIn('<option value="ipv6" data-i18n="preferIpv6">Prefer IPv6</option>', html)
        presets = html.split('<select id="timing-preset"', 1)[1].split("</select>", 1)[0]
        self.assertEqual(
            [line.strip() for line in presets.splitlines() if "<option" in line],
            [
                '<option value="auto" data-i18n="autoPreset">'
                'Multi-Client Auto (recommended)</option>',
                '<option value="trovis-view" data-i18n="withTrovisView">'
                'Multi-Client incl. TROVIS-VIEW</option>',
                '<option value="polling" selected data-i18n="withoutTrovisView">'
                'Multi-Client without TROVIS-VIEW</option>',
                '<option value="custom" data-i18n="custom">Custom</option>',
            ],
        )
        self.assertNotIn('<option value="single-client">', html)
        self.assertNotIn('<option value="multi-client">', html)
        scheduling, advanced = html.split('<details id="advanced-timing"', 1)
        self.assertIn('id="client-port-fields"', scheduling)
        self.assertNotIn('id="client-burst-idle"', scheduling)
        advanced = advanced.split("</details>", 1)[0]
        for field in (
            "client-burst-idle", "connect-timeout", "response-timeout", "total-timeout",
            "minimum-interval",
            "settle-delay", "reconnect-delay", "max-connection-age",
        ):
            self.assertIn(f'id="{field}"', advanced)
        self.assertNotIn('id="listen-port"', html)
        self.assertNotIn('id="downstream-unit-id"', html)
