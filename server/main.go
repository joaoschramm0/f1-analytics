package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	databaseTimeout  = 15 * time.Second
	defaultListen    = "127.0.0.1:8080"
	readCacheControl = "public, max-age=60"
)

//go:embed catalog.sql
var catalogSQL string

//go:embed meetings.sql
var meetingsSQL string

//go:embed sessions.sql
var sessionsSQL string

//go:embed laps.sql
var lapsSQL string

//go:embed session.sql
var sessionSQL string

//go:embed telemetry.sql
var telemetrySQL string

//go:embed strategy.sql
var strategySQL string

//go:embed race_context.sql
var raceContextSQL string

type api struct {
	db             database
	chunks         chunkStore
	lapQueries     string
	liveClockQuery string
}

type database interface {
	Ping(context.Context) error
	QueryRow(context.Context, string, ...any) pgx.Row
	Query(context.Context, string, ...any) (pgx.Rows, error)
}

func main() {
	if err := run(); err != nil {
		log.Fatal(err)
	}
}

func run() error {
	databaseURL := os.Getenv("DATABASE_URL")
	if databaseURL == "" {
		return errors.New("configure DATABASE_URL")
	}
	index, err := frontendIndex()
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	config, err := poolConfig(databaseURL)
	if err != nil {
		return errors.New("DATABASE_URL inválida")
	}
	db, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		return errors.New("não foi possível iniciar o pool PostgreSQL")
	}
	defer db.Close()
	if err := db.Ping(ctx); err != nil {
		return errors.New("não foi possível conectar ao PostgreSQL")
	}

	handlers := api{
		db:     db,
		chunks: newChunkStore(os.Getenv("CHUNKS_DIR"), os.Getenv("R2_PUBLIC_URL")),
	}
	if err := handlers.prepareQueries(ctx); err != nil {
		return fmt.Errorf("não foi possível verificar o esquema PostgreSQL: %w", err)
	}
	router := http.NewServeMux()
	handlers.registerRoutes(router)

	frontendDir := filepath.Dir(index)
	router.HandleFunc("GET /portraits/2026/{file}", serveStaticDir(filepath.Join(frontendDir, "portraits", "2026"), ".webp"))
	router.HandleFunc("GET /modules/{file}", serveStaticDir(filepath.Join(frontendDir, "modules"), ".js"))
	router.HandleFunc("GET /styles/{file}", serveStaticDir(filepath.Join(frontendDir, "styles"), ".css"))
	router.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		http.ServeFile(w, r, index)
	})

	addr := os.Getenv("LISTEN_ADDR")
	if addr == "" && os.Getenv("PORT") != "" {
		addr = net.JoinHostPort("0.0.0.0", os.Getenv("PORT"))
	}
	if addr == "" {
		addr = defaultListen
	}
	server := &http.Server{
		Addr:              addr,
		Handler:           router,
		ReadHeaderTimeout: 5 * time.Second,
		WriteTimeout:      20 * time.Second,
		IdleTimeout:       60 * time.Second,
	}
	log.Printf("F1 Analytics disponível em %s", addr)
	return server.ListenAndServe()
}

func poolConfig(databaseURL string) (*pgxpool.Config, error) {
	config, err := pgxpool.ParseConfig(databaseURL)
	if err != nil {
		return nil, err
	}
	config.MaxConnIdleTime = 2 * time.Minute
	config.MaxConnLifetime = 30 * time.Minute
	config.MaxConnLifetimeJitter = 5 * time.Minute
	config.HealthCheckPeriod = 30 * time.Second
	params := config.ConnConfig.RuntimeParams
	readOnly, configured := params["default_transaction_read_only"]
	if !configured {
		readOnly = "on"
	}
	if strings.HasSuffix(strings.ToLower(config.ConnConfig.Host), ".neon.tech") {
		// Neon forwards this setting through options, including on pooled endpoints.
		if strings.ContainsAny(readOnly, " \t\r\n\v\f\\") {
			return nil, errors.New("default_transaction_read_only inválido")
		}
		option := "-c default_transaction_read_only=" + readOnly
		if existing := params["options"]; existing != "" {
			option = existing + " " + option
		}
		params["options"] = option
		delete(params, "default_transaction_read_only")
	} else {
		params["default_transaction_read_only"] = readOnly
	}
	return config, nil
}

func (a api) registerRoutes(router *http.ServeMux) {
	router.HandleFunc("GET /healthz", a.health)
	router.HandleFunc("GET /api/v1/config", a.chunks.config)
	router.HandleFunc("GET /api/v1/meetings", a.meetings)
	router.HandleFunc("GET /api/v1/sessions", a.sessions)
	router.HandleFunc("GET /api/v1/session", a.session)
	router.HandleFunc("GET /api/v1/telemetry", a.telemetry)
	router.HandleFunc("GET /api/v1/strategy", a.strategy)
	router.HandleFunc("GET /api/v1/race-context", a.raceContext)
	router.HandleFunc("GET /api/v1/live/meta", a.liveMeta)
	router.HandleFunc("GET /api/v1/live/window", a.liveWindow)
	router.HandleFunc("GET /api/v1/live/stream", a.liveStream)
}

func serveStaticDir(dir, ext string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		name := r.PathValue("file")
		if filepath.Ext(name) != ext || filepath.Base(name) != name {
			http.NotFound(w, r)
			return
		}
		http.ServeFile(w, r, filepath.Join(dir, name))
	}
}

