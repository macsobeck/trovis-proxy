# TROVIS Modbus Proxy for Smart Home Applications accessing SAMSON Controllers

English | [Deutsch](README.de.md)

**[TROVIS Modbus Proxy project website](https://macsobeck.github.io/trovis-proxy/)**

The TROVIS Modbus Proxy is a self-hosted Modbus Proxy for reliable communication between Smart
Home Applications (like e.g. SAMSON TROVIS-VIEW, Home Assistant, node-red etc.) and TROVIS heating
controllers, including the SAMSON TROVIS 5573-1xxx series. It provides a stable Modbus TCP endpoint
for Smart Home Applications and connects to the controller through Modbus TCP, RTU-over-TCP, or
Serial RTU.

For cross-platform monitoring and configuration of supported SAMSON TROVIS controllers, connect [TROVIS MANAGER](https://macsobeck.github.io/trovis-manager/) through the Modbus Proxy.

> **What’s new in 1.2.7**
>
> - **Improved Home Assistant polling reliability.** The proxy can recover a validated RTU read
>   followed by repeatable incomplete trailing data, using confirmation on a fresh connection.
>   Conflicting replies and ambiguous write results remain rejected.
> - **Home Assistant setup.** The FAQ explains how to configure the SAMSON TROVIS 557x HACS
>   integration using a manual Modbus TCP address.
>
> See the [1.2.7 changelog](CHANGELOG.md#127---2026-12-21) for details.

```text
Client application → Modbus TCP → TROVIS Modbus Proxy → Modbus TCP / RTU-over-TCP / Serial RTU → controller
```

The Modbus Proxy forwards Modbus PDUs unchanged and has no controller- or firmware-specific
address translation. The TROVIS 5573-1 FW 3.09 code in `src/trovis_manager/` remains a separate,
read-only integration and research harness; it is not part of the Modbus Proxy core.

## Key features

- Stable Modbus TCP access for TROVIS-VIEW, Home Assistant, Node-RED, and other clients on port `7112`.
- Stable controller firmware upgrades through TROVIS-VIEW using the same reliable proxy connection.
- Controller connections via Modbus TCP, transparent RTU-over-TCP, or Serial RTU.
- Docker Compose deployment for Linux servers and NAS systems such as Synology.
- Persistent controller profiles with a responsive browser-based administration interface.
- Multi-client sequence arbitration, safe read retries, protected writes, pacing, and proactive
  reconnects.
- Transparent operation with USR serial-to-Ethernet adapters in protocol mode `None`.
- Controller-neutral Modbus Proxy core without hard-coded register maps or synthetic values.

## Why this Modbus Proxy

I use TROVIS-VIEW with Modbus protocol to manage the configuration of my SAMSON TROVIS 5573-1xxx
heating controller. However, using my USR-TCP232-E2 modbus adapter's `ModbusTCP` mode did not
provide a reliable connection. It caused unstable communication causing failed reads and writes.
Similar problems may also occur with other serial-to-Ethernet adapters that perform their own
Modbus TCP-to-RTU conversion.

The reliable setup is to configure the USR adapter as a `TCP Server` with its protocol mode set to
`None`, and then select `RTU-over-TCP` in the Modbus Proxy controller profile. This keeps the
adapter transparent and lets the Modbus Proxy handle the Modbus TCP-to-RTU framing.

This interoperability problem was the original motivation for developing the TROVIS Modbus Proxy.
The project has since evolved into a more general communication layer with several additional
strengths:

- **Coordinated multi-client access:** TROVIS-VIEW, Home Assistant, Node-RED, TROVIS 55 Pro, and
  other Modbus TCP clients can access the same controller through one Modbus Proxy. Client request sequences are
  queued and kept together to prevent competing applications from causing failed controller reads.
- **Stable firmware upgrades:** With the adapter in transparent `None` mode and the Modbus Proxy
  using `RTU-over-TCP`, serial Modbus RTU frames are transported without being decoded or rewritten
  by the adapter. Their Modbus PDU payloads remain unchanged, avoiding adapter-side protocol
  conversion and providing a stable path for TROVIS-VIEW firmware upgrades.
- **Transparent protocol handling:** Modbus function codes, addresses, and values are forwarded
  unchanged. The Modbus Proxy does not depend on a controller-specific register map or synthetic
  address translation.
- **Flexible controller connections:** The upstream connection can use Modbus TCP, transparent
  RTU-over-TCP, or Serial RTU.
- **Reliable connection management:** Configurable pacing, timeouts, safe read retries, and
  proactive reconnection help stabilize communication with controllers and Ethernet adapters.
- **Controlled maintenance pauses:** Forwarding can be paused without stopping the service. New
  and already queued requests are rejected with Modbus exception `0x0B`; active requests finish
  safely, and nothing is stored for later execution.
- **Proxy scheduling:** Choose **Multi-Client Auto (recommended)** to give TROVIS-VIEW its
  own port and timing, or choose a manual preset. **Advanced timing settings** controls the
  timing for the controller and adapter.
  See [timing configuration](docs/gateway/configuration.md#timing-presets).
- **Protected write operations:** Writes are never repeated after an ambiguous result, reducing
  the risk of unintended configuration changes.
- **Simple self-hosted operation:** Docker Compose deployment, persistent configuration, and a
  browser-based administration interface make the Modbus Proxy suitable for NAS systems and other
  always-on Linux hosts.
- **Operational visibility:** The status interface shows the live connection and queue state
  alongside resettable request, retry, timeout, and reconnect counters.

### Modbus Proxy status

![TROVIS Modbus Proxy status dashboard for Modbus TCP clients and a SAMSON controller](docs/images/gateway-status.png)

*Status overview with forwarding control, resettable counters, and the language selector.*

### Controller connection

![TROVIS Modbus Proxy controller profile showing the Auto scheduling preset and both listener ports](docs/images/controller-connection.png)

*Proxy scheduling in Auto mode with the other clients port and the TROVIS-VIEW port.*

*Both screenshots show an example profile and host name. The status counters show sample values.*

![USR adapter configured for transparent RTU-over-TCP operation](docs/images/usr-adapter-settings.png)

*Adapter example e.g. USR-TCP232-E2 adapter: Socket A uses `TCP Server`, protocol mode `None`, and local port `7112`.*

## Quick start with Docker or Python

### Docker Compose with the latest Docker Hub image (recommended)

The public multi-platform image supports Linux AMD64 and ARM64. Docker selects the correct image
automatically.

```bash
mkdir -p data
sudo chown -R 1000:1000 data
docker compose pull
docker compose up -d
```

Open `http://localhost:8083/`. The standard `compose.yaml` pulls
`docker.io/macsobeck/trovis-proxy:latest`; it does not build the repository's `Dockerfile` and
requires no registry login. The container runs with UID/GID `1000:1000` and publishes
the main Modbus listener on port `7112`.

To use the dedicated TROVIS-VIEW listener, publish TCP port `7113` in Compose and select
**Multi-Client Auto (recommended)** under **Proxy scheduling**. Save and restart the proxy
to apply the settings. See the [Docker instructions for the dedicated port](docs/gateway/installation.md#optional-dedicated-port-for-trovis-view).

**Docker Scout and Perl findings.** Scout reports CVE-2026-151128, CVE-2026-151129
and CVE-2026-148636 against Debian's `perl` source package. Both published 1.2.6 images
(AMD64 and ARM64) contain `perl-base` from that source package. The Perl module
`Module::Load` affected by the two critical CVEs and the module `CPAN::Meta::YAML`
affected by CVE-2026-148636 are absent from both images. This was verified in the
runtime containers on December 18, 2026.

[Debian security tracker: CVE-2026-151128](https://security-tracker.debian.org/tracker/CVE-2026-151128) ·
[CVE-2026-151129](https://security-tracker.debian.org/tracker/CVE-2026-151129) ·
[CVE-2026-148636](https://security-tracker.debian.org/tracker/CVE-2026-148636)

### Native Python

Python 3.12 or newer is required.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,serial]'
mkdir -p data
trovis-gateway --listen-host 0.0.0.0 --listen-port 7112 \
  --admin-host 127.0.0.1 --admin-port 8080 \
  --config-path ./data/config.json
```

Open `http://127.0.0.1:8080/` for a native installation.

Create a controller profile, test its transport connection, and activate it. The connection test
opens only the configured transport and sends no Modbus register request. Environment variables
and CLI arguments provide the initial listener settings. The ports saved under **Proxy scheduling**
apply to the entire proxy and take effect on restart.

Profile data persists in the host directory `./data` and appears as `/data/config.json` in the
Docker container with mode `0600`. A stored access key is masked in the API and UI and is not
logged, exposed as a metric, or injected into protocol traffic.

## Installation guides

Choose the [English installation guide](docs/gateway/installation.md) or the
[German installation guide](docs/gateway/installation.de.md) for:

- Docker and Docker Compose prerequisites;
- Synology NAS deployment, bind mounts, UID/GID ownership, and persistent storage;
- controller profiles for Modbus TCP, RTU-over-TCP, and Serial RTU;
- USR serial-to-Ethernet adapter settings;
- TROVIS-VIEW network configuration;
- upgrades, backups, diagnostics, and troubleshooting.

## Safety model

- Downstream Unit IDs are recorded and restored in responses; the active profile's Unit ID
  is used upstream.
- FC01–04 reads may retry after a clear transport failure.
- FC05/06/0F/10 writes never retry after an ambiguous result.
- Unknown and vendor-specific function codes are forwarded opaquely and are traceable.
- All Modbus PDUs, including FC01 addresses, are forwarded unchanged.
- Scheduled TCP renewal is due after 25 seconds by default and runs at the next client sequence
  boundary.
- All requests to a controller are serialized and paced. Consecutive requests from one connected
  client retain short-lived affinity so another client cannot interleave a polling sequence.

See [Modbus Proxy architecture](docs/gateway/architecture.md),
[configuration](docs/gateway/configuration.md), and
[protocol safety](docs/gateway/protocol-safety.md). Release changes are recorded in the
[changelog](CHANGELOG.md).

## Frequently asked questions

### Which applications can I connect to the proxy?

TROVIS-VIEW, Home Assistant, Node-RED, TROVIS 55 Pro, and other applications can access the proxy
through **Modbus TCP** when they support this connection mode.

### How do I connect an application to the proxy?

Select **Modbus TCP** in the application and enter the proxy host's IP address or DNS name and port
**`7112`**. Choose the transport from the proxy to the controller separately in the controller
profile.

### How do I connect the SAMSON TROVIS 557x HACS integration in Home Assistant?

In the connection dialog of the
[Home Assistant TROVIS integration](https://github.com/Tom-Bom-badil/samson_trovis_557x),
select **Enter manually** in the interface dropdown. Enter the proxy's IPv4 address and
its Modbus port, for example `192.168.1.40:7112`. This format selects native Modbus TCP.
DNS names failed in the tested setup, so use the IP address. Use the unit ID configured
on your controller.

When reopening the configuration dialog, the saved address may be highlighted in orange
as **Unknown item**. Home Assistant's serial-port selector returns to its device list,
where a manually entered Modbus TCP address may be absent. To change the configuration,
select **Enter manually** again, re-enter the address, and submit. If sensor values stop
updating, check the integration's logs and the proxy's connection status.

The `socket://` prefix selects RTU-over-TCP, which is intended for direct access to
a transparent serial-to-Ethernet adapter. The proxy uses its configured controller
transport independently.

### Can multiple applications access the same controller at the same time?

Yes. The proxy processes requests to the controller one at a time. It keeps related requests from
one client together within a configurable time window. Home Assistant or Node-RED requests may
briefly wait while TROVIS-VIEW reads the configuration.

### Which heating controllers are supported?

The documented setup was tested with a **SAMSON TROVIS 5573-1xxx**. Other controllers can be used
when they support communication over **Modbus TCP**, **RTU-over-TCP**, or **Serial RTU**.

### How do I configure a USR serial-to-Ethernet adapter?

Set Socket A on the adapter to **`TCP Server`** and its protocol mode to **`None`**. Select
**`RTU-over-TCP`** in the proxy's controller profile. Your applications connect to the proxy over
**Modbus TCP**.

### Can I run the proxy on a NAS such as Synology?

Yes. On a NAS such as Synology with a container manager, you can run the proxy with Docker Compose.
Controller profiles are stored in the mounted data directory and remain available after a
container update.

### Why can a second read in TROVIS-VIEW fail?

In the tested setup, the first read after restarting TROVIS-VIEW succeeds reliably. On the second
read, TROVIS-VIEW uses a different request sequence and may display an error. The same behavior
occurs with a direct connection to the USR adapter, independently of the proxy. Restarting
TROVIS-VIEW allows another read.

## License

The project code is licensed under the [GNU General Public License, version 2 only](LICENSE)
(`GPL-2.0-only`).
See the [license notice](LICENSE-NOTICE.md) for a summary of the terms.
See the [license review](docs/licenses.md) for dependencies and reference materials.

## Development assistance

This repository was developed and is maintained by macsobeck with assistance from OpenAI Codex
for code analysis, implementation, testing, documentation, and release preparation. All changes
are reviewed and published by the repository maintainer.

## Development

```bash
pytest
ruff check .
git diff --check
```

The default suite uses only local fake servers and never requires real hardware. The legacy
research CLI remains available as `trovisctl`; its hardware workflow stays read-only. See
[hardware validation](docs/hardware-validation.md) before connecting it to a controller.

## Repository layout

- `src/trovis_gateway/`: generic Modbus Proxy, transports, configuration, API, and admin UI.
- `src/trovis_manager/`: device-specific read-only integration harness.
- `tests/gateway/`, `tests/unit/`, `tests/integration/`: automated coverage.
- `reference/`: immutable source artifacts and derived FW 3.09 research data.
- `docs/`: architecture, safety evidence, and research findings.
