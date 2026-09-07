# F1 Telemetry — Raw Ingestion and Dashboard Treatment

Status: ready-for-agent

## Problem Statement

O produto precisa transformar os dados da OpenF1 em uma base confiável para um painel de telemetria. Um analista deve conseguir selecionar um meeting, uma session e pilotos específicos para comparar treinos, classificação e corrida, entendendo onde um piloto ganhou ou perdeu tempo.

A fonte retorna objetos JSON por endpoint, com campos opcionais, timestamps em texto, arrays, valores nulos e chaves que só são únicas dentro de uma session. A localização do carro também não vem como distância ao longo do circuito nem como identificador de Corner. Sem uma camada RAW auditável e uma etapa explícita de tratamento, não será possível reprocessar dados, detectar correções da fonte ou produzir comparações confiáveis.

O problema central desta especificação é definir como ingerir, preservar, deduplicar e transformar os dados da OpenF1 no PostgreSQL sem perder o payload original e sem misturar dados de meetings ou sessions diferentes.

## Solution

Construir um pipeline histórico-first em Python usando Pandas, com PostgreSQL como armazenamento principal.

O pipeline terá três etapas:

1. Registrar cada execução e cada chamada da OpenF1.
2. Persistir a resposta original e seus source records na camada `raw`, de forma append-only e rastreável.
3. Ler a camada `raw`, normalizar tipos e relacionamentos, enriquecer os dados com o Track reference e gravar tabelas de domínio e Dashboard metrics.

A camada RAW armazenará as respostas completas em JSONB e os objetos individuais em registros deduplicáveis. A camada tratada converterá timestamps para UTC, resolverá relações por `meeting_key`, `session_key` e `driver_number`, normalizará os arrays de classificação e criará a associação aproximada entre Location sample, Car telemetry sample, Track position e Corner.

O resultado será uma base pronta para ser consumida posteriormente

## User Stories