func frontendIndex() (string, error) {
	dir := os.Getenv("FRONTEND_DIR")
	if dir == "" {
		dir = "frontend"
		if _, err := os.Stat(filepath.Join(dir, "index.html")); errors.Is(err, os.ErrNotExist) {
			dir = filepath.Join("..", dir)
		}
	}
	index := filepath.Join(dir, "index.html")
	info, err := os.Stat(index)
	if err != nil {
		return "", fmt.Errorf("FRONTEND_DIR: %w", err)
	}
	if !info.Mode().IsRegular() {
		return "", fmt.Errorf("FRONTEND_DIR: %s deve ser um arquivo regular", index)
	}
	return index, nil
}

func (a api) meetings(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	var year *int32
	if values := query["year"]; len(values) > 0 {
		number, ok := positiveInteger(values, 32)
		if !ok {
			writeError(w, http.StatusBadRequest, "Informe year como inteiro positivo.")
			return
		}
		value := int32(number)
		year = &value
	}
	a.query(w, r, readCacheControl, "GPs indisponíveis.", catalogSQL+meetingsSQL, year)
}

func (a api) sessions(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	var meeting *int64
	if values := query["meeting_key"]; len(values) > 0 {
		number, ok := positiveInteger(values, 64)
		if !ok {
			writeError(w, http.StatusBadRequest, "Informe meeting_key como inteiro positivo.")
			return
		}
		meeting = &number
	}
	a.query(w, r, readCacheControl, "Sessões indisponíveis.", catalogSQL+sessionsSQL, meeting)
}

func (a api) session(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	sk, ok := a.sessionKeyParam(w, r, query)
	if !ok {
		return
	}
	a.query(w, r, readCacheControl, "Sessão indisponível.", a.lapQueries+sessionSQL, sk, nil)
}

func (a api) telemetry(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	driver, driverOK := positiveInteger(query["driver"], 32)
	lap, lapOK := positiveInteger(query["lap"], 32)
	if !driverOK || !lapOK {
		writeError(w, http.StatusBadRequest, "Informe driver e lap como inteiros positivos.")
		return
	}
	sk, ok := a.sessionKeyParam(w, r, query)
	if !ok {
		return
	}
	if a.chunks.serve(w, r, fmt.Sprintf("telemetry/%d/%d_%d.json.gz", sk, driver, lap)) {
		return
	}
	a.query(w, r, "", "Telemetria indisponível para este piloto e volta.", a.lapQueries+telemetrySQL, sk, int32(driver), int32(lap))
}

func (a api) strategy(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	sk, ok := a.sessionKeyParam(w, r, query)
	if !ok {
		return
	}
	a.query(w, r, readCacheControl, "Estratégia indisponível para esta sessão.", strategySQL, sk)
}

func (a api) raceContext(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	sk, ok := a.sessionKeyParam(w, r, query)
	if !ok {
		return
	}
	a.query(w, r, readCacheControl, "Contexto indisponível para esta sessão.", raceContextSQL, sk)
}

func requestQuery(w http.ResponseWriter, r *http.Request) (url.Values, bool) {
	query, err := url.ParseQuery(r.URL.RawQuery)
	if err != nil {
		writeError(w, http.StatusBadRequest, "Parâmetros inválidos.")
		return nil, false
	}
	return query, true
}

func (a api) sessionKeyParam(w http.ResponseWriter, r *http.Request, query url.Values) (int64, bool) {
	if values := query["session_key"]; len(values) > 0 {
		sk, ok := positiveInteger(values, 64)
		if !ok {
			writeError(w, http.StatusBadRequest, "Informe session_key como inteiro positivo.")
		}
		return sk, ok
	}

	ctx, cancel := context.WithTimeout(r.Context(), databaseTimeout)
	defer cancel()
	var sk int64
	err := a.db.QueryRow(ctx, catalogSQL+"SELECT main_session_key FROM latest_meeting").Scan(&sk)
	if err != nil {
		writeQueryError(w, r, err, "Sessão indisponível.")
	}
	return sk, err == nil
}

func positiveInteger(values []string, bitSize int) (int64, bool) {
	if len(values) != 1 {
		return 0, false
	}
	number, err := strconv.ParseInt(values[0], 10, bitSize)
	return number, err == nil && number > 0
}

func (a api) query(w http.ResponseWriter, r *http.Request, cacheControl, unavailable, sql string, args ...any) {
	ctx, cancel := context.WithTimeout(r.Context(), databaseTimeout)
	defer cancel()
	var result json.RawMessage
	err := a.db.QueryRow(ctx, sql, args...).Scan(&result)
	if err != nil {
		writeQueryError(w, r, err, unavailable)
		return
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	if cacheControl != "" {
		w.Header().Set("Cache-Control", cacheControl)
	}
	_, _ = w.Write(result)
}

func writeQueryError(w http.ResponseWriter, r *http.Request, err error, unavailable string) {
	if errors.Is(err, pgx.ErrNoRows) {
		writeError(w, http.StatusNotFound, unavailable)
		return
	}
	log.Printf("%s: %v", r.URL.Path, err)
	writeError(w, http.StatusInternalServerError, "Não foi possível consultar os dados.")
}

func writeError(w http.ResponseWriter, status int, message string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(struct {
		Error string `json:"error"`
	}{Error: message})
}
