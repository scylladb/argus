//go:build unix

package cmd

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/scylladb/argus/cli/internal/api"
	"github.com/scylladb/argus/cli/internal/output"
	"github.com/spf13/cobra"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

const grafanaTestStack = "monitor/monitoring_data_stack_branch-4.17_2026.1.tar.gz"

// grafanaStack returns a monitoring stack archive with the Detailed dashboard.
func grafanaStack(t *testing.T) string {
	t.Helper()
	dash := `{"uid": "detailed-2026-1", "title": "Detailed", "panels": [
		{"id": 1, "title": "Load", "type": "timeseries"},
		{"id": 2, "title": "Load per shard", "type": "timeseries"}]}`
	var buf bytes.Buffer
	gw := gzip.NewWriter(&buf)
	tw := tar.NewWriter(gw)
	name := "scylla-monitoring/grafana/build/ver_2026.1/scylla-detailed.2026.1.json"
	require.NoError(t, tw.WriteHeader(&tar.Header{Name: name, Mode: 0o644, Size: int64(len(dash)), Typeflag: tar.TypeReg}))
	_, err := tw.Write([]byte(dash))
	require.NoError(t, err)
	require.NoError(t, tw.Close())
	require.NoError(t, gw.Close())
	return buf.String()
}

// fakeGrafana serves the Grafana API that the grafana commands use, and keeps
// the requests it saw.
type fakeGrafana struct {
	mu       sync.Mutex
	renders  []url.Values
	adhocs   []string
	deletes  []string
	srv      *httptest.Server
	pngBytes []byte
}

