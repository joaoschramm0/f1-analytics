package main

import (
	"context"
	"encoding/json"
	"net/http"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func TestLiveWindowRejectsUnmatchedPositions(t *testing.T) {
	url := os.Getenv("F1_TEST_DATABASE_URL")
	if url == "" {
		t.Skip("set F1_TEST_DATABASE_URL to test the live window on PostgreSQL")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	conn, err := pgx.Connect(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close(context.Background())
	tx, err := conn.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(context.Background())

	_, err = tx.Exec(ctx, `
		CREATE TEMP TABLE driver_track_metrics (
			session_key bigint, driver_number integer, recorded_at timestamptz,
			track_position double precision, map_match_quality text, speed double precision,
			gear integer, throttle double precision, brake double precision, rpm double precision,
			lap_number integer
		);
		INSERT INTO driver_track_metrics
			(session_key, driver_number, recorded_at, track_position, map_match_quality, speed)
		VALUES
			(42, 7, '2026-03-15 00:00:00.125Z', 0.10564, 'unmatched', 220),
			(42, 7, '2026-03-15 00:00:00.625Z', 0.30, 'unmatched', 210),
			(42, 7, '2026-03-15 00:00:00.750Z', 0.25, 'matched', 230),
			(42, 7, '2026-03-15 00:00:01.125Z', 1.2, 'matched', 240);
	`)
	if err != nil {
		t.Fatal(err)
	}

	handler := api{
		db: liveWindowTestDB{Tx: tx},
		liveClockQuery: `WITH live_clock AS (
			SELECT '2026-03-15 00:00:00Z'::timestamptz AS t_start,
			       '2026-03-15 00:00:02Z'::timestamptz AS t_end
			WHERE $1::bigint = 42
		)`,
	}
	response := apiRequest(handler, "/api/v1/live/window?session_key=42&from=0&to=2")
	if response.Code != http.StatusOK {
		t.Fatalf("status %d: %s", response.Code, response.Body)
	}
	var window liveWindow
	if err := json.Unmarshal(response.Body.Bytes(), &window); err != nil {
		t.Fatal(err)
	}
	samples := window.Cars["7"]
	if len(samples) != 3 {
		t.Fatalf("want one sample in each of the three buckets: %s", response.Body)
	}
	if samples[0][1] != nil || samples[0][2] == nil || *samples[0][2] != 220 {
		t.Errorf("unmatched sample must preserve telemetry and return a null position: %s", response.Body)
	}
	if samples[1][0] == nil || *samples[1][0] != 0.75 || samples[1][1] == nil || *samples[1][1] != 0.25 {
		t.Errorf("matched sample must win even when the unmatched sample arrived first: %s", response.Body)
	}
	if samples[2][1] != nil {
		t.Errorf("matched sample with an out-of-range position must return null: %s", response.Body)
	}
}

type liveWindowTestDB struct{ pgx.Tx }

func (db liveWindowTestDB) Ping(ctx context.Context) error { return db.Conn().Ping(ctx) }

func (db liveWindowTestDB) Query(ctx context.Context, sql string, args ...any) (pgx.Rows, error) {
	sql = strings.ReplaceAll(sql, "mart.driver_track_metrics", "pg_temp.driver_track_metrics")
	return db.Tx.Query(ctx, sql, args...)
}
