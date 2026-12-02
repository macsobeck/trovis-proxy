# License Review

The project code is licensed under the [GNU General Public License, version 2 only](../LICENSE)
(`GPL-2.0-only`).

Research used the following repositories at pinned revisions:

| Project | Revision | License | Use in this repository |
|---|---|---|---|
| `trovis-modbus_python-library` | `c4a8349` | Apache-2.0 | Behavioral and matrix research; possible future dependency. |
| `samson_trovis_557x` | `ebfeaaa` | Apache-2.0 | Behavior, integration, discussions, and FW evidence. |
| `modbus-connection` | `28ebad9` | Apache-2.0 | Optional live dependency and architecture reference. |
| Pydantic | runtime dependency | MIT | Validation and serialization. |

The Phase-1 implementation was written for this repository. Source locations
are cited in documentation and matrix metadata. Dependencies carry their own
licenses and notices.

The optional `live` extra installs Apache-2.0-licensed `modbus-connection`
separately for the research CLI. The standard wheel and proxy container ship
without that library. GPL-2.0-only and Apache-2.0 are incompatible for
distribution as a combined work. See the [Apache Software Foundation's
compatibility guidance](https://www.apache.org/licenses/GPL-compatibility.html).

Official SAMSON manuals and local TROVIS-VIEW exports carry their respective
rights. Before distributing supplied PDFs or `.tro_55xx` files, confirm
permission to redistribute them. Publish only derived facts that are permitted
to be shared when redistribution rights are unavailable.
