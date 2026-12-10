// Package grafana reads the Grafana dashboards of a test run and drives a
// local Grafana: it finds dashboards and panels by title and renders panels.
package grafana

import (
	"archive/tar"
	"compress/gzip"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"strings"
)

const (
	stackPrefix = "monitoring_data_stack_"
	stackSuffix = ".tar.gz"
)

// maxDashboardSize bounds a dashboard file read from an archive. Generated
// dashboards stay under a few MB.
var maxDashboardSize int64 = 64 << 20

// Panel is a panel of a dashboard. A row keeps its children in Panels while
// it is collapsed.
type Panel struct {
	ID     int     `json:"id"`
	Title  string  `json:"title"`
	Type   string  `json:"type"`
	Panels []Panel `json:"panels"`
}

// Dashboard is a dashboard that a local Grafana serves.
type Dashboard struct {
	UID    string
	Slug   string
	Title  string
	Panels []Panel
}

// IsStackArchive reports whether name is the monitoring stack archive of an
// SCT monitor-set.
func IsStackArchive(name string) bool {
	return strings.HasPrefix(name, stackPrefix) && strings.HasSuffix(name, stackSuffix)
}

// StackVersion returns the dashboard version in the name of a monitoring
// stack archive, monitoring_data_stack_<branch>_<version>.tar.gz.
func StackVersion(name string) (string, error) {
	if !IsStackArchive(name) || strings.ContainsAny(name, `/\`) {
		return "", fmt.Errorf("%q is not a monitoring stack archive", name)
	}
	rest := strings.TrimSuffix(strings.TrimPrefix(name, stackPrefix), stackSuffix)
	i := strings.LastIndexByte(rest, '_')
	if i <= 0 || i == len(rest)-1 {
		return "", fmt.Errorf("%q names no branch and version", name)
	}
	return rest[i+1:], nil
}

// ExtractDashboards reads the gzip tar stream of a monitoring stack archive
// and writes the dashboards of version, and the SCT add-on dashboards, flat
// into dest. It returns how many it wrote.
func ExtractDashboards(r io.Reader, version, dest string) (int, error) {
	gz, err := gzip.NewReader(r)
	if err != nil {
		return 0, fmt.Errorf("reading monitoring stack: %w", err)
	}
	defer func() { _ = gz.Close() }()

	verDir := "/grafana/build/ver_" + version
	written := 0
	tr := tar.NewReader(gz)
	for {
		hdr, err := tr.Next()
		if errors.Is(err, io.EOF) {
			return written, nil
		}
		if err != nil {
			return written, fmt.Errorf("reading monitoring stack: %w", err)
		}
		name := path.Clean("/" + hdr.Name)
		dir := path.Dir(name)
		if hdr.Typeflag != tar.TypeReg || path.Ext(name) != ".json" ||
			(!strings.HasSuffix(dir, verDir) && !strings.HasSuffix(dir, "/sct_monitoring_addons")) {
			continue
		}
		if hdr.Size > maxDashboardSize {
			continue
		}
		raw, err := io.ReadAll(io.LimitReader(tr, maxDashboardSize))
		if err != nil {
			return written, fmt.Errorf("reading %s: %w", hdr.Name, err)
		}
		dash, ok := dashboardJSON(raw)
		if !ok {
			continue
		}
		if err := writeDashboard(dest, path.Base(name), dash); err != nil {
			return written, err
		}
		written++
	}
}

// dashboardJSON returns the dashboard object in raw, unwrapping
// {"dashboard": {...}}, and false when raw holds no dashboard.
func dashboardJSON(raw []byte) ([]byte, bool) {
	var obj map[string]json.RawMessage
	if json.Unmarshal(raw, &obj) != nil {
		return nil, false
	}
	if inner, ok := obj["dashboard"]; ok {
		raw = inner
		obj = nil
		if json.Unmarshal(raw, &obj) != nil {
			return nil, false
		}
	}
	_, panels := obj["panels"]
	_, rows := obj["rows"]
	return raw, panels || rows
}

// writeDashboard writes data as dir/base, or as base with a -2, -3 suffix
// when a dashboard of that name is already there.
func writeDashboard(dir, base string, data []byte) error {
	if !filepath.IsLocal(base) || filepath.Base(base) != base {
		return fmt.Errorf("%q is not a single path element", base)
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return fmt.Errorf("creating dashboards directory: %w", err)
	}
	stem := strings.TrimSuffix(base, ".json")
	name := base
	for i := 2; ; i++ {
		f, err := os.OpenFile(filepath.Join(dir, name), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
		if errors.Is(err, os.ErrExist) {
			name = fmt.Sprintf("%s-%d.json", stem, i)
			continue
		}
		if err != nil {
			return fmt.Errorf("writing dashboard %s: %w", name, err)
		}
		if _, err := f.Write(data); err != nil {
			_ = f.Close()
			return fmt.Errorf("writing dashboard %s: %w", name, err)
		}
		return f.Close()
	}
}

// FindPanel returns the first panel, depth first, whose title holds title in
// any case, and every other panel that matches. Rows never match.
func FindPanel(panels []Panel, title string) (Panel, []Panel, error) {
	want := strings.ToLower(title)
	var matches []Panel
	var titles []string
	var walk func([]Panel)
	walk = func(ps []Panel) {
		for _, p := range ps {
			if p.Type != "row" {
				titles = append(titles, p.Title)
				if strings.Contains(strings.ToLower(p.Title), want) {
					matches = append(matches, p)
				}
			}
			walk(p.Panels)
		}
	}
	walk(panels)
	if len(matches) == 0 {
		return Panel{}, nil, fmt.Errorf("no panel title contains %q; the panels are:\n  %s",
			title, strings.Join(titles, "\n  "))
	}
	return matches[0], matches[1:], nil
}
