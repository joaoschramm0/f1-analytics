package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
	"log"
	"math"
	"net/http"
	"sort"
	"strconv"
	"time"
)

const (
	liveWindowLimit  = 180
	liveStreamWindow = 30
	liveTickInterval = 500 * time.Millisecond
)

//go:embed live_clock.sql
var liveClockSQL string

//go:embed live_meta.sql
var liveMetaSQL string

//go:embed live_window.sql
var liveWindowSQL string

type liveClock struct {
	start    *time.Time
	duration float64
}

// The tuple follows the API order: time, track position, speed, gear, throttle, brake, RPM, lap.
type liveSample [8]*float64

type liveWindow struct {
	From float64                 `json:"from"`
	To   float64                 `json:"to"`
	Cars map[string][]liveSample `json:"cars"`
}

type liveTick struct {
	Time float64               `json:"tS"`
	Cars map[string]liveSample `json:"cars"`
}

func (a api) liveMeta(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	sk, ok := a.sessionKeyParam(w, r, query)
	if ok {
		a.query(w, r, readCacheControl, "Sessão indisponível.", a.liveClockQuery+liveMetaSQL, sk)
	}
}

func (a api) liveWindow(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	from, fromOK := liveNumber(query["from"], -1)
	to, toOK := liveNumber(query["to"], -1)
	if !fromOK || !toOK || from < 0 || to <= from || to-from > liveWindowLimit {
		writeError(w, http.StatusBadRequest, "Informe from e to com 0 ≤ from < to e intervalo de até 180 segundos.")
		return
	}
	sk, ok := a.sessionKeyParam(w, r, query)
	if !ok {
		return
	}
	if path, eligible := liveChunkPath(sk, from, to); eligible && a.chunks.serve(w, r, path) {
		return
	}
	clock, ok := a.readLiveClock(w, r, sk)
	if !ok {
		return
	}
	cars, err := a.liveCars(r.Context(), sk, clock, from, to)
	if err != nil {
		log.Printf("%s: %v", r.URL.Path, err)
		writeError(w, http.StatusInternalServerError, "Não foi possível consultar os dados.")
		return
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	_ = json.NewEncoder(w).Encode(liveWindow{From: from, To: to, Cars: cars})
}

func (a api) liveStream(w http.ResponseWriter, r *http.Request) {
	query, ok := requestQuery(w, r)
	if !ok {
		return
	}
	from, fromOK := liveNumber(query["from"], 0)
	rate, rateOK := liveNumber(query["rate"], 1)
	if !fromOK || !rateOK || from < 0 || rate <= 0 {
		writeError(w, http.StatusBadRequest, "Informe from não negativo e rate positivo.")
		return
	}
	sk, ok := a.sessionKeyParam(w, r, query)
	if !ok {
		return
	}
	clock, ok := a.readLiveClock(w, r, sk)
	if !ok {
		return
	}

	controller := http.NewResponseController(w)
	if err := controller.SetWriteDeadline(time.Now().Add(databaseTimeout)); err != nil {
		writeError(w, http.StatusInternalServerError, "Streaming indisponível.")
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	if err := controller.Flush(); err != nil {
		return
	}

	ticker := time.NewTicker(liveTickInterval)
	defer ticker.Stop()
	var cars map[string][]liveSample
	windowEnd := -1.0
	for frame := 0; ; frame++ {
		t := from + (float64(frame)*liveTickInterval.Seconds())*rate
		if r.Context().Err() != nil || clock.start == nil || t > clock.duration {
			return
		}
		if t >= windowEnd {
			windowStart := math.Floor(t/liveStreamWindow) * liveStreamWindow
			windowEnd = windowStart + liveStreamWindow
			var err error
			cars, err = a.liveCars(r.Context(), sk, clock, windowStart, windowEnd)
			if err != nil {
				if r.Context().Err() == nil {
					log.Printf("%s: %v", r.URL.Path, err)
				}
				return
			}
		}

		tick := liveTick{Time: t, Cars: make(map[string]liveSample)}
		bucketStart := math.Floor(t*2) / 2
		for driver, samples := range cars {
			i := sort.Search(len(samples), func(i int) bool { return *samples[i][0] >= bucketStart })
			if i < len(samples) && *samples[i][0] < bucketStart+0.5 {
				tick.Cars[driver] = samples[i]
			}
		}
		event, err := json.Marshal(tick)
		if err != nil {
			log.Printf("%s: %v", r.URL.Path, err)
			return
		}
		if err := controller.SetWriteDeadline(time.Now().Add(databaseTimeout)); err != nil {
			return
		}
		if _, err := fmt.Fprintf(w, "event: tick\ndata: %s\n\n", event); err != nil {
			return
		}
		if err := controller.Flush(); err != nil {
			return
		}
		select {
		case <-r.Context().Done():
			return
		case <-ticker.C:
		}
	}
}

func (a api) readLiveClock(w http.ResponseWriter, r *http.Request, sk int64) (liveClock, bool) {
	ctx, cancel := context.WithTimeout(r.Context(), databaseTimeout)
	defer cancel()
	var clock liveClock
	err := a.db.QueryRow(ctx, a.liveClockQuery+`
		SELECT t_start, coalesce(extract(epoch FROM t_end - t_start), 0)::double precision
		FROM live_clock`, sk).Scan(&clock.start, &clock.duration)
	if err != nil {
		writeQueryError(w, r, err, "Sessão indisponível.")
	}
	return clock, err == nil
}

func (a api) liveCars(ctx context.Context, sk int64, clock liveClock, from, to float64) (map[string][]liveSample, error) {
	cars := make(map[string][]liveSample)
	if clock.start == nil || from > clock.duration {
		return cars, nil
	}
	to = math.Min(to, clock.duration)
	first := clock.start.Add(time.Duration(math.Round(from * float64(time.Second))))
	last := clock.start.Add(time.Duration(math.Round(to * float64(time.Second))))
	ctx, cancel := context.WithTimeout(ctx, databaseTimeout)
	defer cancel()
	rows, err := a.db.Query(ctx, liveWindowSQL, sk, *clock.start, first, last, from, to)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var driver int32
		var sample liveSample
		err := rows.Scan(&driver, &sample[0], &sample[1], &sample[2], &sample[3],
			&sample[4], &sample[5], &sample[6], &sample[7])
		if err != nil {
			return nil, err
		}
		key := strconv.FormatInt(int64(driver), 10)
		cars[key] = append(cars[key], sample)
	}
	return cars, rows.Err()
}

func liveNumber(values []string, fallback float64) (float64, bool) {
	if len(values) == 0 {
		return fallback, true
	}
	if len(values) != 1 {
		return 0, false
	}
	value, err := strconv.ParseFloat(values[0], 64)
	return value, err == nil && !math.IsNaN(value) && !math.IsInf(value, 0)
}
