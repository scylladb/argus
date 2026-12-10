package grafana

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func serve(t *testing.T, h http.HandlerFunc) *Client {
	t.Helper()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	c := NewClient(srv.URL)
	c.renderWait = 3 * time.Second
	c.renderPoll = 10 * time.Millisecond
	return c
}

func TestFindDashboard_TakesTheFirstTitleThatHoldsTheString(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/search":
			assert.Equal(t, "detailed", r.URL.Query().Get("query"))
			assert.Equal(t, "dash-db", r.URL.Query().Get("type"))
			_, _ = io.WriteString(w, `[{"uid": "a", "title": "Advanced"}, {"uid": "d1", "title": "Detailed"}, {"uid": "d2", "title": "Detailed 2"}]`)
		case "/api/dashboards/uid/d1":
			_, _ = io.WriteString(w, `{"dashboard": {"uid": "d1", "title": "Detailed",
				"panels": [{"id": 2, "title": "Load", "type": "timeseries"}]},
				"meta": {"slug": "detailed"}}`)
		default:
			http.NotFound(w, r)
		}
	})

	dash, err := c.FindDashboard(context.Background(), "detailed")

	require.NoError(t, err)
	assert.Equal(t, Dashboard{UID: "d1", Slug: "detailed", Title: "Detailed",
		Panels: []Panel{{ID: 2, Title: "Load", Type: "timeseries"}}}, dash)
}

func TestFindDashboard_NamesTheTitleOnAMiss(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, _ *http.Request) {
		_, _ = io.WriteString(w, `[{"uid": "a", "title": "Advanced"}]`)
	})

	_, err := c.FindDashboard(context.Background(), "Detailed")

	require.Error(t, err)
	assert.Contains(t, err.Error(), `"Detailed"`)
}

func TestPutAdhoc_SendsTheQueryAsAJSONString(t *testing.T) {
	query := `sum(rate(scylla_transport_requests_served{cluster="c1"}[1m])) by (instance)`
	var body struct {
		Dashboard struct {
			UID    string `json:"uid"`
			Panels []struct {
				ID      int    `json:"id"`
				Type    string `json:"type"`
				Title   string `json:"title"`
				Targets []struct {
					Expr         string `json:"expr"`
					LegendFormat string `json:"legendFormat"`
				} `json:"targets"`
				FieldConfig struct {
					Defaults struct {
						Unit string `json:"unit"`
					} `json:"defaults"`
				} `json:"fieldConfig"`
			} `json:"panels"`
		} `json:"dashboard"`
		Overwrite bool `json:"overwrite"`
	}
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		assert.Equal(t, http.MethodPost, r.Method)
		assert.Equal(t, "/api/dashboards/db", r.URL.Path)
		assert.NoError(t, json.NewDecoder(r.Body).Decode(&body))
		_, _ = io.WriteString(w, `{"uid": "`+body.Dashboard.UID+`", "slug": "argus-adhoc", "status": "success"}`)
	})

	dash, err := c.PutAdhoc(context.Background(), AdhocPanel{Query: query, Title: "Requests", Unit: "ops", Legend: "{{instance}}"})

	require.NoError(t, err)
	assert.True(t, strings.HasPrefix(dash.UID, AdhocUIDPrefix), dash.UID)
	assert.Equal(t, body.Dashboard.UID, dash.UID)
	assert.Equal(t, "argus-adhoc", dash.Slug)
	require.Len(t, dash.Panels, 1)
	assert.Equal(t, 1, dash.Panels[0].ID)
	assert.True(t, body.Overwrite)
	require.Len(t, body.Dashboard.Panels, 1)
	p := body.Dashboard.Panels[0]
	assert.Equal(t, "timeseries", p.Type)
	assert.Equal(t, "Requests", p.Title)
	assert.Equal(t, "ops", p.FieldConfig.Defaults.Unit)
	require.Len(t, p.Targets, 1)
	assert.Equal(t, query, p.Targets[0].Expr)
	assert.Equal(t, "{{instance}}", p.Targets[0].LegendFormat)
}

