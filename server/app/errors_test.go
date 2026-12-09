package app

import (
	"encoding/json"
	"errors"
	"net/http"
	"testing"

	"github.com/jackc/pgx/v5"
)

func TestAPIErrorMessages(t *testing.T) {
	missing := api{db: responseDatabase{row: responseRow{err: pgx.ErrNoRows}}}
	for _, tc := range []struct {
		path    string
		status  int
		message string
	}{
		{"/meetings?year=%ZZ", http.StatusBadRequest, "Invalid parameters."},
		{"/meetings?year=0", http.StatusBadRequest, "Provide year as a positive integer."},
		{"/sessions?meeting_key=0", http.StatusBadRequest, "Provide meeting_key as a positive integer."},
		{"/session?session_key=0", http.StatusBadRequest, "Provide session_key as a positive integer."},
		{"/telemetry?driver=4&lap=0", http.StatusBadRequest, "Provide driver and lap as positive integers."},
		{"/live/window?from=0&to=181", http.StatusBadRequest, "Provide from and to with 0 <= from < to and a window of up to 180 seconds."},
		{"/live/stream?from=0&rate=0", http.StatusBadRequest, "Provide a non-negative from and a positive rate."},
		{"/meetings", http.StatusNotFound, "Meetings unavailable."},
		{"/sessions", http.StatusNotFound, "Sessions unavailable."},
		{"/session?session_key=42", http.StatusNotFound, "Session unavailable."},
		{"/telemetry?session_key=42&driver=4&lap=1", http.StatusNotFound, "Telemetry unavailable for this driver and lap."},
		{"/strategy?session_key=42", http.StatusNotFound, "Strategy unavailable for this session."},
		{"/race-context?session_key=42", http.StatusNotFound, "Race context unavailable for this session."},
		{"/live/meta?session_key=42", http.StatusNotFound, "Session unavailable."},
		{"/live/window?session_key=42&from=0&to=60", http.StatusNotFound, "Session unavailable."},
	} {
		t.Run(tc.path, func(t *testing.T) {
			checkAPIError(t, missing, tc.path, tc.status, tc.message)
		})
	}

	unavailable := api{db: responseDatabase{row: responseRow{err: errors.New("database offline")}}}
	checkAPIError(t, unavailable, "/meetings", http.StatusInternalServerError, "Could not query data.")
}

func checkAPIError(t *testing.T, handler api, path string, status int, message string) {
	t.Helper()
	response := apiRequest(handler, "/api/v1"+path)
	var body map[string]string
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if response.Code != status || len(body) != 1 || body["error"] != message {
		t.Errorf("%s returned status %d and body %s; want status %d and error %q", path, response.Code, response.Body, status, message)
	}
}
