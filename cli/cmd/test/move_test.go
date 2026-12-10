package test

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/rs/zerolog"
	"github.com/scylladb/argus/cli/internal/api"
	"github.com/scylladb/argus/cli/internal/cmdctx"
	"github.com/scylladb/argus/cli/internal/output"
	"github.com/spf13/cobra"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

const (
	moveSource = "staging/longevity/longevity-frobnicator-4h"
	moveTarget = "staging/longevity/longevity-frobnicator-4h-tablets"
)

const mergePreview = `{
	"mode": "merge",
	"source": {"id": "6f0c3a52-1b1d-4b7e-9a51-2a4f0c3d9e11", "build_id": "staging/longevity/longevity-frobnicator-4h",
	           "name": "longevity-frobnicator-4h", "release": "staging", "group": "longevity",
	           "plugin_name": "scylla-cluster-tests"},
	"target": {"id": "0b7e2c11-7d54-4f0e-a0b3-5c9e8f1d2a33",
	           "build_id": "staging/longevity/longevity-frobnicator-4h-tablets", "name": "longevity-frobnicator-4h-tablets",
	           "release": "staging", "group": "longevity", "plugin_name": "scylla-cluster-tests"},
	"runs": [{"id": "a7b1c2d3-0000-4000-8000-000000000412", "plugin_name": "scylla-cluster-tests", "build_number": 412,
	          "start_time": "2026-12-01T10:00:00Z"}],
	"references": [{"table": "views", "count": 1, "names": ["Longevity overview"]}],
	"build_number_collisions": [412],
	"jenkins": {"action": "delete", "source": "staging/longevity/longevity-frobnicator-4h", "target": null, "note": null},
	"warnings": ["1 build numbers exist in both jobs."],
	"blockers": %BLOCKERS%
}`

type moveCall struct {
	path string
	body map[string]any
}

// runMoveCmd runs "test move" against a stub API that answers the preview with
// mergePreview (with the given blockers) and the move with a merge result.
func runMoveCmd(t *testing.T, blockers string, text bool, flags map[string]string) (string, []moveCall, error) {
	t.Helper()
	var calls []moveCall
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		var body map[string]any
		require.NoError(t, json.Unmarshal(raw, &body))
		calls = append(calls, moveCall{path: r.URL.Path, body: body})
		payload := `{"mode": "merge", "test_id": "0b7e2c11-7d54-4f0e-a0b3-5c9e8f1d2a33", "build_id": "` + moveTarget +
			`", "runs_moved": 1}`
		if r.URL.Path == "/api/v1/test/"+moveSource+"/move/preview" {
			payload = strings.ReplaceAll(mergePreview, "%BLOCKERS%", blockers)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status": "ok", "response": ` + payload + `}`))
	}))
	t.Cleanup(srv.Close)
	client, err := api.New(srv.URL, api.WithHTTPClient(srv.Client()))
	require.NoError(t, err)

	parent := moveParent()
	cmd, _, err := parent.Find([]string{"move"})
	require.NoError(t, err)
	for name, value := range flags {
		require.NoError(t, cmd.Flags().Set(name, value))
	}
	var buf bytes.Buffer
	ctx := cmdctx.WithLogger(context.Background(), zerolog.Nop())
	ctx = cmdctx.WithAPIClient(ctx, client)
	ctx = cmdctx.WithOutputter(ctx, output.New(&buf, text))
	cmd.SetContext(ctx)
	err = cmd.RunE(cmd, nil)
	return buf.String(), calls, err
}

func TestMove_DryRunPrintsThePreviewAndMovesNothing(t *testing.T) {
	out, calls, err := runMoveCmd(t, "[]", true, map[string]string{
		"build-id": moveSource, "to": " " + moveTarget + " ", "dry-run": "true"})

	require.NoError(t, err)
	require.Len(t, calls, 1)
	assert.Equal(t, "/api/v1/test/"+moveSource+"/move/preview", calls[0].path)
	assert.Equal(t, map[string]any{"buildId": moveTarget}, calls[0].body)
	assert.Contains(t, out, "Deletes the job "+moveSource+" and its builds")
	assert.Contains(t, out, "#412")
	assert.Contains(t, out, "Longevity overview")
}

func TestMove_YesMovesAfterThePreview(t *testing.T) {
	out, calls, err := runMoveCmd(t, "[]", false, map[string]string{"build-id": moveSource, "to": moveTarget, "yes": "true"})

	require.NoError(t, err)
	require.Len(t, calls, 2)
	assert.Equal(t, "/api/v1/test/"+moveSource+"/move", calls[1].path)
	assert.Equal(t, map[string]any{"buildId": moveTarget}, calls[1].body)
	assert.Contains(t, out, `"runs_moved": 1`)
}

func TestMove_BlockersRefuseTheMove(t *testing.T) {
	_, calls, err := runMoveCmd(t, `["Release staging is not user editable"]`, false,
		map[string]string{"build-id": moveSource, "to": moveTarget, "yes": "true"})

	require.Error(t, err)
	assert.Contains(t, err.Error(), "Release staging is not user editable")
	assert.Len(t, calls, 1)
}

func TestMove_RequiresTo(t *testing.T) {
	cmd, _, err := moveParent().Find([]string{"move"})
	require.NoError(t, err)
	require.NoError(t, cmd.Flags().Set("build-id", moveSource))

	assert.Error(t, cmd.ValidateRequiredFlags())
}

func moveParent() *cobra.Command {
	parent := &cobra.Command{Use: "test"}
	registerMove(parent)
	return parent
}
