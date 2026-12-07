<h1 align="center">F1 Analytics</h1>

<p align="center">
  Local Formula 1 pit wall monitor, synchronized live race replay, and OpenF1 telemetry pipeline built with Go, PostgreSQL, Python, and vanilla JS.<br>
  <sub>Monitor local de pit wall para Fórmula 1 com replay sincronizado ao vivo e pipeline de telemetria OpenF1 em Go, PostgreSQL, Python e JS puro.</sub>
</p>

> **Unofficial.** F1 Analytics is an independent project and is not affiliated with, endorsed by, or sponsored by Formula 1, the FIA, or OpenF1. "F1" and "Formula 1" are trademarks of Formula One Licensing B.V.

---

<p align="center">
  <img src="assets/live-pitwall.png" alt="F1 Analytics — Live Pit Wall mode" width="100%">
</p>

## What it does

- **Live Pit Wall mode (`● Ao Vivo`).** Replays the race second by second from treated OpenF1 data with playback speeds (`1×`–`10×`), lap jump (`V1`–`V58`), and a TV delay slider (`0`–`60 s`) synchronized across all four tabs (`Cabine`, `Estratégia`, `Corrida`, and `Classificação`).
- **Live 2D map & 3D canvas modal.** Renders Albert Park as an SVG circuit with colored `S1` / `S2` / `S3` sector arcs, start/finish marker, wind compass, focus/all driver labels (`Rótulos: Foco` / `Todos`), and smooth follow-cam (`Seguir`). **Expandir 3D** opens a fullscreen `<canvas>` perspective view (`3D Livre`, `Seguir A`, `Topo 2D`) with extruded asphalt, glowing trails, corner numbers, drag-to-orbit, zoom, and `Esc` to close.
- **Dual cockpit & sector splits.** Tracks speed, live speed delta, gear, RPM, throttle, brake state, tyre compound/age, and last completed `S1` / `S2` / `S3` splits side-by-side for **Piloto A** vs. **Rival B** (click any car or tower row to set Driver A, `Shift+click` to set Rival B).
- **Timing Tower, Pit Window & live alerts.** Shows the 22-car live order with Pirelli compound badges, tyre age, intervals, gaps to leader, DRS indicators, estimated pit-rejoin window, catch-up/pace trend projections, and a live feed of Race Control, DRS, pit stop, and overtake events.
- **Historical Engineering mode (`Histórico`).** Covers all five sessions of the 2026 Australian Grand Prix (`Practice 1`, `Practice 2`, `Practice 3`, `Qualifying`, `Race`) with same-driver lap comparison or 2-driver comparison across speed trace, cumulative delta, 60 fps RPM trace, OpenF1 mini-sectors, theoretical best lap, corner passage estimates (`C1`–`C14`), tyre stint Gantt timeline, degradation curves, weather, lap chart, overtakes, and standings.
- **Zero-scroll desktop UI.** Single-screen `100dvh` dark interface built with vanilla HTML, CSS, and JS modules served directly by Go — no Node.js runtime or bundler needed.
- **Layered OpenF1 → PostgreSQL pipeline.** Python CLI ingests OpenF1 API payloads with full lineage into `raw`, transforms typed entities and track-matched telemetry into `core`, and precomputes lap/sector/track metrics into `mart`.

> **UI language note:** While this repository documentation is in English, the dashboard interface labels are currently written in Brazilian Portuguese (`pt-BR`).

## Views

<table>
  <tr>
    <td width="50%">
      <img src="assets/live-3d-modal.png" alt="Expandir 3D modal view"><br>
      <sub><b>Expandir 3D modal</b> — extruded circuit perspective, S1/S2/S3 highlights, trails, and live speed/gear HUD.</sub>
    </td>
    <td width="50%">
      <img src="assets/telemetry-replay.png" alt="Historical telemetry replay view"><br>
      <sub><b>Historical Telemetry</b> — speed, cumulative delta, RPM trace, mini-sectors, corner estimates, and lap replay.</sub>
    </td>
  </tr>
</table>

## Modes & tabs

Selecting a driver, rival, or point in time syncs across all four top navigation tabs:

| Tab | `Histórico` mode | `● Ao Vivo` mode |
|---|---|---|
| **Telemetria / Cabine** | Track telemetry replay, speed/delta/RPM charts, mini-sectors, corner `C1`–`C14` estimates, lap history | Live 2D map, `Expandir 3D` modal, Dual Cockpit, Timing Tower, Pit Window, Pace Trend, Live Alerts |
| **Estratégia** | Full-session Pirelli stint Gantt, clean-lap degradation curves, pit stop summary & projections | Progressively masked to the current live display time and completed stints |
| **Corrida** | Track weather & rain chart, filterable Race Control timeline, lap position chart, intervals, overtakes | Synchronized live weather snapshot, intervals, and Race Control/overtake history up to current race time |
| **Classificação** | Qualifying Q1/Q2/Q3 breakdown, session results, driver & constructor standings | Live classification & session standings synced to the active driver/rival selection |

## Architecture

```text
OpenF1 REST API ──▶ Python CLI (ingest / treat) ──▶ PostgreSQL 16 (raw / core / mart)
                                                            │
                                                            ▼
                  Vanilla JS UI ◀── JSON + SSE window ── Go 1.23 API server
```

PostgreSQL is organized into three schemas defined in [`database/schema.sql`](database/schema.sql):