1. As a data engineer, I want to run an ingestion for a selected year and meeting, so that the pipeline can load only the required historical scope.
2. As a data engineer, I want to discover all sessions belonging to a meeting, so that Practice, Qualifying and Race data are connected to the same event.
3. As a data engineer, I want each ingestion execution to have a unique run identifier, so that its requests, records and errors can be audited.
4. As a data engineer, I want to store the complete original API response, so that data can be reprocessed when the transformation logic changes.
5. As a data engineer, I want to store the request URL and parameters, so that every raw response can be reproduced and explained.
6. As a data engineer, I want to record HTTP status, fetch time and errors, so that an incomplete ingestion is visible instead of silently producing partial data.
7. As a data engineer, I want transient API failures to be retried, so that temporary network problems do not invalidate a run.
8. As a data engineer, I want a repeated request with the same record version to be deduplicated, so that scheduled ingestion does not create duplicate analytical rows.
9. As a data engineer, I want corrected source records to be preserved as new versions, so that historical changes are not hidden by an update.
10. As a data engineer, I want raw records to remain independent of ingestion order, so that sessions and drivers can arrive in any order.
11. As a data engineer, I want the payload to remain unchanged in RAW, so that source arrays, nulls, strings and undocumented fields remain available.
12. As a data engineer, I want source schema changes to be tolerated in RAW, so that new fields do not break ingestion.
13. As a data engineer, I want every source record to have a logical deduplication key, so that the pipeline can identify the same source object across repeated calls.
14. As a data engineer, I want timestamps to be standardized during treatment, so that samples from different endpoints can be joined in UTC.
15. As a data engineer, I want source dates to remain available alongside parsed dates, so that parsing decisions can be audited.
16. As a data analyst, I want to select a circuit and season, so that I can investigate a specific Track reference.
17. As a data analyst, I want to see all available sessions for a meeting, so that I can compare Practice 1, Practice 2, Practice 3, Qualifying and Race.
18. As a data analyst, I want each Driver entry to be linked to a session, so that a driver number is never interpreted as globally unique.
19. As a data analyst, I want to inspect best laps and sector durations, so that I can identify where the overall time difference was created.
20. As a data analyst, I want to compare lap pace between drivers, so that I can separate a single fast lap from consistent performance.
21. As a dashboard user, I want to see speed, throttle, brake, RPM, gear and DRS over a lap, so that I can compare the driving behavior of two pilots.
22. As a dashboard user, I want telemetry from different endpoints to be synchronized by time, so that the car state can be displayed together with its location.
23. As a data analyst, I want a Track reference versioned by circuit and year, so that changed layouts do not use the wrong coordinate map.
24. As a dashboard user, I want to see the car trajectory over the circuit, so that I can understand the spatial context of a performance difference.
25. As a dashboard user, I want track coordinates to be converted into Track position, so that different laps can be compared on the same horizontal axis.
26. As a dashboard user, I want track samples to be associated with a Corner when possible, so that the panel can show entry, braking, minimum speed and exit metrics by corner.
27. As a data analyst, I want matching to use temporal continuity, so that nearby sections of the circuit do not cause implausible jumps in the inferred location.
28. As a data analyst, I want map-matching quality and unmatched samples to be measurable, so that low-confidence comparisons are not presented as exact telemetry.
29. As a dashboard user, I want to compare speed traces by Track position, so that I can see where one driver gains or loses time.
30. As a dashboard user, I want delta metrics by sector and Corner, so that the panel explains the contribution of each region to the lap time.
31. As a dashboard user, I want to compare speed trap and straight-line speed, so that I can identify differences in acceleration, DRS usage or terminal speed.
32. As a dashboard user, I want to see tire compound and age for each lap, so that pace comparisons account for stint context.
33. As a dashboard user, I want to see pit stops and lane duration, so that race performance is not interpreted without strategy context.
34. As a dashboard user, I want to see position and interval evolution during a Race, so that pace and finishing position can be distinguished.
35. As a dashboard user, I want weather observations associated with a session, so that changes in track temperature, rain and wind are visible beside performance metrics.
36. As a dashboard user, I want race control and overtake events in a timeline, so that incidents and position changes can be considered during analysis.
37. As a data analyst, I want qualifying phases represented separately, so that Q1, Q2 and Q3 arrays are not treated as scalar lap times.
38. As a data analyst, I want lapped-driver gaps and numeric gaps represented safely, so that values such as `+1 LAP` do not break numeric analysis.
39. As a data engineer, I want affected treated data to be rebuilt from RAW, so that a change in a metric does not require fetching the source again.
40. As a data engineer, I want data quality checks for missing keys, duplicate source records and invalid timestamps, so that bad data is blocked before reaching the dashboard.
41. As a data engineer, I want a run summary with requested, successful, failed and processed records, so that ingestion health can be monitored.
42. As a backend developer, I want stable treated tables with documented semantics, so that the Go API does not depend on OpenF1 response shapes.
43. As a dashboard developer, I want precomputed Dashboard metrics, so that the React panel can render comparisons without scanning all raw telemetry.
44. As a product user, I want historical data from available seasons to be queryable, so that I can investigate performance across multiple circuits and years.
45. As a product user, I want the panel to distinguish observed data from inferred metrics, so that a map-matched Corner result is not confused with an official setup measurement.

## Implementation Decisions

