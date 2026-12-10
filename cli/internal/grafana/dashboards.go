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

// Panel is a panel of a dashboard.
type Panel struct {
	ID    int
	Title string
	Type  string
}

// Dashboard is a dashboard that a local Grafana serves, with its panels in
// layout order.
type Dashboard struct {
	UID    string
	Slug   string
	Title  string
	Panels []Panel
}

// v2Dashboard is a dashboard in the dashboard.grafana.app/v2 shape, the one
// Grafana serves every dashboard in, whatever shape its file has.
type v2Dashboard struct {
	Spec struct {
		Title    string               `json:"title"`
		Elements map[string]v2Element `json:"elements"`
		Layout   v2Node               `json:"layout"`
	} `json:"spec"`
}

type v2Element struct {
	Kind string `json:"kind"`
	Spec struct {
		ID        int    `json:"id"`
		Title     string `json:"title"`
		VizConfig struct {
			Group string `json:"group"`
		} `json:"vizConfig"`
	} `json:"spec"`
}

// v2Node is a layout, a row, a tab or a layout item.
type v2Node struct {
	Spec struct {
		Rows    []v2Node `json:"rows"`
		Tabs    []v2Node `json:"tabs"`
		Items   []v2Node `json:"items"`
		Layout  *v2Node  `json:"layout"`
		Element *struct {
			Name string `json:"name"`
		} `json:"element"`
	} `json:"spec"`
}

// panels returns the panels that the layout places, in layout order: rows
// and tabs in turn, collapsed ones included.
func (d v2Dashboard) panels() []Panel {
	var panels []Panel
	seen := map[string]bool{}
	var walk func(n v2Node)
	walk = func(n v2Node) {
		if ref := n.Spec.Element; ref != nil && !seen[ref.Name] {
			seen[ref.Name] = true
			if e, ok := d.Spec.Elements[ref.Name]; ok {
				typ := e.Spec.VizConfig.Group
				if typ == "" {
					typ = e.Kind
				}
				panels = append(panels, Panel{ID: e.Spec.ID, Title: e.Spec.Title, Type: typ})
			}
		}
		if n.Spec.Layout != nil {
			walk(*n.Spec.Layout)
		}
		for _, list := range [][]v2Node{n.Spec.Rows, n.Spec.Tabs, n.Spec.Items} {
			for _, child := range list {
				walk(child)
			}
		}
	}
	walk(d.Spec.Layout)
	return panels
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

// Extracted counts the dashboards that ExtractDashboards wrote.
type Extracted struct {
	Versioned int // from grafana/build/ver_<version>
	Addons    int // from sct_monitoring_addons
}

// ExtractDashboards reads the gzip tar stream of a monitoring stack archive
// and writes the dashboards of version, and the SCT add-on dashboards, flat
// into dest.
func ExtractDashboards(r io.Reader, version, dest string) (Extracted, error) {
	var n Extracted
	gz, err := gzip.NewReader(r)
	if err != nil {
		return n, fmt.Errorf("reading monitoring stack: %w", err)
	}
	defer func() { _ = gz.Close() }()

	verDir := "/grafana/build/ver_" + version
	tr := tar.NewReader(gz)
	for {
		hdr, err := tr.Next()
		if errors.Is(err, io.EOF) {
			return n, nil
		}
		if err != nil {
			return n, fmt.Errorf("reading monitoring stack: %w", err)
		}
		name := path.Clean("/" + hdr.Name)
		dir := path.Dir(name)
		versioned := strings.HasSuffix(dir, verDir)
		if hdr.Typeflag != tar.TypeReg || path.Ext(name) != ".json" ||
			(!versioned && !strings.HasSuffix(dir, "/sct_monitoring_addons")) {
			continue
		}
		if hdr.Size > maxDashboardSize {
			continue
		}
		raw, err := io.ReadAll(io.LimitReader(tr, maxDashboardSize))
		if err != nil {
			return n, fmt.Errorf("reading %s: %w", hdr.Name, err)
		}
		dash, ok := dashboardJSON(raw)
		if !ok {
			continue
		}
		if err := writeDashboard(dest, path.Base(name), dash); err != nil {
			return n, err
		}
		if versioned {
			n.Versioned++
		} else {
			n.Addons++
		}
	}
}

// dashboardJSON returns the dashboard object in raw, unwrapping
// {"dashboard": {...}}, and false when raw holds no dashboard. A dashboard
// has panels or rows, or is a dashboard.grafana.app resource with elements.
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
	return raw, panels || rows || isResource(obj)
}

// isResource reports whether obj is a dashboard.grafana.app/v2 dashboard,
// the shape scylla-monitoring generates for Grafana 13.
func isResource(obj map[string]json.RawMessage) bool {
	var apiVersion string
	if json.Unmarshal(obj["apiVersion"], &apiVersion) != nil ||
		!strings.HasPrefix(apiVersion, "dashboard.grafana.app/") {
		return false
	}
	var spec map[string]json.RawMessage
	if json.Unmarshal(obj["spec"], &spec) != nil {
		return false
	}
	_, elements := spec["elements"]
	return elements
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

// FindPanel returns the first panel whose title holds title in any case, and
// every other panel that matches.
func FindPanel(panels []Panel, title string) (Panel, []Panel, error) {
	want := strings.ToLower(title)
	var matches []Panel
	var titles []string
	for _, p := range panels {
		if p.Title == "" {
			continue
		}
		titles = append(titles, p.Title)
		if strings.Contains(strings.ToLower(p.Title), want) {
			matches = append(matches, p)
		}
	}
	if len(matches) == 0 {
		return Panel{}, nil, fmt.Errorf("no panel title contains %q; the panels are:\n  %s",
			title, strings.Join(titles, "\n  "))
	}
	return matches[0], matches[1:], nil
}
