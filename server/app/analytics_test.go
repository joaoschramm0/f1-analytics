package app

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"reflect"
	"strconv"
	"strings"
	"testing"
)

func TestAnalyticsConfig(t *testing.T) {
	for _, tc := range []struct {
		name, token, apiHost, uiHost string
		want                         map[string]string
	}{
		{name: "disabled"},
		{
			name: "defaults", token: "phc_test",
			want: map[string]string{"token": "phc_test", "apiHost": "/e", "uiHost": "https://us.posthog.com"},
		},
		{
			name: "overrides", token: "phc_test", apiHost: "/events", uiHost: "https://analytics.example.test",
			want: map[string]string{"token": "phc_test", "apiHost": "/events", "uiHost": "https://analytics.example.test"},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("VERCEL", "1")
			t.Setenv("POSTHOG_PROJECT_TOKEN", tc.token)
			t.Setenv("POSTHOG_API_HOST", tc.apiHost)
			t.Setenv("POSTHOG_UI_HOST", tc.uiHost)
			handler := api{
				chunks:    newChunkStore("", "https://chunks.example.test/"),
				analytics: loadAnalytics(),
			}
			response := apiRequest(handler, "/api/v1/config")
			var body map[string]json.RawMessage
			if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
				t.Fatal(err)
			}
			if response.Code != http.StatusOK || string(body["chunksBaseUrl"]) != `"https://chunks.example.test"` {
				t.Fatalf("config response = %d %s", response.Code, response.Body)
			}
			for _, header := range []string{"Cache-Control", "Vercel-CDN-Cache-Control"} {
				if got := response.Header().Get(header); got != configCacheControl {
					t.Errorf("%s = %q, want %q", header, got, configCacheControl)
				}
			}
			if tc.want == nil {
				if len(body) != 1 {
					t.Fatalf("expected chunksBaseUrl only, got %s", response.Body)
				}
				return
			}
			var got map[string]string
			if err := json.Unmarshal(body["analytics"], &got); err != nil || !reflect.DeepEqual(got, tc.want) {
				t.Fatalf("analytics = %v, want %v (decode error: %v)", got, tc.want, err)
			}
		})
	}
}

func TestAnalyticsProxy(t *testing.T) {
	type requestDetails struct {
		method, uri, host, body string
		headers                 http.Header
	}
	type upstream struct {
		url      string
		host     string
		requests chan requestDetails
	}
	startUpstream := func(status int, body string) upstream {
		requests := make(chan requestDetails, 16)
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			payload, err := io.ReadAll(r.Body)
			if err != nil {
				t.Errorf("read upstream request: %v", err)
			}
			requests <- requestDetails{r.Method, r.RequestURI, r.Host, string(payload), r.Header.Clone()}
			w.Header().Set("Cache-Control", "public, max-age=600")
			w.Header().Set("Vercel-CDN-Cache-Control", "public, max-age=600")
			w.Header().Set("Retry-After", "30")
			w.Header().Set("Set-Cookie", "upstream=example")
			w.WriteHeader(status)
			_, _ = io.WriteString(w, body)
		}))
		t.Cleanup(server.Close)
		address, err := url.Parse(server.URL)
		if err != nil {
			t.Fatal(err)
		}
		return upstream{server.URL, address.Host, requests}
	}

	assets := startUpstream(http.StatusOK, "asset")
	ingest := startUpstream(http.StatusTooManyRequests, "retry")
	t.Setenv("POSTHOG_PROJECT_TOKEN", "phc_test")
	t.Setenv("POSTHOG_ASSETS_HOST", assets.url)
	t.Setenv("POSTHOG_INGEST_HOST", ingest.url)
	router := (api{analytics: loadAnalytics()}).router(nil)
	for _, tc := range []struct {
		name, method, uri, wantURI string
		auth, wantAuth             string
		upstream                   upstream
		status                     int
		responseBody               string
	}{
		{"static", "GET", "/e/static/array.js", "/static/array.js", "", "", assets, 200, "asset"},
		{"array", "GET", "/e/array/phc_test/config.js", "/array/phc_test/config.js", "", "", assets, 200, "asset"},
		{"head", "HEAD", "/e/static/array.js", "/static/array.js", "", "", assets, 200, ""},
		{"flags", "GET", "/e/flags/?v=2&context=f1%2Fanalytics&tag=one&tag=two", "/flags/?v=2&context=f1%2Fanalytics&tag=one&tag=two", "Bearer app_test", "", ingest, 429, "retry"},
		{"encoded path", "GET", "/e/i/v1/a%2Fb?raw=1;2", "/i/v1/a%2Fb?raw=1;2", "", "", ingest, 429, "retry"},
		{"capture", "POST", "/e/i/v1/capture", "/i/v1/capture", "Bearer phc_test", "Bearer phc_test", ingest, 429, "retry"},
		{"replay", "POST", "/e/s/", "/s/", "Bearer phs_test", "Bearer phs_test", ingest, 429, "retry"},
		{"proxy auth", "GET", "/e/flags/", "/flags/", "Bearer phx_test", "Bearer phx_test", ingest, 429, "retry"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			const payload = "analytics payload"
			var body io.Reader
			headers := map[string]string{
				"Accept-Encoding":           "gzip, br",
				"User-Agent":                "test-sdk",
				"PostHog-Sdk-Info":          "test-sdk/1",
				"PostHog-Attempt":           "2",
				"PostHog-Request-Id":        "test-id",
				"PostHog-Request-Timestamp": "1",
			}
			if tc.method == http.MethodPost {
				body = strings.NewReader(payload)
				headers["Content-Type"] = "application/json"
				headers["Content-Encoding"] = "gzip"
			}
			req := httptest.NewRequest(tc.method, tc.uri, body)
			req.RemoteAddr = "192.0.2.10:44321"
			for name, value := range headers {
				req.Header.Set(name, value)
			}
			req.Header.Set("Authorization", tc.auth)
			req.Header.Set("Cookie", "session=example")
			req.Header.Set("X-Forwarded-For", "198.51.100.20")
			response := httptest.NewRecorder()
			router.ServeHTTP(response, req)

			if response.Code != tc.status || response.Body.String() != tc.responseBody ||
				response.Header().Get("Retry-After") != "30" || response.Header().Get("Set-Cookie") != "" {
				t.Fatalf("response = %d %q, headers %v", response.Code, response.Body.String(), response.Header())
			}
			cache := response.Header().Get("Cache-Control")
			if tc.upstream.host == ingest.host {
				if cache != "no-store" || response.Header().Get("Vercel-CDN-Cache-Control") != "" {
					t.Errorf("ingest cache headers = %v", response.Header())
				}
			} else if cache != "public, max-age=600" {
				t.Errorf("assets Cache-Control = %q", cache)
			}
			select {
			case received := <-tc.upstream.requests:
				if received.method != tc.method || received.uri != tc.wantURI || received.host != tc.upstream.host {
					t.Errorf("upstream received %s %s Host=%q", received.method, received.uri, received.host)
				}
				if body != nil && received.body != payload {
					t.Errorf("upstream body = %q", received.body)
				}
				headers["X-Forwarded-For"] = "192.0.2.10"
				headers["Authorization"] = tc.wantAuth
				headers["Cookie"] = ""
				for name, want := range headers {
					if got := received.headers.Get(name); got != want {
						t.Errorf("upstream %s = %q, want %q", name, got, want)
					}
				}
			default:
				t.Fatal("request did not reach the expected upstream")
			}
		})
	}
}

