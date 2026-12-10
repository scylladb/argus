package models

import (
	"errors"
	"fmt"
	"time"
)

// GrafanaImage describes a panel picture that argus grafana wrote.
type GrafanaImage struct {
	Path      string `json:"path"`
	RunID     string `json:"run_id"`
	Dashboard string `json:"dashboard"`
	Panel     string `json:"panel"`
	PanelID   int    `json:"panel_id"`
	From      string `json:"from"`
	To        string `json:"to"`
}

// Window returns the time range of the run. A run that has not ended, whose
// end time is empty or the Unix epoch, ends at now. A time without a zone is
// UTC.
func (b RunBase) Window(now time.Time) (time.Time, time.Time, error) {
	if b.StartTime == "" {
		return time.Time{}, time.Time{}, errors.New("the run has no start time")
	}
	start, err := parseRunTime(b.StartTime)
	if err != nil {
		return time.Time{}, time.Time{}, err
	}
	if b.EndTime == "" {
		return start, now, nil
	}
	end, err := parseRunTime(b.EndTime)
	if err != nil {
		return time.Time{}, time.Time{}, err
	}
	if !end.After(start) {
		return start, now, nil
	}
	return start, end, nil
}

func parseRunTime(s string) (time.Time, error) {
	if t, err := time.Parse(time.RFC3339Nano, s); err == nil {
		return t.UTC(), nil
	}
	t, err := time.ParseInLocation("2006-01-02T15:04:05.999999999", s, time.UTC)
	if err != nil {
		return time.Time{}, fmt.Errorf("parsing run time %q: %w", s, err)
	}
	return t, nil
}
