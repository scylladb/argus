package grafana

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net/http"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"time"
)

// AdhocUIDPrefix starts the uid of each one-panel dashboard that PutAdhoc
// writes.
const AdhocUIDPrefix = "argus-adhoc-"

// Client talks to a local Grafana that grants anonymous Admin access.
type Client struct {
	base       string
	http       *http.Client
	renderWait time.Duration
	renderPoll time.Duration
}

// NewClient returns a client of the Grafana at base, e.g. http://localhost:3000.
func NewClient(base string) *Client {
	return &Client{
		base:       strings.TrimRight(base, "/"),
		http:       &http.Client{Timeout: 2 * time.Minute},
		renderWait: time.Minute,
		renderPoll: 2 * time.Second,
	}
}

// AdhocPanel is a timeseries panel on one PromQL expression.
type AdhocPanel struct {
	Query  string
	Title  string
	Unit   string
	Legend string
}

// RenderRequest names a panel and the picture of it to render.
type RenderRequest struct {
	UID, Slug     string
	PanelID       int
	From, To      time.Time
	Width, Height int
	Vars          map[string]string
}

// Health returns nil once Grafana answers its health check.
func (c *Client) Health(ctx context.Context) error {
	return c.getJSON(ctx, "/api/health", nil)
}

// FindDashboard returns the first dashboard whose title holds title in any
// case, with its panels.
func (c *Client) FindDashboard(ctx context.Context, title string) (Dashboard, error) {
	var hits []struct {
		UID   string `json:"uid"`
		Title string `json:"title"`
	}
	q := url.Values{"type": {"dash-db"}, "query": {title}}
	if err := c.getJSON(ctx, "/api/search?"+q.Encode(), &hits); err != nil {
		return Dashboard{}, fmt.Errorf("searching dashboards: %w", err)
	}
	want := strings.ToLower(title)
	for _, hit := range hits {
		if !strings.Contains(strings.ToLower(hit.Title), want) {
			continue
		}
		var full struct {
			Dashboard struct {
				UID    string  `json:"uid"`
				Title  string  `json:"title"`
				Panels []Panel `json:"panels"`
			} `json:"dashboard"`
			Meta struct {
				Slug string `json:"slug"`
			} `json:"meta"`
		}
		if err := c.getJSON(ctx, "/api/dashboards/uid/"+url.PathEscape(hit.UID), &full); err != nil {
			return Dashboard{}, fmt.Errorf("reading dashboard %q: %w", hit.Title, err)
		}
		return Dashboard{
			UID:    full.Dashboard.UID,
			Slug:   full.Meta.Slug,
			Title:  full.Dashboard.Title,
			Panels: full.Dashboard.Panels,
		}, nil
	}
	return Dashboard{}, fmt.Errorf("no dashboard title contains %q", title)
}

// PutAdhoc writes a new one-panel dashboard of p and returns it. Its panel has
// the id 1.
func (c *Client) PutAdhoc(ctx context.Context, p AdhocPanel) (Dashboard, error) {
	type target struct {
		RefID        string `json:"refId"`
		Expr         string `json:"expr"`
		LegendFormat string `json:"legendFormat"`
	}
	type ref struct {
		Type string `json:"type"`
		UID  string `json:"uid"`
	}
	panel := map[string]any{
		"id":         1,
		"type":       "timeseries",
		"title":      p.Title,
		"datasource": ref{Type: "prometheus", UID: "prometheus"},
		"targets":    []target{{RefID: "A", Expr: p.Query, LegendFormat: p.Legend}},
		"fieldConfig": map[string]any{
			"defaults":  map[string]any{"unit": p.Unit},
			"overrides": []any{},
		},
		"gridPos": map[string]int{"x": 0, "y": 0, "w": 24, "h": 8},
	}
	body, err := json.Marshal(map[string]any{
		"dashboard": map[string]any{
			"uid":           AdhocUIDPrefix + strings.ToLower(rand.Text()[:12]),
			"title":         "argus adhoc",
			"schemaVersion": 39,
			"panels":        []any{panel},
		},
		"overwrite": true,
	})
	if err != nil {
		return Dashboard{}, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.base+"/api/dashboards/db", bytes.NewReader(body))
	if err != nil {
		return Dashboard{}, err
	}
	req.Header.Set("Content-Type", "application/json")
	var saved struct {
		UID  string `json:"uid"`
		Slug string `json:"slug"`
	}
	if err := c.doJSON(req, &saved); err != nil {
		return Dashboard{}, fmt.Errorf("saving the graph dashboard: %w", err)
	}
	return Dashboard{
		UID:    saved.UID,
		Slug:   saved.Slug,
		Title:  "argus adhoc",
		Panels: []Panel{{ID: 1, Title: p.Title, Type: "timeseries"}},
	}, nil
}

