# Licences and data protection

## Source data

| Item | Value |
|---|---|
| Dataset | *Stations Vélo'v de la Métropole de Lyon – disponibilités temps réel* |
| Producer | Métropole de Lyon, in partnership with JCDecaux |
| Portal | data.grandlyon.com, mirrored on data.gouv.fr: <https://www.data.gouv.fr/datasets/stations-velov-de-la-metropole-de-lyon-disponibilites-temps-reel> and transport.data.gouv.fr: <https://transport.data.gouv.fr/datasets/stations-velov-de-la-metropole-de-lyon-disponibilites-temps-reel> |
| Licence | **Licence Ouverte / Open Licence 2.0 (Etalab)**: <https://www.etalab.gouv.fr/licence-ouverte-open-licence/> |
| Feed statement | `system_information.json` → `license_url`: <https://developer.jcdecaux.com/files/Open-Licence-fr.pdf> |
| Checked | 2026-11-30, from the data.gouv.fr dataset record (licence id `lov2`, update frequency "continuous", description "rafraîchie toutes les minutes") and from the feed itself. The data.grandlyon.com page renders only with JavaScript and was not read automatically; check it by hand before publication. |

### What the Licence Ouverte 2.0 allows

The licence allows reproducing, copying, adapting, modifying, extracting, transforming and redistributing the data, including for commercial use. It has two conditions:

1. **Attribution.** Cite the producer and the date of the last update of the data.
2. **No misrepresentation.** Do not imply that the producer endorses the reuse or its results.

Consequences for this project:

| Material | May be redistributed? | Under which terms |
|---|---|---|
| Raw snapshots (`velov.sqlite`, or extracts of it) | Yes | Licence Ouverte 2.0, with attribution. Not published here only because of its size (~110 MB, growing); available on request. |
| Derived datasets (`data/derived/`: station list, coverage, 5-minute profiles) | Yes | Published under Licence Ouverte 2.0 with the attribution below (see `data/LICENSE.md`). The licence is compatible with CC BY 4.0 and ODC-BY, so the files can be combined with data under those licences. |
| Maps and figures | Yes | Same attribution in the figure or page footer. |
| Names "Vélo'v" and "JCDecaux" | Trademarks, outside the licence | Use only to describe the source. Pages carry "unofficial visualisation". |

**Attribution to use:**

> Source: Métropole de Lyon / JCDecaux, Vélo'v GBFS feed (data.grandlyon.com), Licence Ouverte 2.0. Data collected from 2026-10-15; last update: *date of the last snapshot used*. Unofficial visualisation.

The date of the last snapshot is in `data/derived/manifest.json` (`data_last_snapshot`).

## Basemap

The map page uses OpenStreetMap standard tiles (`tile.openstreetmap.org`), with the attribution "© OpenStreetMap contributors" (ODbL), under the OSM Foundation tile usage policy: <https://operations.osmfoundation.org/policies/tiles/>. That policy fits a low-traffic page. For heavy traffic, switch `L.tileLayer` in `web/app.js` to a provider with its own terms. CARTO basemaps now require an API key.

## Code

The code (`src/`, `tests/`) is under the **MIT licence**, `Copyright (c) 2026 Fabio Sartori`. See `LICENSE`. MIT is short, widely understood and allows reuse with attribution. The copyright notice keeps authorship.

## Data protection (GDPR)

- **Station level only.** The feed contains counts of bikes and docks per station, station status flags and station metadata. It contains no user identifiers, no trips, no bike identifiers and no locations of people. The project stores only those fields.
- **No personal data is collected, inferred or joined.** Departures and arrivals are net changes per station and minute. They cannot be linked to a person.
- **Future trip inference stays aggregated.** If trips are ever inferred from station changes (not planned in this version), they will be produced only as counts between stations or zones aggregated over time windows. It will never be presented as individual trips. Joining any source that contains personal data (user accounts, phone traces, individual trip records) would need its own GDPR assessment (legal basis, impact assessment, retention) before any work starts.
- **Server logs.** The collector makes outgoing requests only. It identifies itself to the publisher with a contact string in the User-Agent, which is the only information it sends.
