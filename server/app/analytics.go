package app

import (
	"errors"
	"fmt"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
)

const (
	analyticsBodyLimit = 64 << 20
	analyticsMethods   = "GET, POST, HEAD, OPTIONS"
	analyticsHeaders   = "Authorization, PostHog-Sdk-Info, PostHog-Attempt, PostHog-Request-Id, PostHog-Request-Timestamp, Content-Type, Content-Encoding"
)

type analyticsConfig struct {
	Token   string `json:"token"`
	APIHost string `json:"apiHost"`
	UIHost  string `json:"uiHost"`
}

type analytics struct {
	config *analyticsConfig
	ingest http.Handler
	assets http.Handler
}

func loadAnalytics() analytics {
	var config *analyticsConfig
	if token := strings.TrimSpace(os.Getenv("POSTHOG_PROJECT_TOKEN")); token != "" {
		config = &analyticsConfig{
			Token:   token,
			APIHost: analyticsEnv("POSTHOG_API_HOST", "/e"),
			UIHost:  analyticsEnv("POSTHOG_UI_HOST", "https://us.posthog.com"),
		}
	} else if os.Getenv("VERCEL") == "" {
		_, _ = fmt.Fprintln(os.Stderr, "POSTHOG_PROJECT_TOKEN variable required by PostHog is missing or un-configured, this causes events to be silently missed. This error stops appearing once POSTHOG_PROJECT_TOKEN is configured")
	}

	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.DisableCompression = true
	return analytics{
		config: config,
		ingest: newAnalyticsProxy(analyticsEnv("POSTHOG_INGEST_HOST", "https://us.i.posthog.com"), transport, false),
		assets: newAnalyticsProxy(analyticsEnv("POSTHOG_ASSETS_HOST", "https://us-assets.i.posthog.com"), transport, true),
	}
}

func analyticsEnv(key, fallback string) string {
	if value := strings.TrimSpace(os.Getenv(key)); value != "" {
		return value
	}
	return fallback
}

func (a analytics) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodOptions:
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Access-Control-Allow-Methods", analyticsMethods)
		w.Header().Set("Access-Control-Allow-Headers", analyticsHeaders)
		w.Header().Set("Access-Control-Expose-Headers", "Retry-After")
		w.WriteHeader(http.StatusNoContent)
		return
	case http.MethodGet, http.MethodPost, http.MethodHead:
	default:
		w.Header().Set("Allow", analyticsMethods)
		http.Error(w, "Method Not Allowed", http.StatusMethodNotAllowed)
		return
	}

	if r.ContentLength > analyticsBodyLimit {
		http.Error(w, "Request body too large", http.StatusRequestEntityTooLarge)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, analyticsBodyLimit)

	upstream := a.ingest
	if strings.HasPrefix(r.URL.Path, "/e/static/") || strings.HasPrefix(r.URL.Path, "/e/array/") {
		upstream = a.assets
	}
	if upstream == nil {
		http.Error(w, "Analytics upstream unavailable", http.StatusBadGateway)
		return
	}
	upstream.ServeHTTP(w, r)
}

func newAnalyticsProxy(host string, transport http.RoundTripper, cacheable bool) http.Handler {
	target, err := url.Parse(host)
	if err != nil || (target.Scheme != "https" && target.Scheme != "http") || target.Hostname() == "" ||
		target.User != nil || target.ForceQuery || target.RawQuery != "" || target.Fragment != "" {
		return http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
			http.Error(w, "Analytics upstream unavailable", http.StatusBadGateway)
		})
	}

	proxy := &httputil.ReverseProxy{
		Transport: transport,
		Rewrite: func(r *httputil.ProxyRequest) {
			r.SetURL(target)
			// Out.Host is the Host header that the HTTP transport writes on the wire.
			r.Out.Host = target.Host
			r.Out.URL.RawQuery = r.In.URL.RawQuery
			r.SetXForwarded()
			r.Out.Header.Del("Cookie")
			values := r.Out.Header.Values("Authorization")
			if len(values) != 1 || !isPostHogAuthorization(values[0]) {
				r.Out.Header.Del("Authorization")
			}
		},
		ModifyResponse: func(response *http.Response) error {
			response.Header.Del("Set-Cookie")
			response.Header.Set("Access-Control-Allow-Origin", "*")
			response.Header.Set("Access-Control-Expose-Headers", "Retry-After")
			if !cacheable {
				response.Header.Set("Cache-Control", "no-store")
				response.Header.Del("CDN-Cache-Control")
				response.Header.Del("Vercel-CDN-Cache-Control")
			}
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, err error) {
			var limit *http.MaxBytesError
			if errors.As(err, &limit) {
				http.Error(w, "Request body too large", http.StatusRequestEntityTooLarge)
				return
			}
			http.Error(w, "Analytics upstream unavailable", http.StatusBadGateway)
		},
	}
	return http.StripPrefix("/e", proxy)
}

func isPostHogAuthorization(value string) bool {
	return strings.HasPrefix(value, "Bearer phc_") ||
		strings.HasPrefix(value, "Bearer phs_") ||
		strings.HasPrefix(value, "Bearer phx_")
}
