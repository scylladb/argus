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

const dashV2JSON = `{"apiVersion": "dashboard.grafana.app/v2", "kind": "Dashboard",
	"metadata": {"name": "detailed-master"}, "spec": {"title": "Detailed", "elements": {}, "layout": {}}}`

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
	assert.Equal(t, Extracted{Versioned: 1, Addons: 1}, n)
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

func TestExtractDashboards_KeepsAGrafana13Dashboard(t *testing.T) {
	dest := filepath.Join(t.TempDir(), "dashboards")
	archive := tarGz(t, map[string]string{
		"scylla-monitoring/grafana/build/ver_master/scylla-detailed.master.json": dashV2JSON,
		"scylla-monitoring/grafana/build/ver_master/other.master.json":           `{"apiVersion": "v1", "kind": "ConfigMap", "spec": {"elements": {}}}`,
	})

	n, err := ExtractDashboards(archive, "master", dest)

	require.NoError(t, err)
	assert.Equal(t, Extracted{Versioned: 1}, n)
	raw, err := os.ReadFile(filepath.Join(dest, "scylla-detailed.master.json"))
	require.NoError(t, err)
	assert.JSONEq(t, dashV2JSON, string(raw))
}

func TestExtractDashboards_SuffixesADuplicateName(t *testing.T) {
	dest := filepath.Join(t.TempDir(), "dashboards")
	archive := tarGz(t, map[string]string{
		"a/sct_monitoring_addons/dash.json": dashJSON,
		"b/sct_monitoring_addons/dash.json": dashJSON,
	})

	n, err := ExtractDashboards(archive, "2026.1", dest)

	require.NoError(t, err)
	assert.Equal(t, Extracted{Addons: 2}, n)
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
	assert.Equal(t, Extracted{Addons: 1}, n)
	assert.Equal(t, []string{"small.json"}, dirNames(t, dest))
}

func TestExtractDashboards_RefusesAStreamThatIsNotGzip(t *testing.T) {
	_, err := ExtractDashboards(bytes.NewReader([]byte("plain")), "2026.1", t.TempDir())
	assert.Error(t, err)
}

// v2Layout is the Grafana 13 shape of a dashboard whose first row holds Load
// and Writes, whose collapsed second row holds tabs, and whose second tab
// holds Load per shard.
const v2Layout = `{"spec": {"title": "Detailed",
	"elements": {
		"panel-1": {"kind": "Panel", "spec": {"id": 1, "title": "Load", "vizConfig": {"group": "timeseries"}}},
		"panel-3": {"kind": "Panel", "spec": {"id": 3, "title": "Writes", "vizConfig": {"group": "stat"}}},
		"panel-7": {"kind": "Panel", "spec": {"id": 7, "title": "Load per shard", "vizConfig": {"group": "timeseries"}}},
		"panel-9": {"kind": "Panel", "spec": {"id": 9, "title": "", "vizConfig": {"group": "text"}}},
		"panel-5": {"kind": "Panel", "spec": {"id": 5, "title": "Unplaced"}}
	},
	"layout": {"kind": "RowsLayout", "spec": {"rows": [
		{"kind": "RowsLayoutRow", "spec": {"title": "Overview", "layout": {"kind": "GridLayout", "spec": {"items": [
			{"kind": "GridLayoutItem", "spec": {"element": {"kind": "ElementReference", "name": "panel-1"}}},
			{"kind": "GridLayoutItem", "spec": {"element": {"kind": "ElementReference", "name": "panel-3"}}}]}}}},
		{"kind": "RowsLayoutRow", "spec": {"title": "Shards", "collapse": true, "layout": {"kind": "TabsLayout", "spec": {"tabs": [
			{"kind": "TabsLayoutTab", "spec": {"title": "Notes", "layout": {"kind": "AutoGridLayout", "spec": {"items": [
				{"kind": "AutoGridLayoutItem", "spec": {"element": {"kind": "ElementReference", "name": "panel-9"}}}]}}}},
			{"kind": "TabsLayoutTab", "spec": {"title": "Per shard", "layout": {"kind": "GridLayout", "spec": {"items": [
				{"kind": "GridLayoutItem", "spec": {"element": {"kind": "ElementReference", "name": "panel-7"}}}]}}}}
		]}}}}
	]}}}}`

func TestV2Panels_FollowsTheLayoutThroughRowsAndTabs(t *testing.T) {
	var d v2Dashboard
	require.NoError(t, json.Unmarshal([]byte(v2Layout), &d))

	assert.Equal(t, []Panel{
		{ID: 1, Title: "Load", Type: "timeseries"},
		{ID: 3, Title: "Writes", Type: "stat"},
		{ID: 9, Title: "", Type: "text"},
		{ID: 7, Title: "Load per shard", Type: "timeseries"},
	}, d.panels())
}

func TestFindPanel_TakesTheFirstMatch(t *testing.T) {
	panels := []Panel{
		{ID: 2, Title: "Load", Type: "timeseries"},
		{ID: 4, Title: "LWT load", Type: "timeseries"},
		{ID: 5, Title: "Load per shard", Type: "timeseries"},
	}

	match, others, err := FindPanel(panels, "LOAD")

	require.NoError(t, err)
	assert.Equal(t, 2, match.ID)
	require.Len(t, others, 2)
	assert.Equal(t, 4, others[0].ID)
	assert.Equal(t, 5, others[1].ID)
}

func TestFindPanel_ListsTheTitlesOnAMiss(t *testing.T) {
	panels := []Panel{
		{ID: 1, Title: "", Type: "text"},
		{ID: 2, Title: "Load", Type: "timeseries"},
		{ID: 3, Title: "Reads", Type: "stat"},
	}

	_, _, err := FindPanel(panels, "memory")

	require.Error(t, err)
	assert.Equal(t, "no panel title contains \"memory\"; the panels are:\n  Load\n  Reads", err.Error())
}
