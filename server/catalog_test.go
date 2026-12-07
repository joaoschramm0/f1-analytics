package main

import (
	"context"
	"encoding/json"
	"os"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func TestSprintCatalogPostgres(t *testing.T) {
	url := os.Getenv("F1_TEST_DATABASE_URL")
	if url == "" {
		t.Skip("set F1_TEST_DATABASE_URL to run the catalog SQL on PostgreSQL")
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
		CREATE TEMP TABLE meetings (
			meeting_key bigint, year integer, meeting_name text, meeting_official_name text,
			location text, country_name text, circuit_short_name text, date_start timestamptz, date_end timestamptz
		);
		CREATE TEMP TABLE sessions (
			session_key bigint, meeting_key bigint, session_name text, session_type text,
			date_start timestamptz, circuit_short_name text
		);
		INSERT INTO meetings (meeting_key, year, meeting_name, date_start) VALUES
			(1, 2025, 'Regular GP', '2025-03-01'),
			(2, 2026, 'Sprint GP', '2026-03-01'),
			(3, 2026, 'Pre-Season testing', '2026-04-01'),
			(4, 2026, 'Sprint only GP', '2026-02-01'),
			(5, 2026, 'Empty meeting', '2026-05-01'),
			(6, 2026, 'Qualifying only GP', '2026-01-01');
		INSERT INTO sessions (session_key, meeting_key, session_name, session_type, date_start) VALUES
			(11, 1, 'Race', NULL, '2025-03-01'),
			(21, 2, 'Practice 1', 'Practice', '2026-03-01'),
			(22, 2, 'Sprint Qualifying', 'Qualifying', '2026-03-02'),
			(23, 2, 'Sprint', 'Race', '2026-03-03'),
			(24, 2, 'Qualifying', 'Qualifying', '2026-03-04'),
			(25, 2, 'Race', 'Race', '2026-03-05'),
			(31, 3, 'Practice 1', 'Practice', '2026-04-01'),
			(41, 4, 'Short race', 'Sprint', '2026-02-01'),
			(42, 4, 'Qualifying', 'Qualifying', '2026-02-02'),
			(61, 6, 'Sprint Qualifying', 'Qualifying', '2026-01-01'),
			(62, 6, 'Qualifying', 'Qualifying', '2026-01-02')
	`)
	if err != nil {
		t.Fatal(err)
	}
	tempSQL := func(sql string) string { return strings.ReplaceAll(sql, "core.", "pg_temp.") }
	type meeting struct {
		MeetingKey       int
		RaceSessionKey   int
		HasSprint        bool
		SprintSessionKey *int
	}
	var meetings []meeting
	var payload []byte
	err = tx.QueryRow(ctx, tempSQL(catalogSQL+meetingsSQL), 2026).Scan(&payload)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(payload, &meetings); err != nil {
		t.Fatal(err)
	}
	sprint, sprintOnly := 23, 41
	wantMeetings := []meeting{{2, 25, true, &sprint}, {4, 41, true, &sprintOnly}, {6, 62, false, nil}}
	if !reflect.DeepEqual(meetings, wantMeetings) {
		t.Fatalf("unexpected meeting catalog: %s", payload)
	}

	type session struct {
		SessionKey     int
		IsLiveEligible bool
	}
	for _, tc := range []struct {
		meeting any
		want    []session
	}{
		{nil, []session{{21, false}, {22, false}, {23, true}, {24, false}, {25, true}}},
		{int64(1), []session{{11, true}}},
	} {
		if err := tx.QueryRow(ctx, tempSQL(catalogSQL+sessionsSQL), tc.meeting).Scan(&payload); err != nil {
			t.Fatal(err)
		}
		var sessions []session
		if err := json.Unmarshal(payload, &sessions); err != nil {
			t.Fatal(err)
		}
		if !reflect.DeepEqual(sessions, tc.want) {
			t.Errorf("unexpected sessions for meeting %v: %s", tc.meeting, payload)
		}
	}
}