func newFakeGrafana(t *testing.T) *fakeGrafana {
	t.Helper()
	g := &fakeGrafana{pngBytes: []byte("\x89PNG fake")}
	g.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		g.mu.Lock()
		defer g.mu.Unlock()
		switch {
		case r.URL.Path == "/api/health":
			_, _ = io.WriteString(w, `{"database": "ok"}`)
		case r.URL.Path == "/api/search":
			_, _ = io.WriteString(w, `[{"uid": "detailed-2026-1", "title": "Detailed", "url": "/d/detailed-2026-1/detailed"},
				{"uid": "detailed-io", "title": "Detailed IO", "url": "/d/detailed-io/detailed-io"}]`)
		case r.URL.Path == "/apis/dashboard.grafana.app/v2/namespaces/default/dashboards/detailed-2026-1":
			_, _ = io.WriteString(w, `{"spec": {"title": "Detailed",
				"elements": {
					"panel-1": {"kind": "Panel", "spec": {"id": 1, "title": "Load"}},
					"panel-2": {"kind": "Panel", "spec": {"id": 2, "title": "Load per shard"}}},
				"layout": {"kind": "GridLayout", "spec": {"items": [
					{"kind": "GridLayoutItem", "spec": {"element": {"name": "panel-1"}}},
					{"kind": "GridLayoutItem", "spec": {"element": {"name": "panel-2"}}}]}}}}`)
		case r.Method == http.MethodDelete:
			g.deletes = append(g.deletes, strings.TrimPrefix(r.URL.Path, "/api/dashboards/uid/"))
			_, _ = io.WriteString(w, `{}`)
		case r.URL.Path == "/api/dashboards/db":
			body, _ := io.ReadAll(r.Body)
			g.adhocs = append(g.adhocs, string(body))
			_, _ = io.WriteString(w, `{"uid": "argus-adhoc", "slug": "argus-adhoc"}`)
		case strings.HasPrefix(r.URL.Path, "/render/d-solo/"):
			g.renders = append(g.renders, r.URL.Query())
			w.Header().Set("Content-Type", "image/png")
			_, _ = w.Write(g.pngBytes)
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(g.srv.Close)
	t.Setenv("FAKE_ENGINE_GRAFANA_PORT", strings.TrimPrefix(g.srv.URL, "http://127.0.0.1:"))
	return g
}

// grafanaRunAPI serves the run promTestRunID with its time range.
func grafanaRunAPI(t *testing.T) *api.Client {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var payload string
		switch r.URL.Path {
		case "/api/v1/run/" + promTestRunID + "/type":
			payload = `{"run_type": "scylla-cluster-tests"}`
		case "/api/v1/run/scylla-cluster-tests/" + promTestRunID:
			payload = `{"id": "` + promTestRunID + `", "start_time": "2026-05-28T13:00:00.000Z", "end_time": "2026-05-28T14:00:00.000Z"}`
		default:
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"status": "ok", "response": `+payload+`}`)
	}))
	t.Cleanup(srv.Close)
	client, err := api.New(srv.URL, api.WithHTTPClient(srv.Client()))
	require.NoError(t, err)
	return client
}

// runGrafanaCmd runs a fresh copy of run with the flags that addFlags
// registers, set from args, and returns stdout and stderr.
func runGrafanaCmd(t *testing.T, ctx context.Context, run *cobra.Command, addFlags func(*cobra.Command), args ...string) (string, string, error) {
	t.Helper()
	c := &cobra.Command{RunE: run.RunE}
	addFlags(c)
	require.NoError(t, c.ParseFlags(args))
	var stdout, stderr bytes.Buffer
	c.SetContext(contextWithOutputter(ctx, output.New(&stdout, false)))
	c.SetOut(&stdout)
	c.SetErr(&stderr)
	err := c.RunE(c, nil)
	return stdout.String(), stderr.String(), err
}

func startFlags(c *cobra.Command) { addRunRefFlags(c, true) }

func stopFlags(c *cobra.Command) {
	addRunRefFlags(c, false)
	c.Flags().Bool("all", false, "")
}

func engineContainers(t *testing.T, state string) []string {
	t.Helper()
	entries, err := os.ReadDir(filepath.Join(state, "c"))
	require.NoError(t, err)
	var names []string
	for _, e := range entries {
		names = append(names, e.Name())
	}
	return names
}

func TestPromStart_ExtractsTheRunDashboards(t *testing.T) {
	ctx, _, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.NoError(t, err)
	assert.FileExists(t, filepath.Join(promDataRoot(), promTestRunID, "grafana", "dashboards", "scylla-detailed.2026.1.json"))
}

func TestPromStart_StartsWithoutAMonitoringStack(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.NoError(t, err)
	assert.DirExists(t, filepath.Join(promDataRoot(), promTestRunID, "grafana", "dashboards"))
}

func TestGrafanaStart_RunsPrometheusRendererAndGrafanaOnTheRunNetwork(t *testing.T) {
	ctx, state, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	newFakeGrafana(t)

	out, _, err := runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)

	require.NoError(t, err)
	assert.Equal(t, "Grafana running at http://localhost:"+os.Getenv("FAKE_ENGINE_GRAFANA_PORT")+"\n", out)
	log := engineLog(t, state)
	steps := []string{
		"docker network create argus-mon-1e72eebe",
		"docker run -d --name argus-prom-1e72eebe --network argus-mon-1e72eebe --network-alias prometheus",
		"docker run -d --name argus-grender-1e72eebe --network argus-mon-1e72eebe",
		"docker run -d --name argus-grafana-1e72eebe --network argus-mon-1e72eebe",
	}
	last := -1
	for _, step := range steps {
		i := strings.Index(log, step)
		require.Greater(t, i, last, "%q out of order in\n%s", step, log)
		last = i
	}
	assert.FileExists(t, filepath.Join(promDataRoot(), promTestRunID, "grafana", "provisioning", "datasources", "prometheus.yaml"))
}

func TestGrafanaStart_ReusesARunningGrafana(t *testing.T) {
	ctx, state, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	newFakeGrafana(t)
	_, _, err := runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)
	require.NoError(t, err)
	runs := strings.Count(engineLog(t, state), " run -d ")

	_, _, err = runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)

	require.NoError(t, err)
	assert.Equal(t, runs, strings.Count(engineLog(t, state), " run -d "))
}

// The lock covers the Grafana side too: a start that runs Prometheus and then
// Grafana never interleaves with another start of the run.
func TestGrafanaStart_HoldsTheRunLockUntilGrafanaRuns(t *testing.T) {
	ctx, state, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	newFakeGrafana(t)
	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)
	require.NoError(t, err)
	unlock, err := lockRun(ctx, io.Discard, promDataRoot(), promTestRunID)
	require.NoError(t, err)
	done := make(chan error, 1)
	go func() {
		_, _, err := runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)
		done <- err
	}()

	select {
	case err := <-done:
		t.Fatalf("grafana start did not wait for the lock: %v", err)
	case <-time.After(time.Second):
	}
	assert.NotContains(t, engineLog(t, state), "--name argus-grafana-")
	unlock()

	require.NoError(t, <-done)
	assert.Contains(t, engineLog(t, state), "--name argus-grafana-1e72eebe")
}

// envValue returns the value of `-e name=value` on every engine log line
// that runs container.
func envValue(t *testing.T, log, container, name string) []string {
	t.Helper()
	var values []string
	for line := range strings.Lines(log) {
		if !strings.Contains(line, "--name "+container+" ") {
			continue
		}
		_, rest, ok := strings.Cut(line, "-e "+name+"=")
		require.True(t, ok, line)
		values = append(values, strings.Fields(rest)[0])
	}
	return values
}

func TestGrafanaStart_ReplacesADeadRendererWithTheSameToken(t *testing.T) {
	ctx, state, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	newFakeGrafana(t)
	_, _, err := runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)
	require.NoError(t, err)
	require.NoError(t, os.WriteFile(filepath.Join(state, "x", "argus-grender-1e72eebe"), nil, 0o644))

	_, _, err = runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)

	require.NoError(t, err)
	log := engineLog(t, state)
	renderers := envValue(t, log, "argus-grender-1e72eebe", "AUTH_TOKEN")
	require.Len(t, renderers, 2)
	assert.Equal(t, renderers[0], renderers[1])
	assert.Equal(t, []string{renderers[0]}, envValue(t, log, "argus-grafana-1e72eebe", "GF_RENDERING_RENDERER_TOKEN"))
}

func TestGrafanaStop_KeepsPrometheus(t *testing.T) {
	ctx, state, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	newFakeGrafana(t)
	_, _, err := runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)
	require.NoError(t, err)

	out, _, err := runGrafanaCmd(t, ctx, grafanaStopCmd, stopFlags, "--run-id", promTestRunID)

	require.NoError(t, err)
	assert.Equal(t, "Stopped and removed argus-grafana-1e72eebe and argus-grender-1e72eebe\n", out)
	assert.Equal(t, []string{"argus-prom-1e72eebe"}, engineContainers(t, state))
	assert.FileExists(t, filepath.Join(state, "n", "argus-mon-1e72eebe"))
}

func TestPromStop_RemovesTheGrafanaSide(t *testing.T) {
	ctx, state, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	newFakeGrafana(t)
	_, _, err := runGrafanaCmd(t, ctx, grafanaStartCmd, startFlags, "--run-id", promTestRunID)
	require.NoError(t, err)

	_, err = runPromCmd(t, ctx, promStopCmd, promTestRunID)

	require.NoError(t, err)
	assert.Empty(t, engineContainers(t, state))
	assert.Contains(t, engineLog(t, state), "docker rm -f argus-grafana-1e72eebe argus-grender-1e72eebe")
	assert.Contains(t, engineLog(t, state), "docker network rm argus-mon-1e72eebe")
}

func TestPromStopAll_SweepsGrafanaLeftovers(t *testing.T) {
	ctx, state, _ := promCmdEnv(t)
	for _, f := range []string{"c/argus-grafana-deadbeef", "c/argus-grender-deadbeef", "n/argus-mon-deadbeef", "n/my-argus-mon-x"} {
		require.NoError(t, os.MkdirAll(filepath.Dir(filepath.Join(state, f)), 0o755))
		require.NoError(t, os.WriteFile(filepath.Join(state, f), nil, 0o644))
	}

	_, _, err := runGrafanaCmd(t, ctx, promStopCmd, stopFlags, "--all")

	require.NoError(t, err)
	assert.Empty(t, engineContainers(t, state))
	assert.NoFileExists(t, filepath.Join(state, "n", "argus-mon-deadbeef"))
	assert.FileExists(t, filepath.Join(state, "n", "my-argus-mon-x"))
}

func TestGrafanaScreenshot_WritesThePanelOverTheRun(t *testing.T) {
	ctx, _, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	ctx = contextWithAPIClient(ctx, grafanaRunAPI(t))
	g := newFakeGrafana(t)
	png := filepath.Join(t.TempDir(), "load.png")

	out, stderr, err := runGrafanaCmd(t, ctx, grafanaScreenshotCmd, addGrafanaScreenshotFlags,
		"--run-id", promTestRunID, "--dashboard", "detailed", "--panel", "LOAD", "--var", "cluster=c1", "-o", png)

	require.NoError(t, err)
	written, err := os.ReadFile(png)
	require.NoError(t, err)
	assert.Equal(t, g.pngBytes, written)
	assert.Contains(t, stderr, "also matches dashboard: Detailed IO")
	assert.Contains(t, stderr, "also matches: 2 Load per shard")

	g.mu.Lock()
	defer g.mu.Unlock()
	require.Len(t, g.renders, 1)
	q := g.renders[0]
	assert.Equal(t, "1", q.Get("panelId"))
	assert.Equal(t, "1779973200000", q.Get("from"))
	assert.Equal(t, "1779976800000", q.Get("to"))
	assert.Equal(t, "c1", q.Get("var-cluster"))

	var img struct {
		Path    string `json:"path"`
		PanelID int    `json:"panel_id"`
		Panel   string `json:"panel"`
		From    string `json:"from"`
	}
	require.NoError(t, json.Unmarshal([]byte(out), &img))
	assert.Equal(t, png, img.Path)
	assert.Equal(t, 1, img.PanelID)
	assert.Equal(t, "Load", img.Panel)
	assert.Equal(t, "2026-05-28T13:00:00Z", img.From)
}

func TestGrafanaScreenshot_NamesTheFileAfterTheRequest(t *testing.T) {
	ctx, _, _ := promCmdEnvWith(t, map[string]string{grafanaTestStack: grafanaStack(t)})
	ctx = contextWithAPIClient(ctx, grafanaRunAPI(t))
	newFakeGrafana(t)
	dir := t.TempDir()
	t.Chdir(dir)
	shoot := func(args ...string) string {
		t.Helper()
		out, _, err := runGrafanaCmd(t, ctx, grafanaScreenshotCmd, addGrafanaScreenshotFlags,
			append([]string{"--run-id", promTestRunID, "--dashboard", "detailed", "--panel", "load"}, args...)...)
		require.NoError(t, err)
		var img struct {
			Path string `json:"path"`
		}
		require.NoError(t, json.Unmarshal([]byte(out), &img))
		return img.Path
	}

	first := shoot("--var", "node=a")
	again := shoot("--var", "node=a")
	other := shoot("--var", "node=b")
	later := shoot("--var", "node=a", "--from", "1779974000")

	assert.Equal(t, dir, filepath.Dir(first))
	assert.Regexp(t, `^grafana-1e72eebe-load-[0-9a-f]{6}\.png$`, filepath.Base(first))
	assert.Equal(t, first, again)
	assert.NotEqual(t, first, other)
	assert.NotEqual(t, first, later)
	assert.FileExists(t, other)
}

func TestGrafanaImageName_ShortensALongTitle(t *testing.T) {
	name := grafanaImageName(promTestRunID, "Requests Served per [[by]] - Coordinator, in the per server nemesis dashboard", "x")

	assert.Regexp(t, `^grafana-1e72eebe-requests-served-per-by-coordinator-in-th-[0-9a-f]{6}\.png$`, name)
}

func TestGrafanaScreenshot_RefusesARunWithoutDashboards(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)
	newFakeGrafana(t)

	_, _, err := runGrafanaCmd(t, ctx, grafanaScreenshotCmd, addGrafanaScreenshotFlags,
		"--run-id", promTestRunID, "--dashboard", "detailed", "--panel", "load")

	require.ErrorContains(t, err, "holds no Grafana dashboards")
}

func TestGrafanaGraph_RendersTheQuery(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)
	g := newFakeGrafana(t)
	png := filepath.Join(t.TempDir(), "graph.png")
	query := `sum(rate(scylla_transport_requests_served{cluster="c1"}[1m]))`

	_, _, err := runGrafanaCmd(t, ctx, grafanaGraphCmd, addGrafanaGraphFlags,
		"--run-id", promTestRunID, "--query", query, "--from", "1779973200", "--to", "1779976800", "-o", png)

	require.NoError(t, err)
	assert.FileExists(t, png)
	g.mu.Lock()
	defer g.mu.Unlock()
	require.Len(t, g.adhocs, 1)
	var body struct {
		Dashboard struct {
			Panels []struct {
				Targets []struct {
					Expr string `json:"expr"`
				} `json:"targets"`
			} `json:"panels"`
		} `json:"dashboard"`
	}
	require.NoError(t, json.Unmarshal([]byte(g.adhocs[0]), &body))
	assert.Equal(t, query, body.Dashboard.Panels[0].Targets[0].Expr)
	require.Len(t, g.renders, 1)
	assert.Equal(t, "1779973200000", g.renders[0].Get("from"))
	assert.Equal(t, []string{"argus-adhoc"}, g.deletes)
}
