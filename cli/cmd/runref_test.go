package cmd

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/rs/zerolog"
	"github.com/scylladb/argus/cli/internal/api"
	"github.com/spf13/cobra"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

const runRefBuildPath = "/api/v1/test/scylla-master/longevity/longevity-10gb-3h-test/412"

// runRefCmd returns a command with the run reference flags, bound to an Argus
// stub that answers the build lookup with runs, and a counter of the requests
// the stub saw.
func runRefCmd(t *testing.T, runs string) (*cobra.Command, *int) {
	t.Helper()
	requests := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests++
		if r.URL.Path != runRefBuildPath {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status": "ok", "response": {"runs": ` + runs + `, "url": "x"}}`))
	}))
	t.Cleanup(srv.Close)
	client, err := api.New(srv.URL, api.WithHTTPClient(srv.Client()))
	require.NoError(t, err)

	c := &cobra.Command{Use: "x", RunE: func(*cobra.Command, []string) error { return nil }}
	addRunRefFlags(c, true)
	ctx := contextWithLogger(context.Background(), zerolog.Nop())
	c.SetContext(contextWithAPIClient(ctx, client))
	return c, &requests
}

func setBuildFlags(t *testing.T, c *cobra.Command) {
	t.Helper()
	require.NoError(t, c.Flags().Set("build-id", "scylla-master/longevity/longevity-10gb-3h-test"))
	require.NoError(t, c.Flags().Set("build-number", "412"))
}

func TestResolveRunRef_PassesTheRunIDThrough(t *testing.T) {
	c, requests := runRefCmd(t, `[]`)
	require.NoError(t, c.Flags().Set("run-id", stubRunID))

	runID, err := resolveRunRef(c)

	require.NoError(t, err)
	assert.Equal(t, stubRunID, runID)
	assert.Zero(t, *requests)
}

func TestResolveRunRef_ResolvesABuildWithOneRun(t *testing.T) {
	c, _ := runRefCmd(t, `[{"run_id": "`+stubRunID+`", "plugin_name": "scylla-cluster-tests"}]`)
	setBuildFlags(t, c)

	runID, err := resolveRunRef(c)

	require.NoError(t, err)
	assert.Equal(t, stubRunID, runID)
}

func TestResolveRunRef_RefusesABuildWithSeveralRuns(t *testing.T) {
	c, _ := runRefCmd(t, `[{"run_id": "r-one", "plugin_name": "scylla-cluster-tests"},
		{"run_id": "r-two", "plugin_name": "scylla-cluster-tests"}]`)
	setBuildFlags(t, c)

	_, err := resolveRunRef(c)

	require.Error(t, err)
	assert.Contains(t, err.Error(), "has 2 runs")
	assert.Contains(t, err.Error(), "r-one (scylla-cluster-tests)")
	assert.Contains(t, err.Error(), "r-two (scylla-cluster-tests)")
}

func TestResolveRunRef_RefusesABuildWithNoRuns(t *testing.T) {
	c, _ := runRefCmd(t, `[]`)
	setBuildFlags(t, c)

	_, err := resolveRunRef(c)

	require.Error(t, err)
	assert.Contains(t, err.Error(), "has no runs")
}

func TestAddRunRefFlags_RefusesARunIDWithABuild(t *testing.T) {
	c, _ := runRefCmd(t, `[]`)
	require.NoError(t, c.ParseFlags([]string{"--run-id", "r", "--build-id", "b", "--build-number", "1"}))

	assert.Error(t, c.ValidateFlagGroups())
}

func TestAddRunRefFlags_RefusesABuildIDWithoutANumber(t *testing.T) {
	c, _ := runRefCmd(t, `[]`)
	require.NoError(t, c.ParseFlags([]string{"--build-id", "b"}))

	assert.Error(t, c.ValidateFlagGroups())
}

func TestAddRunRefFlags_RequiresARunWhenAsked(t *testing.T) {
	c, _ := runRefCmd(t, `[]`)
	require.NoError(t, c.ParseFlags(nil))

	assert.Error(t, c.ValidateFlagGroups())
}
