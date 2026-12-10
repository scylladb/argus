package grafana

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"encoding/json"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func TestStackVersion_TakesThePartAfterTheLastUnderscore(t *testing.T) {
	v, err := StackVersion("monitoring_data_stack_branch-4.17_2026.1.tar.gz")
	require.NoError(t, err)
	assert.Equal(t, "2026.1", v)

	v, err = StackVersion("monitoring_data_stack_branch-4.17_master.tar.gz")
	require.NoError(t, err)
	assert.Equal(t, "master", v)
}

func TestStackVersion_RefusesAMalformedName(t *testing.T) {
	for _, name := range []string{
		"monitoring_data_stack_branch-4.17.tar.gz",
		"monitoring_data_stack_branch-4.17_.tar.gz",
		"prometheus_data_1.tar.zst",
		"monitoring_data_stack_x_2026.1/../a.tar.gz",
	} {
		_, err := StackVersion(name)
		assert.Error(t, err, name)
	}
}

func tarGz(t *testing.T, files map[string]string) *bytes.Reader {
	t.Helper()
	names := make([]string, 0, len(files))
	for name := range files {
		names = append(names, name)
	}
	sort.Strings(names)
	var buf bytes.Buffer
	gw := gzip.NewWriter(&buf)
	tw := tar.NewWriter(gw)
	for _, name := range names {
		data := files[name]
		require.NoError(t, tw.WriteHeader(&tar.Header{Name: name, Mode: 0o600, Size: int64(len(data)), Typeflag: tar.TypeReg}))
		_, err := tw.Write([]byte(data))
		require.NoError(t, err)
	}
	require.NoError(t, tw.Close())
	require.NoError(t, gw.Close())
	return bytes.NewReader(buf.Bytes())
}

func dirNames(t *testing.T, dir string) []string {
	t.Helper()
	entries, err := os.ReadDir(dir)
	require.NoError(t, err)
	var names []string
	for _, e := range entries {
		names = append(names, e.Name())
	}
	return names
}

const dashJSON = `{"title": "Detailed", "uid": "detailed-2026-1", "panels": []}`

func TestExtractDashboards_KeepsTheRunVersionAndTheAddons(t *testing.T) {
	dest := filepath.Join(t.TempDir(), "dashboards")
	archive := tarGz(t, map[string]string{
		"scylla-monitoring/grafana/build/ver_2026.1/scylla-detailed.2026.1.json": dashJSON,
		"scylla-monitoring/grafana/build/ver_2025.4/scylla-detailed.2025.4.json": dashJSON,
		"scylla-monitoring/grafana/scylla-detailed.template.json":                `{"dashboard": {"class": "dashboard", "rows": []}}`,
		"scylla-monitoring/sct_monitoring_addons/scylla-dash-per-server.json":    `{"dashboard": {"title": "Per server", "panels": []}}`,
		"scylla-monitoring/sct_monitoring_addons/annotations.json":               `[{"id": 1}]`,
		"scylla-monitoring/sct_monitoring_addons/notes.txt":                      `x`,
		"scylla-monitoring/prometheus/prometheus.yml":                            `x`,
	})

	n, err := ExtractDashboards(archive, "2026.1", dest)

	require.NoError(t, err)
	assert.Equal(t, 2, n)
	assert.ElementsMatch(t, []string{"scylla-detailed.2026.1.json", "scylla-dash-per-server.json"}, dirNames(t, dest))

	raw, err := os.ReadFile(filepath.Join(dest, "scylla-dash-per-server.json"))
	require.NoError(t, err)
	var dash map[string]any
	require.NoError(t, json.Unmarshal(raw, &dash))
	assert.Equal(t, "Per server", dash["title"])

	info, err := os.Stat(filepath.Join(dest, "scylla-detailed.2026.1.json"))
	require.NoError(t, err)
	assert.Equal(t, os.FileMode(0o644), info.Mode().Perm())
}

func TestExtractDashboards_SuffixesADuplicateName(t *testing.T) {
	dest := filepath.Join(t.TempDir(), "dashboards")
	archive := tarGz(t, map[string]string{
		"a/sct_monitoring_addons/dash.json": dashJSON,
		"b/sct_monitoring_addons/dash.json": dashJSON,
	})

	n, err := ExtractDashboards(archive, "2026.1", dest)

	require.NoError(t, err)
	assert.Equal(t, 2, n)
	assert.ElementsMatch(t, []string{"dash.json", "dash-2.json"}, dirNames(t, dest))
}

func TestExtractDashboards_SkipsAnOversizedFile(t *testing.T) {
	maxDashboardSize = int64(len(dashJSON))
	t.Cleanup(func() { maxDashboardSize = 64 << 20 })
	dest := filepath.Join(t.TempDir(), "dashboards")
	archive := tarGz(t, map[string]string{
		"a/sct_monitoring_addons/small.json": dashJSON,
		"a/sct_monitoring_addons/large.json": dashJSON + strings.Repeat(" ", 10),
	})

	n, err := ExtractDashboards(archive, "2026.1", dest)

	require.NoError(t, err)
	assert.Equal(t, 1, n)
	assert.Equal(t, []string{"small.json"}, dirNames(t, dest))
}

func TestExtractDashboards_RefusesAStreamThatIsNotGzip(t *testing.T) {
	_, err := ExtractDashboards(bytes.NewReader([]byte("plain")), "2026.1", t.TempDir())
	assert.Error(t, err)
}

func TestFindPanel_TakesTheFirstMatchDepthFirst(t *testing.T) {
	panels := []Panel{
		{ID: 1, Title: "Overview", Type: "row"},
		{ID: 2, Title: "Load", Type: "timeseries"},
		{ID: 3, Title: "LWT", Type: "row", Panels: []Panel{
			{ID: 4, Title: "LWT load", Type: "timeseries"},
		}},
		{ID: 5, Title: "Load per shard", Type: "timeseries"},
	}

	match, others, err := FindPanel(panels, "load")

	require.NoError(t, err)
	assert.Equal(t, 2, match.ID)
	require.Len(t, others, 2)
	assert.Equal(t, 4, others[0].ID)
	assert.Equal(t, 5, others[1].ID)
}

func TestFindPanel_ReachesTheChildrenOfACollapsedRow(t *testing.T) {
	panels := []Panel{
		{ID: 1, Title: "CDC", Type: "row", Panels: []Panel{
			{ID: 7, Title: "CDC operations", Type: "timeseries"},
		}},
	}

	match, _, err := FindPanel(panels, "CDC OPER")

	require.NoError(t, err)
	assert.Equal(t, 7, match.ID)
}

func TestFindPanel_NeverMatchesARow(t *testing.T) {
	panels := []Panel{{ID: 1, Title: "Disk", Type: "row"}}

	_, _, err := FindPanel(panels, "disk")

	assert.Error(t, err)
}

func TestFindPanel_ListsTheTitlesOnAMiss(t *testing.T) {
	panels := []Panel{
		{ID: 1, Title: "Info", Type: "row"},
		{ID: 2, Title: "Load", Type: "timeseries"},
		{ID: 3, Title: "Reads", Type: "stat"},
	}

	_, _, err := FindPanel(panels, "memory")

	require.Error(t, err)
	assert.Contains(t, err.Error(), `"memory"`)
	assert.Contains(t, err.Error(), "Load")
	assert.Contains(t, err.Error(), "Reads")
	assert.NotContains(t, err.Error(), "Info")
}
