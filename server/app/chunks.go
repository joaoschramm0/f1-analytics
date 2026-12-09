package app

import (
	"compress/gzip"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

const (
	chunkCacheControl  = "public, max-age=31536000, immutable"
	configCacheControl = "public, max-age=60, s-maxage=300, stale-while-revalidate=3600"
)

type chunkStore struct {
	dir       string
	publicURL string
}

func newChunkStore(dir, publicURL string) chunkStore {
	return chunkStore{dir: dir, publicURL: strings.TrimRight(publicURL, "/")}
}

func (s chunkStore) mode() string {
	switch {
	case s.publicURL != "":
		return "r2"
	case s.dir != "":
		return "local"
	default:
		return "postgres"
	}
}

func (a api) config(w http.ResponseWriter, _ *http.Request) {
	setSharedCacheControl(w, configCacheControl)
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	_ = json.NewEncoder(w).Encode(struct {
		ChunksBaseURL string           `json:"chunksBaseUrl"`
		Analytics     *analyticsConfig `json:"analytics,omitempty"`
	}{
		ChunksBaseURL: a.chunks.publicURL,
		Analytics:     a.analytics.config,
	})
}

func (s chunkStore) serve(w http.ResponseWriter, r *http.Request, path string) bool {
	if s.publicURL != "" {
		w.Header().Set("Cache-Control", chunkCacheControl)
		http.Redirect(w, r, s.publicURL+"/"+path, http.StatusFound)
		return true
	}
	if s.dir == "" {
		return false
	}
	filename := filepath.Join(s.dir, filepath.FromSlash(path))
	info, err := os.Stat(filename)
	if err != nil || !info.Mode().IsRegular() {
		return false
	}
	file, err := os.Open(filename)
	if err != nil {
		return false
	}
	defer file.Close()

	var body io.Reader = file
	if acceptsGzip(r.Header.Values("Accept-Encoding")) {
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("Content-Length", strconv.FormatInt(info.Size(), 10))
	} else {
		decoded, err := gzip.NewReader(file)
		if err != nil {
			log.Printf("%s: %v", r.URL.Path, err)
			return false
		}
		defer decoded.Close()
		body = decoded
	}

	w.Header().Set("Vary", "Accept-Encoding")
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", chunkCacheControl)
	if r.Method == http.MethodHead {
		w.WriteHeader(http.StatusOK)
	} else if _, err := io.Copy(w, body); err != nil && r.Context().Err() == nil {
		log.Printf("%s: %v", r.URL.Path, err)
	}
	return true
}

func acceptsGzip(headers []string) bool {
	var explicit, gzipAllowed, wildcardAllowed bool
	for _, header := range headers {
		for _, item := range strings.Split(header, ",") {
			coding, params, _ := strings.Cut(item, ";")
			coding = strings.ToLower(strings.TrimSpace(coding))
			if coding != "gzip" && coding != "*" {
				continue
			}

			allowed := true
			for _, param := range strings.Split(params, ";") {
				key, value, found := strings.Cut(param, "=")
				if found && strings.EqualFold(strings.TrimSpace(key), "q") {
					quality, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
					allowed = err == nil && quality > 0 && quality <= 1
				}
			}
			if coding == "gzip" {
				explicit = true
				gzipAllowed = gzipAllowed || allowed
			} else {
				wildcardAllowed = wildcardAllowed || allowed
			}
		}
	}
	if explicit {
		return gzipAllowed
	}
	return wildcardAllowed
}

func liveChunkPath(sessionKey int64, from, to float64) (string, bool) {
	if from < 0 || to <= from || to-from > 60 || math.Mod(from, 60) != 0 {
		return "", false
	}
	return fmt.Sprintf("live/%d/w_%.0f.json.gz", sessionKey, math.Abs(from)), true
}
