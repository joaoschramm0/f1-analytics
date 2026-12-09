package app

import (
	"errors"
	"fmt"
	"io/fs"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"strings"
)

func resolveFrontend(embeddedFrontend fs.FS) (fs.FS, error) {
	if dir := os.Getenv("FRONTEND_DIR"); dir != "" {
		index := filepath.Join(dir, "index.html")
		info, err := os.Stat(index)
		if err != nil {
			return nil, fmt.Errorf("FRONTEND_DIR: %w", err)
		}
		if !info.Mode().IsRegular() {
			return nil, fmt.Errorf("FRONTEND_DIR: %s deve ser um arquivo regular", index)
		}
		return os.DirFS(dir), nil
	}

	for _, dir := range []string{"frontend", "../frontend"} {
		if info, err := os.Stat(filepath.Join(dir, "index.html")); err == nil && info.Mode().IsRegular() {
			return os.DirFS(dir), nil
		}
	}
	if embeddedFrontend != nil {
		return embeddedFrontend, nil
	}
	return nil, errors.New("frontend/index.html indisponível: configure FRONTEND_DIR")
}

func (a api) router(frontend fs.FS) http.Handler {
	router := http.NewServeMux()
	a.registerRoutes(router)
	router.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", readCacheControl)
		http.ServeFileFS(w, r, frontend, "index.html")
	})
	router.HandleFunc("GET /modules/{file}", serveStaticDir(frontend, "modules", ".js"))
	router.HandleFunc("GET /styles/{file}", serveStaticDir(frontend, "styles", ".css"))
	router.HandleFunc("GET /portraits/2026/{file}", serveStaticDir(frontend, "portraits/2026", ".webp"))

	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// Reject traversal before ServeMux can redirect to a cleaned path.
		for segment := range strings.SplitSeq(r.URL.Path, "/") {
			if segment == ".." {
				http.NotFound(w, r)
				return
			}
		}
		router.ServeHTTP(w, r)
	})
}

func serveStaticDir(frontend fs.FS, dir, ext string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		name := r.PathValue("file")
		if filepath.Base(name) != name || strings.ContainsAny(name, "/\\") || filepath.Ext(name) != ext {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Cache-Control", "public, max-age=300")
		http.ServeFileFS(w, r, frontend, path.Join(dir, name))
	}
}