func TestAnalyticsProxyMethods(t *testing.T) {
	t.Setenv("POSTHOG_PROJECT_TOKEN", "phc_test")
	router := (api{analytics: loadAnalytics()}).router(nil)
	for _, tc := range []struct {
		method, path string
	}{
		{"PUT", "/e/flags/"},
		{"DELETE", "/e/i/v1/capture"},
		{"DELETE", "/e"},
	} {
		response := httptest.NewRecorder()
		router.ServeHTTP(response, httptest.NewRequest(tc.method, tc.path, nil))
		if response.Code != http.StatusMethodNotAllowed || response.Header().Get("Location") != "" ||
			response.Header().Get("Allow") != "GET, POST, HEAD, OPTIONS" {
			t.Errorf("%s %s response = %d, headers %v", tc.method, tc.path, response.Code, response.Header())
		}
	}
	request := httptest.NewRequest(http.MethodOptions, "/e/flags/", nil)
	request.Header.Set("Origin", "https://example.test")
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)
	if response.Code != http.StatusNoContent || response.Body.Len() != 0 ||
		response.Header().Get("Access-Control-Allow-Origin") != "*" ||
		response.Header().Get("Access-Control-Allow-Methods") != "GET, POST, HEAD, OPTIONS" ||
		response.Header().Get("Access-Control-Allow-Headers") != "Authorization, PostHog-Sdk-Info, PostHog-Attempt, PostHog-Request-Id, PostHog-Request-Timestamp, Content-Type, Content-Encoding" ||
		response.Header().Get("Access-Control-Expose-Headers") != "Retry-After" {
		t.Errorf("preflight response = %d %q, headers %v", response.Code, response.Body.String(), response.Header())
	}
}

func TestAnalyticsProxyBodyLimit(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		size, err := io.Copy(io.Discard, r.Body)
		if err != nil {
			return
		}
		w.Header().Set("X-Received-Bytes", strconv.FormatInt(size, 10))
		w.WriteHeader(http.StatusAccepted)
	}))
	defer upstream.Close()
	t.Setenv("POSTHOG_PROJECT_TOKEN", "phc_test")
	t.Setenv("POSTHOG_INGEST_HOST", upstream.URL)
	router := (api{analytics: loadAnalytics()}).router(nil)

	const limit = 64 << 20
	for _, tc := range []struct {
		name          string
		size, length  int64
		status        int
		receivedBytes string
	}{
		{"at limit", limit, limit, http.StatusAccepted, strconv.Itoa(limit)},
		{"declared above limit", limit + 1, limit + 1, http.StatusRequestEntityTooLarge, ""},
		{"streamed above limit", limit + 1, -1, http.StatusRequestEntityTooLarge, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			req := httptest.NewRequest(http.MethodPost, "/e/s/", io.LimitReader(analyticsReplayBody{}, tc.size))
			req.ContentLength = tc.length
			response := httptest.NewRecorder()
			router.ServeHTTP(response, req)
			if response.Code != tc.status || response.Header().Get("X-Received-Bytes") != tc.receivedBytes {
				t.Fatalf("response = %d %q, headers %v", response.Code, response.Body.String(), response.Header())
			}
		})
	}
}

type analyticsReplayBody struct{}

func (analyticsReplayBody) Read(p []byte) (int, error) {
	clear(p)
	return len(p), nil
}
