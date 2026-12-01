package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	sessionKey      = 11234
	circuitLength   = 5278
	databaseTimeout = 15 * time.Second
	defaultListen   = "127.0.0.1:8080"
)

//go:embed laps.sql
var lapsSQL string

//go:embed session.sql
var sessionSQL string

//go:embed telemetry.sql
var telemetrySQL string

type api struct {
	db *pgxpool.Pool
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
	config, err := pgxpool.ParseConfig(databaseURL)
	if err != nil {
		return errors.New("DATABASE_URL inválida")
	}
	config.ConnConfig.RuntimeParams["default_transaction_read_only"] = "on"
	db, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		return errors.New("não foi possível iniciar o pool PostgreSQL")
	}
	defer db.Close()
	if err := db.Ping(ctx); err != nil {
		return errors.New("não foi possível conectar ao PostgreSQL")
	}

	handlers := api{db: db}
	router := http.NewServeMux()
	router.HandleFunc("GET /api/v1/session", handlers.session)
	router.HandleFunc("GET /api/v1/telemetry", handlers.telemetry)
	portraits := filepath.Join(filepath.Dir(index), "portraits", "2026")
	router.HandleFunc("GET /portraits/2026/{file}", func(w http.ResponseWriter, r *http.Request) {
		name := r.PathValue("file")
		if filepath.Ext(name) != ".webp" || filepath.Base(name) != name {
			http.NotFound(w, r)
			return
		}
		http.ServeFile(w, r, filepath.Join(portraits, name))
	})
	router.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		http.ServeFile(w, r, index)
	})

	addr := os.Getenv("LISTEN_ADDR")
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

func (a api) session(w http.ResponseWriter, r *http.Request) {
	a.query(w, r, "Sessão indisponível.", lapsSQL+sessionSQL, sessionKey, nil, circuitLength)
}

func (a api) telemetry(w http.ResponseWriter, r *http.Request) {
	query, err := url.ParseQuery(r.URL.RawQuery)
	if err != nil {
		writeError(w, http.StatusBadRequest, "Parâmetros inválidos.")
		return
	}
	driver, driverOK := positiveInteger(query["driver"])
	lap, lapOK := positiveInteger(query["lap"])
	if !driverOK || !lapOK {
		writeError(w, http.StatusBadRequest, "Informe driver e lap como inteiros positivos.")
		return
	}
	a.query(w, r, "Telemetria indisponível para este piloto e volta.", lapsSQL+telemetrySQL, sessionKey, driver, lap)
}

func positiveInteger(values []string) (int32, bool) {
	if len(values) != 1 {
		return 0, false
	}
	number, err := strconv.ParseInt(values[0], 10, 32)
	return int32(number), err == nil && number > 0
}

func (a api) query(w http.ResponseWriter, r *http.Request, unavailable, sql string, args ...any) {
	ctx, cancel := context.WithTimeout(r.Context(), databaseTimeout)
	defer cancel()
	var result json.RawMessage
	err := a.db.QueryRow(ctx, sql, args...).Scan(&result)
	switch {
	case errors.Is(err, pgx.ErrNoRows):
		writeError(w, http.StatusNotFound, unavailable)
	case err != nil:
		log.Printf("%s: %v", r.URL.Path, err)
		writeError(w, http.StatusInternalServerError, "Não foi possível consultar os dados.")
	default:
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		_, _ = w.Write(result)
	}
}

func writeError(w http.ResponseWriter, status int, message string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(struct {
		Error string `json:"error"`
	}{Error: message})
}