- Python is the ingestion and treatment language. Pandas is the standard library for tabular normalization, joins, type conversion and metric calculation.
- PostgreSQL is the system of record for the RAW and treated layers. 
- The database will use a `raw` schema for source preservation. Treated domain tables and Dashboard metrics will live in separate schemas so that source data is not confused with analytical data.
- The RAW layer will have four essential physical tables: `raw.ingestion_runs`, `raw.api_responses`, `raw.api_records` and `raw.response_records`.
- `raw.ingestion_runs` will identify a pipeline execution and contain source, lifecycle timestamps, status, pipeline version and failure information.
- `raw.api_responses` will contain one row per HTTP request, including endpoint, complete request URL, request parameters, request fingerprint, HTTP status, fetch timestamp, complete JSONB payload, payload hash and record count. Failed calls will retain error information even when no payload is available.
- `raw.api_records` will contain one row per object extracted from an API response. It will retain the complete object in JSONB, an endpoint name, a source logical key, a source-key hash, a record hash and first-seen metadata.
- `raw.response_records` will preserve the many-to-many lineage between a response and its deduplicated source records. Its primary key will be the pair of internal response and record identifiers.
- Internal surrogate identifiers will be used as physical primary keys in RAW. OpenF1 identifiers will be stored as source keys and will not be used as globally unique database identifiers.
- Repeated records with the same endpoint, source-key hash and record hash will be deduplicated. The same source key with a changed payload hash will create a new raw record version. RAW will be append-only; treatment will select the latest valid version for a canonical view.
- The principal source logical keys are: `meeting_key` for meetings; `session_key` for sessions; `session_key + driver_number` for drivers; `session_key + driver_number + lap_number` for laps; `session_key + driver_number + date` for car data and location; `session_key + driver_number + stint_number` for stints; `session_key + date` for weather; `session_key + driver_number` for session results and starting grid; `session_key + driver_number + date` for positions and intervals; `session_key + driver_number + lap_number + date` for pit events; `session_key + date + message hash` for race control; and the session, timestamp, participating drivers and resulting position for overtakes.
- Championship driver records will use `session_key + driver_number`; championship team records will use `session_key + team_name`.
- Circuit information obtained from `circuit_info_url` will be ingested as source data using `circuit_key + year` as its logical key. It will be treated as a versioned Track reference, not as an unversioned circuit lookup.
- No foreign keys between OpenF1 source entities will be required in RAW because endpoints may arrive out of order and source records can be incomplete. Internal lineage foreign keys between the four RAW tables are required.
- All ingestion timestamps and parsed source timestamps will use UTC-aware timestamp semantics. Original timestamp strings remain inside the raw payload.
- The ingestion client will execute requests sequentially within a run, use explicit timeouts, retry transient failures with bounded backoff, and record each attempt outcome. The pipeline will use API filters to bound exploratory and historical requests.
- The initial ingestion scope will cover meetings, sessions, drivers, laps, car data, location, stints, weather, session results, starting grid, positions, intervals and pit data. Race control, overtakes and championship snapshots will be retained as supporting datasets. Team radio is not required for the first Dashboard metrics.
- The treated layer will contain typed domain data for meetings, sessions, Driver entries, circuit versions, Track reference points, Corners, laps, car telemetry, location samples, stints, pit stops, weather, session results, starting grids, positions, intervals and race events.
- The treated layer will use typed nullable columns instead of forcing missing values into zero or empty strings. Numeric fields will remain numeric where the source semantics permit it.
- Qualifying `duration` and `gap_to_leader` arrays will be normalized into phase-level records for Q1, Q2 and Q3. Scalar race or practice values will not be placed in the same field without an explicit semantic indicator.
- Gap values that contain lap text will retain the original value and expose a nullable numeric representation only when conversion is valid.
- Mini-sector arrays will be retained as arrays in the treated representation. They may be expanded for qualifying analysis, but they are not a required source of race Corner metrics because the source documentation states that segments are unavailable during races.
- Driver identity will not be inferred from `driver_number` alone across seasons. A treated Driver profile may use normalized name and acronym information, while the authoritative participation key remains `session_key + driver_number`.
- The map-matching treatment will project each Location sample onto the nearest valid Track reference segment, calculate distance or normalized Track position, and associate the nearest Corner anchor when it falls inside a configured region.
- Map matching will use continuity from the previous sample to avoid jumping between nearby sections of a circuit. Samples in the pit lane, off-track areas or with excessive projection error will be marked with a quality status rather than silently assigned to a Corner.
- Car telemetry and Location samples will be joined by session, Driver entry and nearest UTC timestamp with a configured tolerance. The join will retain the original sample identifiers and the matching quality.
- Lap assignment will use the lap start timestamp and lap duration as an approximate boundary, supplemented by Track position wraparound where needed. The approximation will be exposed in data quality metadata.
- Initial Dashboard metrics will include best lap, lap pace, sector durations and deltas, speed maximum, speed trap, average speed, throttle percentage, braking events, DRS observations, stint context, position gain, pit context and Corner or Track-position deltas.
- Derived metrics will be persisted in Dashboard-oriented tables such as driver session summaries, driver lap metrics and driver Track metrics. The Dashboard will not calculate the full telemetry transformation on every request.
- Metrics will identify whether they are directly observed, calculated from observed data or inferred through map matching. The product will not describe an inferred setup cause as a measured fact.
- The data contract will expose `meeting_key`, `session_key`, `driver_number`, `lap_number`, UTC timestamp, source lineage and metric quality wherever applicable. This contract will be consumed later by the Go backend and React frontend.
- The current design is historical-first. OpenF1 historical data is available from 2023 according to the source documentation; real-time access depends on the source subscription and is not a requirement for the first implementation.

