package app

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

func TestChunksConfig(t *testing.T) {
	const wantCache = "public, max-age=60, s-maxage=300, stale-while-revalidate=3600"
	for _, tc := range []struct{ configured, want string }{
		{"", ""},
		{"https://chunks.example.test/base///", "https://chunks.example.test/base"},
	} {
		response := chunkRequest(newChunkStore("", tc.configured), "/api/v1/config", "")
		for _, header := range []string{"Cache-Control", "Vercel-CDN-Cache-Control"} {
			if value := response.Header().Get(header); value != wantCache {
				t.Errorf("%s = %q, want %q", header, value, wantCache)
			}
		}
		var body map[string]string
		err := json.Unmarshal(response.Body.Bytes(), &body)
		if response.Code != http.StatusOK || err != nil || len(body) != 1 || body["chunksBaseUrl"] != tc.want {
			t.Fatalf("config for %q = %d %s, decode error %v", tc.configured, response.Code, response.Body, err)
		}
	}
}

func TestLocalChunks(t *testing.T) {
	dir := t.TempDir()
	telemetry := []byte(`[[0,0.42,230,5,100,0,11000]]`)
	live := []byte(`{"from":60,"to":112.5,"cars":{"7":[[60.11,0.1,230,5,100,0,11000,1]]}}`)
	compressed := writeChunkFixture(t, dir, "telemetry/3000000001/7_4.json.gz", telemetry)
	writeChunkFixture(t, dir, "live/3000000001/w_60.json.gz", live)
	store := newChunkStore(dir, "")

	for _, tc := range []struct {
		name, acceptEncoding string
		gzip                 bool
	}{
		{"no accept encoding", "", false},
		{"gzip accepted", "br, GZip;q=0.5", true},
		{"gzip explicitly disabled", "gzip;q=0, *;q=1", false},
		{"gzip accepted by wildcard", "*;q=1", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			response := chunkRequest(store, "/api/v1/telemetry?session_key=3000000001&driver=7&lap=4", tc.acceptEncoding)
			assertChunkHeaders(t, response)
			body := response.Body.Bytes()
			if tc.gzip {
				if response.Header().Get("Content-Encoding") != "gzip" || !bytes.Equal(body, compressed) {
					t.Fatal("expected original gzip bytes and the gzip content encoding")
				}
				decoded, err := gzip.NewReader(bytes.NewReader(body))
				if err != nil {
					t.Fatal(err)
				}
				defer decoded.Close()
				body, err = io.ReadAll(decoded)
				if err != nil {
					t.Fatal(err)
				}
			} else if response.Header().Get("Content-Encoding") != "" {
				t.Fatal("identity response advertised a content encoding")
			}
			if !json.Valid(body) || !bytes.Equal(body, telemetry) {
				t.Fatalf("unexpected telemetry JSON: %s", body)
			}
		})
	}

	response := chunkRequest(store, "/api/v1/live/window?session_key=3000000001&from=60&to=112.5", "")
	assertChunkHeaders(t, response)
	if !bytes.Equal(response.Body.Bytes(), live) {
		t.Fatalf("unexpected live JSON: %s", response.Body)
	}
}

func TestR2ChunkRedirects(t *testing.T) {
	dir := t.TempDir()
	writeChunkFixture(t, dir, "telemetry/42/7_4.json.gz", []byte(`[]`))
	store := newChunkStore(dir, "https://chunks.example.test/base/")
	for _, tc := range []struct{ request, path string }{
		{"/api/v1/telemetry?session_key=42&driver=7&lap=4", "telemetry/42/7_4.json.gz"},
		{"/api/v1/live/window?session_key=42&from=0&to=60", "live/42/w_0.json.gz"},
		{"/api/v1/live/window?session_key=42&from=60&to=112.5", "live/42/w_60.json.gz"},
	} {
		response := chunkRequest(store, tc.request, "gzip")
		if response.Code != http.StatusFound ||
			response.Header().Get("Location") != "https://chunks.example.test/base/"+tc.path ||
			response.Header().Get("Cache-Control") != chunkCacheControl {
			t.Errorf("%s returned %d with headers %v", tc.request, response.Code, response.Header())
		}
	}
}

func TestLiveChunkPath(t *testing.T) {
	for _, tc := range []struct {
		from, to float64
		path     string
	}{
		{0, 60, "live/42/w_0.json.gz"},
		{60, 120, "live/42/w_60.json.gz"},
		{120, 126.5, "live/42/w_120.json.gz"},
		{59, 119, ""},
		{60.5, 120.5, ""},
		{0, 60.1, ""},
		{60, 60, ""},
		{-60, 0, ""},
	} {
		path, ok := liveChunkPath(42, tc.from, tc.to)
		if path != tc.path || ok != (tc.path != "") {
			t.Errorf("bounds [%v, %v] returned %q, %v; want %q", tc.from, tc.to, path, ok, tc.path)
		}
	}
}

func TestRejectInvalidChunkRequests(t *testing.T) {
	store := newChunkStore("", "https://chunks.example.test")
	for _, path := range []string{
		"/api/v1/telemetry?session_key=..%2F42&driver=7&lap=4",
		"/api/v1/telemetry?session_key=42&driver=..%2F7&lap=4",
		"/api/v1/telemetry?session_key=42&driver=7&lap=..%2F4",
		"/api/v1/telemetry?session_key=42&driver=7&lap=0",
		"/api/v1/telemetry?session_key=42&session_key=43&driver=7&lap=4",
		"/api/v1/live/window?session_key=..%2F42&from=0&to=60",
		"/api/v1/live/window?session_key=42&from=..%2F60&to=120",
		"/api/v1/live/window?session_key=42&from=0&to=NaN",
		"/api/v1/live/window?session_key=42&from=0&to=181",
		"/api/v1/live/window?from=0&to=0",
	} {
		response := chunkRequest(store, path, "")
		if response.Code != http.StatusBadRequest || response.Header().Get("Location") != "" {
			t.Errorf("%s returned %d with headers %v", path, response.Code, response.Header())
		}
	}
}

func chunkRequest(store chunkStore, target, acceptEncoding string) *httptest.ResponseRecorder {
	router := http.NewServeMux()
	api{chunks: store}.registerRoutes(router)
	request := httptest.NewRequest(http.MethodGet, target, nil)
	if acceptEncoding != "" {
		request.Header.Set("Accept-Encoding", acceptEncoding)
	}
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)
	return response
}

func assertChunkHeaders(t *testing.T, response *httptest.ResponseRecorder) {
	t.Helper()
	if response.Code != http.StatusOK ||
		response.Header().Get("Vary") != "Accept-Encoding" ||
		response.Header().Get("Cache-Control") != chunkCacheControl ||
		response.Header().Get("Content-Type") != "application/json; charset=utf-8" {
		t.Fatalf("chunk returned %d with headers %v", response.Code, response.Header())
	}
}

func writeChunkFixture(t *testing.T, dir, path string, payload []byte) []byte {
	t.Helper()
	var compressed bytes.Buffer
	writer := gzip.NewWriter(&compressed)
	if _, err := writer.Write(payload); err != nil {
		t.Fatal(err)
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	filename := filepath.Join(dir, path)
	if err := os.MkdirAll(filepath.Dir(filename), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filename, compressed.Bytes(), 0644); err != nil {
		t.Fatal(err)
	}
	return compressed.Bytes()
}