| Schema | Purpose | Key tables |
|---|---|---|
| `raw` | Immutable API lineage & payload audit | `ingestion_runs`, `api_responses`, `api_records`, `response_records` |
| `core` | Typed F1 domain & track-matched telemetry | `meetings`, `sessions`, `driver_entries`, `circuit_versions`, `track_reference_points`, `track_corners`, `laps`, `car_telemetry`, `location_samples`, `stints`, `weather`, `session_results`, `qualifying_results`, `championship_driver_snapshots`, `championship_team_snapshots`, `starting_grid`, `position_samples`, `interval_samples`, `pit_stops`, `race_control_events`, `overtakes` |
| `mart` | Precomputed lap & corner dashboard metrics | `driver_session_summary`, `driver_lap_metrics`, `driver_track_metrics` |

## API

The Go server ([`server/main.go`](server/main.go), [`server/live.go`](server/live.go)) serves both the static frontend and the JSON / SSE API on the same port:

| Endpoint | Parameters | Description |
|---|---|---|
| `GET /api/v1/sessions` | — | Lists available sessions for the loaded meeting (`Australia 2026`). |
| `GET /api/v1/session` | `session_key` (optional, default `11234`) | Session metadata, circuit geometry/corners, drivers, laps, and sector splits. |
| `GET /api/v1/telemetry` | `driver`, `lap`, optional `session_key` | High-frequency speed, throttle, brake, gear, RPM, and track-position samples for one lap. |
| `GET /api/v1/strategy` | optional `session_key` | Stints, pit stops, clean-lap degradation points, and pit-loss inputs. |
| `GET /api/v1/race-context` | optional `session_key` | Weather samples, race control events, lap positions, intervals, overtakes, results, qualifying, and standings. |
| `GET /api/v1/live/meta` | optional `session_key` | Race clock timeline, weather, stints, starting grid, race control, pit stops, and overtakes for live replay. |
| `GET /api/v1/live/window` | `from`, `to` (`0 <= from < to`, max `180s`), optional `session_key` | Compressed per-car telemetry window `[t, trackPos, speed, gear, throttle, brake, rpm, lap]`. |
| `GET /api/v1/live/stream` | `from` (default `0`), `rate` (`> 0`, default `1`), optional `session_key` | Server-Sent Events (`SSE`) ticker emitting synchronized race-clock frames. |

## Running locally

### Requirements

- **Go** `1.23+`
- **Python** `3.12+`
- **Docker** (PostgreSQL `16-alpine` via Docker Compose)

### 1. Start PostgreSQL & install Python dependencies

```bash
python -m pip install -e '.[dev]'
docker compose up -d postgres
```

### 2. Load sample fixtures or ingest an OpenF1 meeting

```bash
# Load bundled sample JSON payloads into RAW and build CORE/MART
python -m f1_analytics.cli ingest-samples
python -m f1_analytics.cli treat

# Or fetch a full OpenF1 meeting (e.g. meeting_key 1219 / 1279) and build CORE/MART
python -m f1_analytics.cli ingest-meeting 1279
python -m f1_analytics.cli treat
```

### 3. Launch the monitor server

With treated PostgreSQL data ready, run from the repository root:

```bash
./scripts/monitor
```

Open [`http://127.0.0.1:8765`](http://127.0.0.1:8765). `scripts/monitor` ensures PostgreSQL is up, points Go to the local `frontend/` directory, and starts the server (`Ctrl+C` to stop).

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql://postgres:postgres@127.0.0.1:55432/f1_analytics?sslmode=disable` | Target PostgreSQL connection string for CLI and Go server. |
| `POSTGRES_PORT` | `55432` | Host port mapped to container PostgreSQL `5432`. |
| `LISTEN_ADDR` | `127.0.0.1:8765` | Bind address for the Go HTTP server. |
| `FRONTEND_DIR` | `./frontend` (via `scripts/monitor`) | Directory serving `index.html`, `/modules`, `/styles`, and `/portraits/2026`. |

## Quality & tests

```bash
# Python lint & formatting
ruff check src tests
ruff format --check src tests

# Unit tests (no database required)
pytest -m 'not integration'

# End-to-end integration test (requires running PostgreSQL)
DATABASE_URL='postgresql://postgres:postgres@localhost:55432/f1_analytics' pytest -m integration

# Go static check
go -C server vet ./...
```

## Project layout

```text
frontend/
  index.html                 dashboard shell, session controls, 100dvh bento layout
  modules/
    live-cabine.js           live replay controller, 2D SVG map, Dual Cockpit, 3D canvas modal
    live-strategy.js         live Timing Tower, Pit Window, pace trend, and alert feed
    telemetry.js             historical RPM trace, mini-sectors, and lap insights
    strategy.js              stint Gantt timeline, degradation chart, pit stop summary
    race.js                  weather, race control, lap chart, intervals, overtakes, standings
  styles/                    view-scoped CSS stylesheets
  portraits/2026/            2026 grid driver portraits (.webp)
server/
  main.go                    HTTP router, static serving, and historical API handlers
  live.go                    live race window slicer and SSE clock stream
  *.sql                      embedded SQL queries for sessions, telemetry, strategy, race, live
src/f1_analytics/
  cli.py                     ingest-samples, ingest-meeting, and treat CLI entrypoints
  source.py                  OpenF1 client and fixture reader
  raw_store.py               PostgreSQL RAW lineage persistence
  transform.py               telemetry map matching, lap alignment, and MART aggregation
  pipeline.py                ingestion and treatment orchestration
database/schema.sql          PostgreSQL schemas (raw, core, mart)
scripts/monitor              one-command local Postgres + Go server launcher
docker-compose.yml           PostgreSQL 16-alpine service definition
tests/                       unit and PostgreSQL integration tests
assets/                      README screenshots
LICENSE                      All Rights Reserved notice
```

## License

All rights reserved — this repository is publicly visible solely for viewing and following the project's progress. See [LICENSE](LICENSE).