func TestPutAdhoc_GivesEachGraphItsOwnDashboard(t *testing.T) {
	var uids []string
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			Dashboard struct {
				UID string `json:"uid"`
			} `json:"dashboard"`
		}
		assert.NoError(t, json.NewDecoder(r.Body).Decode(&body))
		uids = append(uids, body.Dashboard.UID)
		_, _ = io.WriteString(w, `{"uid": "`+body.Dashboard.UID+`", "slug": "s"}`)
	})

	for range 2 {
		_, err := c.PutAdhoc(context.Background(), AdhocPanel{Query: "up"})
		require.NoError(t, err)
	}

	require.Len(t, uids, 2)
	assert.NotEqual(t, uids[0], uids[1])
	assert.LessOrEqual(t, len(uids[0]), 40)
}

func TestRenderURL_CarriesEveryParameter(t *testing.T) {
	from := time.Date(2026, 5, 28, 13, 0, 0, 0, time.UTC)
	to := from.Add(time.Hour)

	raw := renderURL("http://localhost:3000", RenderRequest{
		UID: "d1", Slug: "detailed", PanelID: 2, From: from, To: to, Width: 1600, Height: 600,
		Vars: map[string]string{"node": "10.0.0.1:9180", "cluster": "c1"},
	})

	u, err := url.Parse(raw)
	require.NoError(t, err)
	assert.Equal(t, "/render/d-solo/d1/detailed", u.Path)
	q := u.Query()
	assert.Equal(t, "2", q.Get("panelId"))
	assert.Equal(t, "1779973200000", q.Get("from"))
	assert.Equal(t, "1779976800000", q.Get("to"))
	assert.Equal(t, "1600", q.Get("width"))
	assert.Equal(t, "600", q.Get("height"))
	assert.Equal(t, "UTC", q.Get("tz"))
	assert.Equal(t, "c1", q.Get("var-cluster"))
	assert.Equal(t, "10.0.0.1:9180", q.Get("var-node"))
}

func TestRender_RetriesWhileTheRendererStarts(t *testing.T) {
	calls := 0
	c := serve(t, func(w http.ResponseWriter, _ *http.Request) {
		calls++
		if calls < 3 {
			http.Error(w, "renderer unavailable", http.StatusBadGateway)
			return
		}
		w.Header().Set("Content-Type", "image/png")
		_, _ = io.WriteString(w, "PNG")
	})

	png, err := c.Render(context.Background(), RenderRequest{UID: "d1", Slug: "s", PanelID: 1})

	require.NoError(t, err)
	assert.Equal(t, []byte("PNG"), png)
	assert.Equal(t, 3, calls)
}

func TestRender_FailsWithTheBodyWhenTheRendererStaysDown(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, _ *http.Request) {
		http.Error(w, "renderer unavailable", http.StatusBadGateway)
	})
	c.renderWait = 50 * time.Millisecond

	_, err := c.Render(context.Background(), RenderRequest{UID: "d1", Slug: "s", PanelID: 1})

	require.Error(t, err)
	assert.Contains(t, err.Error(), "502")
	assert.Contains(t, err.Error(), "renderer unavailable")
}

func TestRender_RefusesAnAnswerThatIsNoImage(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/html")
		_, _ = io.WriteString(w, "<html>login</html>")
	})

	_, err := c.Render(context.Background(), RenderRequest{UID: "d1", Slug: "s", PanelID: 1})

	require.Error(t, err)
	assert.Contains(t, err.Error(), "text/html")
}

func TestHealth_ReportsAFailedCheck(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, _ *http.Request) {
		http.Error(w, "starting", http.StatusServiceUnavailable)
	})

	assert.Error(t, c.Health(context.Background()))
}
