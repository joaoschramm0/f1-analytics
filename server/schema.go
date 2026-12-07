package main

import "context"

func (a *api) prepareQueries(ctx context.Context) error {
	var hasLiveBounds, hasLapTelemetry bool
	err := a.db.QueryRow(ctx, `
		SELECT to_regclass('mart.session_live_bounds') IS NOT NULL,
			EXISTS (
				SELECT 1 FROM information_schema.columns
				WHERE table_schema = 'mart' AND table_name = 'driver_lap_metrics'
					AND column_name = 'has_telemetry'
			)`).Scan(&hasLiveBounds, &hasLapTelemetry)
	if err != nil {
		return err
	}

	lapFlags := `SELECT NULL::bigint AS session_key, NULL::integer AS driver_number,
		NULL::integer AS lap_number, NULL::boolean AS has_telemetry WHERE false`
	if hasLapTelemetry {
		lapFlags = `SELECT session_key, driver_number, lap_number, has_telemetry
			FROM mart.driver_lap_metrics
			WHERE session_key = $1 AND ($2::integer IS NULL OR driver_number = $2)
				AND has_telemetry IS NOT NULL`
	}
	a.lapQueries = "WITH lap_telemetry AS (" + lapFlags + ")\n" + lapsSQL

	bounds := `SELECT NULL::bigint AS session_key, NULL::timestamptz AS t_start,
		NULL::timestamptz AS t_end, NULL::integer AS total_laps WHERE false`
	if hasLiveBounds {
		bounds = `SELECT session_key, t_start, t_end, total_laps
			FROM mart.session_live_bounds
			WHERE session_key = $1 AND t_end >= t_start AND total_laps IS NOT NULL`
	}
	a.liveClockQuery = "WITH stored_live_bounds AS (" + bounds + ")\n" + liveClockSQL
	return nil
}
