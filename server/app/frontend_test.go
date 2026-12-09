package app

import (
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"testing/fstest"
)

func TestFrontendRoutes(t *testing.T) {
	fixtures := fstest.MapFS{
		"index.html":            {Data: []byte("<html>F1 Analytics</html>")},
		"modules/telemetry.js":  {Data: []byte("export const gear = 8;")},
		"styles/telemetry.css":  {Data: []byte("body { color: red; }")},
		"portraits/2026/1.webp": {Data: []byte("RIFF0000WEBP")},
	}
	disk := t.TempDir()
	for name, file := range fixtures {
		writeFrontendFile(t, filepath.Join(disk, name), file.Data)
	}

	for _, tc := range []struct {
		name string
		fs   fs.FS
	}{
		{"disk", os.DirFS(disk)},
		{"embedded fallback", fixtures},
	} {
		t.Run(tc.name, func(t *testing.T) {
			handler := (api{}).router(tc.fs)
			for _, route := range []struct {
				url, file, cache string
				status           int
			}{
				{"/", "index.html", "public, max-age=60", http.StatusOK},
				{"/modules/telemetry.js", "modules/telemetry.js", "public, max-age=300", http.StatusOK},
				{"/styles/telemetry.css", "styles/telemetry.css", "public, max-age=300", http.StatusOK},
				{"/portraits/2026/1.webp", "portraits/2026/1.webp", "public, max-age=300", http.StatusOK},
				{url: "/modules/../modules/telemetry.js", status: http.StatusNotFound},
				{url: "/modules/%2e%2e%2fmodules%2ftelemetry.js", status: http.StatusNotFound},
				{url: "/styles/%2e%2e%5cstyles%5ctelemetry.css", status: http.StatusNotFound},
				{url: "/modules/%2ftelemetry.js", status: http.StatusNotFound},
				{url: "/portraits/2026/1.WEBP", status: http.StatusNotFound},
			} {
				response := httptest.NewRecorder()
				handler.ServeHTTP(response, httptest.NewRequest(http.MethodGet, route.url, nil))
				if response.Code != route.status || response.Header().Get("Cache-Control") != route.cache ||
					response.Header().Get("Location") != "" {
					t.Errorf("%s: status %d, headers %v", route.url, response.Code, response.Header())
				}
				if route.file != "" && response.Body.String() != string(fixtures[route.file].Data) {
					t.Errorf("%s returned unexpected body %q", route.url, response.Body)
				}
			}
		})
	}
}

func TestResolveFrontend(t *testing.T) {
	embedded := fstest.MapFS{"index.html": {Data: []byte("embedded")}}
	parent := t.TempDir()
	workdir := filepath.Join(parent, "work")
	if err := os.Mkdir(workdir, 0o755); err != nil {
		t.Fatal(err)
	}
	t.Chdir(workdir)
	t.Setenv("FRONTEND_DIR", "")
	check := func(want string) {
		t.Helper()
		frontend, err := resolveFrontend(embedded)
		if err != nil {
			t.Fatal(err)
		}
		body, err := fs.ReadFile(frontend, "index.html")
		if err != nil || string(body) != want {
			t.Fatalf("index.html = %q, err = %v; want %q", body, err, want)
		}
	}
	check("embedded")
	if _, err := resolveFrontend(nil); err == nil {
		t.Fatal("missing frontend did not fail")
	}

	writeFrontendFile(t, filepath.Join(parent, "frontend", "index.html"), []byte("parent"))
	if err := os.MkdirAll(filepath.Join("frontend", "index.html"), 0o755); err != nil {
		t.Fatal(err)
	}
	check("parent")
	if err := os.Remove(filepath.Join("frontend", "index.html")); err != nil {
		t.Fatal(err)
	}
	writeFrontendFile(t, filepath.Join("frontend", "index.html"), []byte("current"))
	check("current")

	t.Setenv("FRONTEND_DIR", "explicit")
	if _, err := resolveFrontend(embedded); err == nil {
		t.Fatal("missing explicit frontend did not fail")
	}
	if err := os.MkdirAll(filepath.Join("explicit", "index.html"), 0o755); err != nil {
		t.Fatal(err)
	}
	if _, err := resolveFrontend(embedded); err == nil {
		t.Fatal("non-regular explicit index did not fail")
	}
	if err := os.Remove(filepath.Join("explicit", "index.html")); err != nil {
		t.Fatal(err)
	}
	writeFrontendFile(t, filepath.Join("explicit", "index.html"), []byte("explicit"))
	check("explicit")
}

func writeFrontendFile(t *testing.T, name string, body []byte) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(name), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(name, body, 0o644); err != nil {
		t.Fatal(err)
	}
}
