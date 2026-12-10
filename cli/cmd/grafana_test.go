package cmd

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func TestGrafanaRunArgs_PublishesOnLoopbackOnly(t *testing.T) {
	args := grafanaRunArgs("argus-grafana-x", "argus-mon-x", "argus-grender-x", "tok", "/data/run")

	i := slices.Index(args, "-p")
	require.GreaterOrEqual(t, i, 0)
	assert.Equal(t, "127.0.0.1::3000", args[i+1])
	assert.Equal(t, grafanaImage, args[len(args)-1])
}

func TestGrafanaRunArgs_MountsEverythingReadOnly(t *testing.T) {
	args := grafanaRunArgs("argus-grafana-x", "argus-mon-x", "argus-grender-x", "tok", "/data/run")

	var mounts []string
	for i, a := range args {
		if a == "-v" {
			mounts = append(mounts, args[i+1])
		}
	}
	assert.ElementsMatch(t, []string{
		"/data/run/grafana/provisioning/datasources:/etc/grafana/provisioning/datasources:ro,z",
		"/data/run/grafana/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro,z",
		"/data/run/grafana/dashboards:/var/lib/grafana/dashboards:ro,z",
	}, mounts)
}

func TestGrafanaRunArgs_PointsTheRendererAtEachOther(t *testing.T) {
	args := grafanaRunArgs("argus-grafana-x", "argus-mon-x", "argus-grender-x", "tok", "/data/run")

	joined := strings.Join(args, " ")
	assert.Contains(t, joined, "--network argus-mon-x")
	assert.Contains(t, joined, "-e GF_RENDERING_SERVER_URL=http://argus-grender-x:8081/render")
	assert.Contains(t, joined, "-e GF_RENDERING_CALLBACK_URL=http://argus-grafana-x:3000/")
	assert.Contains(t, joined, "-e GF_RENDERING_RENDERER_TOKEN=tok")
	assert.Contains(t, joined, "-e GF_AUTH_ANONYMOUS_ENABLED=true")
}

func TestRendererRunArgs_PublishesNoPort(t *testing.T) {
	args := rendererRunArgs("argus-grender-x", "argus-mon-x", "tok")

	assert.NotContains(t, args, "-p")
	assert.Equal(t, []string{"run", "-d", "--name", "argus-grender-x", "--network", "argus-mon-x",
		"-e", "AUTH_TOKEN=tok", grafanaRendererImage}, args)
}

func TestWriteGrafanaProvisioning_WritesAReadableDefaultDatasource(t *testing.T) {
	runDir := t.TempDir()

	require.NoError(t, writeGrafanaProvisioning(runDir))

	ds := filepath.Join(runDir, "grafana", "provisioning", "datasources", "prometheus.yaml")
	data, err := os.ReadFile(ds)
	require.NoError(t, err)
	assert.Contains(t, string(data), "uid: prometheus")
	assert.Contains(t, string(data), "isDefault: true")
	assert.Contains(t, string(data), "url: http://prometheus:9090")
	info, err := os.Stat(ds)
	require.NoError(t, err)
	assert.Equal(t, os.FileMode(0o644), info.Mode().Perm())
	assert.FileExists(t, filepath.Join(runDir, "grafana", "provisioning", "dashboards", "argus.yaml"))
}

func TestGrafanaTimeFlag_ReadsSecondsAndRFC3339(t *testing.T) {
	a, err := grafanaTimeFlag("1779973200")
	require.NoError(t, err)
	b, err := grafanaTimeFlag("2026-05-28T13:00:00Z")
	require.NoError(t, err)
	assert.Equal(t, a, b)

	_, err = grafanaTimeFlag("yesterday")
	assert.Error(t, err)
}