// Render returns the PNG of one panel. It retries while the renderer answers
// with a server error, which it does until it has started.
func (c *Client) Render(ctx context.Context, r RenderRequest) ([]byte, error) {
	deadline := time.Now().Add(c.renderWait)
	for {
		png, retry, err := c.renderOnce(ctx, r)
		if err == nil || !retry || time.Now().After(deadline) {
			return png, err
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(c.renderPoll):
		}
	}
}

func (c *Client) renderOnce(ctx context.Context, r RenderRequest) ([]byte, bool, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, renderURL(c.base, r), nil)
	if err != nil {
		return nil, false, err
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return nil, false, fmt.Errorf("rendering panel %d: %w", r.PanelID, err)
	}
	defer func() { _ = resp.Body.Close() }()
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, false, fmt.Errorf("rendering panel %d: %w", r.PanelID, err)
	}
	if resp.StatusCode != http.StatusOK {
		return nil, resp.StatusCode >= 500, fmt.Errorf("rendering panel %d: grafana answered %d: %s",
			r.PanelID, resp.StatusCode, snippet(body))
	}
	if ct, _, _ := mime.ParseMediaType(resp.Header.Get("Content-Type")); ct != "image/png" {
		return nil, false, fmt.Errorf("rendering panel %d: grafana answered %s, not image/png: %s",
			r.PanelID, ct, snippet(body))
	}
	return body, false, nil
}

// renderURL returns the d-solo render URL of r on the Grafana at base.
func renderURL(base string, r RenderRequest) string {
	q := url.Values{}
	q.Set("orgId", "1")
	q.Set("panelId", strconv.Itoa(r.PanelID))
	q.Set("from", strconv.FormatInt(r.From.UnixMilli(), 10))
	q.Set("to", strconv.FormatInt(r.To.UnixMilli(), 10))
	q.Set("width", strconv.Itoa(r.Width))
	q.Set("height", strconv.Itoa(r.Height))
	q.Set("tz", "UTC")
	q.Set("timeout", "60")
	names := make([]string, 0, len(r.Vars))
	for name := range r.Vars {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		q.Set("var-"+name, r.Vars[name])
	}
	return fmt.Sprintf("%s/render/d-solo/%s/%s?%s", base, url.PathEscape(r.UID), url.PathEscape(r.Slug), q.Encode())
}

func (c *Client) getJSON(ctx context.Context, path string, out any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.base+path, nil)
	if err != nil {
		return err
	}
	return c.doJSON(req, out)
}

func (c *Client) doJSON(req *http.Request, out any) error {
	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer func() { _ = resp.Body.Close() }()
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return err
	}
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("grafana answered %d: %s", resp.StatusCode, snippet(body))
	}
	if out == nil {
		return nil
	}
	if err := json.Unmarshal(body, out); err != nil {
		return errors.Join(fmt.Errorf("decoding the answer of %s", req.URL.Path), err)
	}
	return nil
}

func snippet(body []byte) string {
	const limit = 512
	if len(body) > limit {
		body = body[:limit]
	}
	return strings.TrimSpace(string(body))
}
