package app

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestHealthz(t *testing.T) {
	for _, tc := range []struct {
		name, dir, url string
		pingErr        error
		wantCode       int
		wantStatus     string
		wantMode       string
	}{
		{"postgres", "", "", nil, http.StatusOK, "ok", "postgres"},
		{"local", "/chunks", "", nil, http.StatusOK, "ok", "local"},
		{"r2 takes precedence", "/chunks", "https://chunks.example.test", nil, http.StatusOK, "ok", "r2"},
		{"database unavailable", "", "https://chunks.example.test", errors.New("connection refused"), http.StatusServiceUnavailable, "unavailable", "r2"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			pings := 0
			handler := api{
				db: responseDatabase{ping: func(ctx context.Context) error {
					pings++
					deadline, ok := ctx.Deadline()
					if !ok || time.Until(deadline) <= 0 || time.Until(deadline) > healthTimeout {
						t.Fatalf("Ping deadline = %v, present = %t", deadline, ok)
					}
					return tc.pingErr
				}},
				chunks: newChunkStore(tc.dir, tc.url),
			}
			response := apiRequest(handler, "/healthz")
			var body map[string]string
			if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
				t.Fatal(err)
			}
			if pings != 1 || response.Code != tc.wantCode || body["status"] != tc.wantStatus || body["chunksMode"] != tc.wantMode {
				t.Fatalf("pings = %d, status = %d, response = %s", pings, response.Code, response.Body)
			}
			if response.Header().Get("Cache-Control") != "no-store" || response.Header().Get("Content-Type") != "application/json; charset=utf-8" {
				t.Fatalf("unexpected health headers: %v", response.Header())
			}
		})
	}
}

func TestReadCacheControl(t *testing.T) {
	const wantCache = "public, max-age=60, s-maxage=3600, stale-while-revalidate=86400"
	handler := api{db: responseDatabase{row: responseRow{body: `{"ok":true}`}}}
	for _, route := range []string{"meetings", "sessions", "session", "strategy", "race-context", "live/meta"} {
		t.Run(route, func(t *testing.T) {
			response := apiRequest(handler, "/api/v1/"+route+"?session_key=123")
			if response.Code != http.StatusOK || response.Header().Get("Cache-Control") != wantCache ||
				response.Header().Get("Vercel-CDN-Cache-Control") != wantCache {
				t.Fatalf("status = %d, headers = %v", response.Code, response.Header())
			}
		})
	}
	for _, tc := range []struct {
		handler api
		target  string
		status  int
	}{
		{handler, "/api/v1/telemetry?session_key=123&driver=7&lap=1", http.StatusOK},
		{handler, "/api/v1/meetings?year=invalid", http.StatusBadRequest},
		{api{db: responseDatabase{row: responseRow{err: pgx.ErrNoRows}}}, "/api/v1/session?session_key=123", http.StatusNotFound},
		{api{db: responseDatabase{row: responseRow{err: errors.New("database offline")}}}, "/api/v1/meetings", http.StatusInternalServerError},
	} {
		response := apiRequest(tc.handler, tc.target)
		if response.Code != tc.status || response.Header().Get("Cache-Control") != "" ||
			response.Header().Get("Vercel-CDN-Cache-Control") != "" {
			t.Errorf("%s returned status %d and headers %v", tc.target, response.Code, response.Header())
		}
	}
}

func TestPoolConfigPreservesConnectionSettings(t *testing.T) {
	const databaseURL = "postgresql://reader@ep-test-pooler.example.test/catalog?sslmode=verify-full&pool_max_conns=2&channel_binding=require"
	config, err := poolConfig(databaseURL)
	if err != nil {
		t.Fatal(err)
	}
	conn := config.ConnConfig
	if conn.ConnString() != databaseURL || conn.TLSConfig == nil || conn.TLSConfig.InsecureSkipVerify ||
		conn.TLSConfig.ServerName != "ep-test-pooler.example.test" || conn.ChannelBinding != "require" || config.MaxConns != 2 {
		t.Fatal("pool configuration changed a connection setting")
	}
	if config.MaxConnIdleTime != 2*time.Minute || config.MaxConnLifetime != 30*time.Minute || config.HealthCheckPeriod != 30*time.Second {
		t.Fatal("missing pool lifecycle settings")
	}
	if conn.RuntimeParams["default_transaction_read_only"] != "on" {
		t.Fatal("missing read-only default")
	}
	explicitConfig, err := poolConfig(databaseURL + "&default_transaction_read_only=off")
	if err != nil || explicitConfig.ConnConfig.RuntimeParams["default_transaction_read_only"] != "off" {
		t.Fatal("pool configuration did not preserve the explicitly configured read-only mode")
	}
}

func TestNeonPoolConnection(t *testing.T) {
	databaseURL := os.Getenv("F1_NEON_TEST_DATABASE_URL")
	if databaseURL == "" {
		t.Skip("set F1_NEON_TEST_DATABASE_URL to test the Neon pool")
	}
	config, err := poolConfig(databaseURL)
	if err != nil || config.ConnConfig.ChannelBinding != "require" {
		t.Fatal("test requires a valid Neon URL with channel_binding=require")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	db, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal("could not initialize the Neon test pool")
	}
	defer db.Close()

	var readOnly string
	if err := db.QueryRow(ctx, "SHOW transaction_read_only").Scan(&readOnly); err != nil {
		t.Fatal("could not query the Neon test pool")
	}
	if readOnly != "on" {
		t.Fatalf("transaction_read_only = %q, want on", readOnly)
	}
}

func TestNeonPoolConfigForwardsReadOnlyOption(t *testing.T) {
	const databaseURL = "postgresql://reader@ep-test-pooler.example.neon.tech/catalog?sslmode=require&channel_binding=require&options=-c%20statement_timeout%3D1000"
	for _, tc := range []struct{ query, readOnly string }{
		{"", "on"},
		{"&default_transaction_read_only=off", "off"},
	} {
		config, err := poolConfig(databaseURL + tc.query)
		if err != nil {
			t.Fatal(err)
		}
		params := config.ConnConfig.RuntimeParams
		if params["options"] != "-c statement_timeout=1000 -c default_transaction_read_only="+tc.readOnly {
			t.Fatalf("unexpected startup options: %q", params["options"])
		}
		if _, exists := params["default_transaction_read_only"]; exists {
			t.Fatal("read-only setting should be sent through options")
		}
	}
}

type responseDatabase struct {
	ping func(context.Context) error
	row  responseRow
}

func (db responseDatabase) Ping(ctx context.Context) error { return db.ping(ctx) }

func (db responseDatabase) QueryRow(context.Context, string, ...any) pgx.Row { return db.row }

func (db responseDatabase) Query(context.Context, string, ...any) (pgx.Rows, error) {
	return nil, errors.New("unexpected query")
}

type responseRow struct {
	body string
	err  error
}

func (row responseRow) Scan(dest ...any) error {
	if row.err != nil {
		return row.err
	}
	*dest[0].(*json.RawMessage) = json.RawMessage(row.body)
	return nil
}

func apiRequest(handler api, target string) *httptest.ResponseRecorder {
	mux := http.NewServeMux()
	handler.registerRoutes(mux)
	response := httptest.NewRecorder()
	mux.ServeHTTP(response, httptest.NewRequest(http.MethodGet, target, nil))
	return response
}