## Testing Decisions

- Tests will verify externally visible behavior at the highest available seam: a complete pipeline run from a local OpenF1 HTTP fixture through RAW PostgreSQL persistence, Pandas treatment and Dashboard-ready tables.
- The repository currently has no application test prior art, so the first tests will establish the pattern instead of copying an existing suite.
- Tests will use recorded API sample responses rather than depend on the live OpenF1 service. A local PostgreSQL instance or disposable PostgreSQL container will be used for persistence tests.
- Good tests will assert stored records, deduplication, lineage, transformed values and quality flags. They will not assert private helper functions, internal class structure or implementation-specific SQL formatting.
- A successful run test will prove that all required response types can be stored and transformed.
- An idempotency test will execute the same request twice and prove that the canonical raw record count does not grow with an identical source version.
- A versioning test will replay a source key with a changed payload and prove that the original raw version remains available while treatment selects the latest valid version.
- A lineage test will prove that a treated record can be traced back to its source response, request parameters and ingestion run.
- An error test will simulate an HTTP failure and prove that the run records the failure without fabricating treated rows.
- A schema-variation test will cover missing optional fields, null values, new source fields, arrays and mixed scalar or array qualifying values.
- A timestamp test will prove that timezone-aware timestamps are parsed consistently and that nearest-time joins do not cross sessions or Driver entries.
- A source-key test will prove that the same `driver_number` in different sessions remains distinct and that lap numbers are scoped to session and Driver entry.
- A map-matching test will use a circuit fixture with Track reference points and Corner anchors and prove that progress is continuous, valid samples receive Track position, and excessive-distance samples are marked low quality.
- A map-matching edge-case test will cover pit-lane points, missing coordinates, circuit sections with nearby parallel lines and lap wraparound.
- A metric test will prove sector deltas, speed summaries, tire context and position changes from known fixture values.
- A qualifying test will prove that Q1, Q2 and Q3 array values are represented as separate phase-level values and are not coerced into a single numeric scalar.
- A race test will prove that unavailable race mini-sector arrays do not block lap or telemetry metrics.
- A data quality report test will prove that each run exposes requested calls, successful calls, failed calls, raw records and treated records.
- Contract tests will validate the columns and semantic types required by the future Go API without binding the tests to a particular frontend chart implementation.

## Out of Scope

- Implementing the Go backend or React frontend.
- Defining the final REST endpoints for the Dashboard.
- Real-time streaming, WebSockets and live alerting.
- Authentication, billing or OpenF1 subscription management.
- Recovering exact car setup values such as wing angle, suspension, fuel load, ERS mode, steering angle, brake pressure or tire temperature.
- Claiming causal proof that a specific setup change produced a performance gain.
- Exact official telemetry precision equivalent to Formula 1 or FIA systems.
- Automatic extraction of curve names when the Track reference does not provide a reliable Corner anchor.
- Video synchronization, onboard footage analysis and radio transcription.
- Predictive modeling, driver ranking models and machine learning-based performance attribution.
- Replacing raw source history with only the latest transformed values.
- Treating overtake records as a complete official record of on-track passes.
- Making team radio a required input for the initial Dashboard.

## Further Notes

- The generated API samples are heterogeneous: several endpoints use different meetings and sessions. They are useful for schema inspection but must not be joined as one race. Production joins must use `meeting_key`, `session_key`, `driver_number` and the appropriate lap or timestamp key.
- The sample `car_data` response contains only two rows because it was filtered by speed. A full session ingestion will have materially higher volume and must be tested separately for throughput and storage behavior.
- OpenF1 car telemetry and location are sampled at approximately 3.7 Hz. This supports comparative behavior analysis but limits the precision of braking-point and apex claims.
- The Track reference is an auxiliary source exposed through the meeting's circuit information URL. It must be cached and versioned by circuit and year.
- The first fixture can use Singapore 2023 because the current samples include its five sessions and circuit metadata. Antonelli-specific analysis will require meetings and sessions in which his Driver entry exists, beginning with the seasons available from the source.
- The first implementation should prioritize one complete meeting, validate the end-to-end pipeline, and only then expand ingestion across seasons and circuits.
