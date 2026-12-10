package models_test

import (
	"testing"
	"time"

	"github.com/scylladb/argus/cli/internal/models"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func TestRunBaseWindow_ParsesStartAndEnd(t *testing.T) {
	run := models.RunBase{StartTime: "2026-09-30T22:10:44.000Z", EndTime: "2026-10-01T02:10:44.500Z"}

	start, end, err := run.Window(time.Now())

	require.NoError(t, err)
	assert.Equal(t, time.Date(2026, 9, 30, 22, 10, 44, 0, time.UTC), start)
	assert.Equal(t, time.Date(2026, 10, 1, 2, 10, 44, 500_000_000, time.UTC), end)
}

func TestRunBaseWindow_EndsNowWithoutAnEndTime(t *testing.T) {
	now := time.Date(2026, 10, 1, 0, 0, 0, 0, time.UTC)
	run := models.RunBase{StartTime: "2026-09-30T22:10:44"}

	start, end, err := run.Window(now)

	require.NoError(t, err)
	assert.Equal(t, time.Date(2026, 9, 30, 22, 10, 44, 0, time.UTC), start)
	assert.Equal(t, now, end)
}

func TestRunBaseWindow_EndsNowWhileTheEndTimeIsTheEpoch(t *testing.T) {
	now := time.Date(2026, 10, 1, 0, 0, 0, 0, time.UTC)
	run := models.RunBase{StartTime: "2026-09-30T22:10:44.000Z", EndTime: "1970-01-01T00:00:00.000Z"}

	_, end, err := run.Window(now)

	require.NoError(t, err)
	assert.Equal(t, now, end)
}

func TestRunBaseWindow_RefusesARunWithoutAStartTime(t *testing.T) {
	_, _, err := models.RunBase{}.Window(time.Now())

	assert.Error(t, err)
}
