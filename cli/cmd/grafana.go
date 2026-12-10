package cmd

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/gosimple/slug"
	"github.com/scylladb/argus/cli/internal/grafana"
	"github.com/scylladb/argus/cli/internal/models"
	"github.com/spf13/cobra"
)

const (
	grafanaImage          = "docker.io/grafana/grafana:latest"
	grafanaRendererImage  = "docker.io/grafana/grafana-image-renderer:latest"
	grafanaPrefix         = "argus-grafana-"
	grafanaRendererPrefix = "argus-grender-"
	grafanaReadyTimeout   = 2 * time.Minute
)

const grafanaDatasource = `apiVersion: 1
datasources:
  - name: prometheus
    uid: prometheus
    type: prometheus
    access: proxy
    url: http://prometheus:9090
    isDefault: true
    editable: false
`

const grafanaDashboardProvider = `apiVersion: 1
providers:
  - name: argus
    type: file
    disableDeletion: true
    options:
      path: /var/lib/grafana/dashboards
`

var grafanaCmd = &cobra.Command{
	Use:   "grafana",
	Short: "Run Grafana on a test run's metrics and render its panels",
	Long: `Start Grafana and the Grafana image renderer next to the Prometheus
container of a test run, with the dashboards the run used. The dashboards
come from the monitoring stack in the run's monitor-set, which SCT runs
upload. Render one panel of them, or a PromQL expression, as a PNG.

The Grafana containers live as long as the run's Prometheus container:
argus prometheus stop removes them too. The first start pulls the renderer
image, about 1 GB.`,
}

var grafanaStartCmd = &cobra.Command{
	Use:   "start",
	Short: "Start Grafana on a test run's metrics",
	RunE: func(cmd *cobra.Command, _ []string) error {
		cmd.SilenceUsage = true
		runID, err := resolveRunRef(cmd)
		if err != nil {
			return err
		}
		port, err := startGrafana(cmd, runID)
		if err != nil {
			return err
		}
		_, _ = fmt.Fprintf(cmd.OutOrStdout(), "Grafana running at http://localhost:%s\n", port)
		return nil
	},
}

var grafanaStopCmd = &cobra.Command{
	Use:   "stop",
	Short: "Stop Grafana and keep the run's Prometheus",
	RunE: func(cmd *cobra.Command, _ []string) error {
		cmd.SilenceUsage = true
		ctx := cmd.Context()
		engine, err := containerEngine()
		if err != nil {
			return err
		}
		all, _ := cmd.Flags().GetBool("all")
		if all {
			removeAllGrafanaContainers(ctx, engine)
			_, _ = fmt.Fprintln(cmd.OutOrStdout(), "All argus grafana containers stopped and removed.")
			return nil
		}
		if !runRefGiven(cmd) {
			return errors.New("either --run-id, --build-id with --build-number, or --all is required")
		}
		runID, err := resolveRunRef(cmd)
		if err != nil {
			return err
		}
		short := promShort(runID)
		removeGrafanaContainers(ctx, engine, short)
		_, _ = fmt.Fprintf(cmd.OutOrStdout(), "Stopped and removed %s and %s\n", grafanaPrefix+short, grafanaRendererPrefix+short)
		return nil
	},
}

var grafanaScreenshotCmd = &cobra.Command{
	Use:   "screenshot",
	Short: "Render one dashboard panel of a test run as a PNG",
	Long: `Render one panel of the run's dashboards as a PNG. The dashboard is the one
titled --dashboard, or else the first whose title contains it, in any case.
The panel is the first in the dashboard's layout whose title contains
--panel, in any case. Panels inside collapsed rows and tabs count. The other
dashboards and panels that match are listed on stderr. The time range is
the run's, unless --from or --to is given.`,
	RunE: func(cmd *cobra.Command, _ []string) error {
		cmd.SilenceUsage = true
		ctx := cmd.Context()
		runID, err := resolveRunRef(cmd)
		if err != nil {
			return err
		}
		vars, err := parseGrafanaVars(cmd)
		if err != nil {
			return err
		}
		port, err := startGrafana(cmd, runID)
		if err != nil {
			return err
		}
		if n, err := countDashboards(runID); err != nil {
			return err
		} else if n == 0 {
			return fmt.Errorf("the monitor-set of run %s holds no Grafana dashboards; argus grafana graph renders a PromQL expression", runID)
		}

		dashTitle, _ := cmd.Flags().GetString("dashboard")
		panelTitle, _ := cmd.Flags().GetString("panel")
		client := grafana.NewClient("http://localhost:" + port)
		dash, otherDashes, err := client.FindDashboard(ctx, dashTitle)
		if err != nil {
			return err
		}
		for _, title := range otherDashes {
			_, _ = fmt.Fprintf(cmd.ErrOrStderr(), "also matches dashboard: %s\n", title)
		}
		panel, others, err := grafana.FindPanel(dash.Panels, panelTitle)
		if err != nil {
			return fmt.Errorf("dashboard %q: %w", dash.Title, err)
		}
		for _, p := range others {
			_, _ = fmt.Fprintf(cmd.ErrOrStderr(), "also matches: %d %s\n", p.ID, p.Title)
		}
		return renderGrafanaPanel(cmd, client, runID, dash, panel, vars, dash.UID)
	},
}

var grafanaGraphCmd = &cobra.Command{
	Use:   "graph",
	Short: "Render a PromQL expression on a test run's metrics as a PNG",
	RunE: func(cmd *cobra.Command, _ []string) error {
		cmd.SilenceUsage = true
		ctx := cmd.Context()
		runID, err := resolveRunRef(cmd)
		if err != nil {
			return err
		}
		port, err := startGrafana(cmd, runID)
		if err != nil {
			return err
		}
		query, _ := cmd.Flags().GetString("query")
		title, _ := cmd.Flags().GetString("title")
		if title == "" {
			title = query
		}
		unit, _ := cmd.Flags().GetString("unit")
		legend, _ := cmd.Flags().GetString("legend")
		client := grafana.NewClient("http://localhost:" + port)
		dash, err := client.PutAdhoc(ctx, grafana.AdhocPanel{Query: query, Title: title, Unit: unit, Legend: legend})
		if err != nil {
			return err
		}
		defer func() {
			if err := client.DeleteDashboard(context.WithoutCancel(ctx), dash.UID); err != nil {
				_, _ = fmt.Fprintf(cmd.ErrOrStderr(), "warning: %v\n", err)
			}
		}()
		return renderGrafanaPanel(cmd, client, runID, dash, dash.Panels[0], nil, strings.Join([]string{query, unit, legend}, "\x00"))
	},
}

// renderGrafanaPanel renders panel over the time range of the flags or of the
// run, writes it to --output or to a name from grafanaImageName, and prints
// what it wrote. source names what the panel shows apart from its id.
func renderGrafanaPanel(cmd *cobra.Command, client *grafana.Client, runID string,
	dash grafana.Dashboard, panel grafana.Panel, vars map[string]string, source string,
) error {
	ctx := cmd.Context()
	from, to, err := grafanaWindow(cmd, runID)
	if err != nil {
		return err
	}
	width, _ := cmd.Flags().GetInt("width")
	height, _ := cmd.Flags().GetInt("height")
	png, err := client.Render(ctx, grafana.RenderRequest{
		UID: dash.UID, Slug: dash.Slug, PanelID: panel.ID,
		From: from, To: to, Width: width, Height: height, Vars: vars,
	})
	if err != nil {
		return err
	}
	path, _ := cmd.Flags().GetString("output")
	if path == "" {
		path = grafanaImageName(runID, panel.Title, source, strconv.Itoa(panel.ID),
			strconv.FormatInt(from.Unix(), 10), strconv.FormatInt(to.Unix(), 10),
			strconv.Itoa(width), strconv.Itoa(height), grafanaVarsKey(vars))
	}
	if path, err = filepath.Abs(path); err != nil {
		return fmt.Errorf("writing the panel image: %w", err)
	}
	if err := os.WriteFile(path, png, 0o644); err != nil {
		return fmt.Errorf("writing the panel image: %w", err)
	}
	return OutputterFrom(ctx).Write(models.NewKVTabular(models.GrafanaImage{
		Path:      path,
		RunID:     runID,
		Dashboard: dash.Title,
		Panel:     panel.Title,
		PanelID:   panel.ID,
		From:      from.UTC().Format(time.RFC3339),
		To:        to.UTC().Format(time.RFC3339),
	}))
}

// grafanaImageName returns the default file name of a panel image, in the
// current directory: the run, the start of the panel title, and a hash of
// parts, so a different window, size or variable writes a different file.
func grafanaImageName(runID, title string, parts ...string) string {
	h := sha256.New()
	for _, p := range parts {
		_, _ = io.WriteString(h, p)
		_, _ = h.Write([]byte{0})
	}
	name := slug.Make(title)
	if len(name) > 40 {
		name = strings.TrimRight(name[:40], "-")
	}
	return fmt.Sprintf("grafana-%s-%s-%x.png", promShort(runID), name, h.Sum(nil)[:3])
}

// grafanaVarsKey returns vars as name=value lines in name order.
func grafanaVarsKey(vars map[string]string) string {
	lines := make([]string, 0, len(vars))
	for name, value := range vars {
		lines = append(lines, name+"="+value)
	}
	slices.Sort(lines)
	return strings.Join(lines, "\n")
}

// grafanaWindow returns the time range of --from and --to, and takes what
// they leave out from the run.
func grafanaWindow(cmd *cobra.Command, runID string) (time.Time, time.Time, error) {
	fromFlag, _ := cmd.Flags().GetString("from")
	toFlag, _ := cmd.Flags().GetString("to")
	var from, to time.Time
	var err error
	if fromFlag != "" {
		if from, err = grafanaTimeFlag(fromFlag); err != nil {
			return from, to, fmt.Errorf("--from: %w", err)
		}
	}
	if toFlag != "" {
		if to, err = grafanaTimeFlag(toFlag); err != nil {
			return from, to, fmt.Errorf("--to: %w", err)
		}
	}
	if fromFlag == "" || toFlag == "" {
		ctx := cmd.Context()
		run, err := fetchRun(ctx, APIClientFrom(ctx), runID)
		if err != nil {
			return from, to, fmt.Errorf("reading the run's time range: %w", err)
		}
		w, ok := run.(interface {
			Window(time.Time) (time.Time, time.Time, error)
		})
		if !ok {
			return from, to, fmt.Errorf("run %s has no time range; give --from and --to", runID)
		}
		runFrom, runTo, err := w.Window(time.Now())
		if err != nil {
			return from, to, fmt.Errorf("%w; give --from and --to", err)
		}
		if fromFlag == "" {
			from = runFrom
		}
		if toFlag == "" {
			to = runTo
		}
	}
	if !from.Before(to) {
		return from, to, fmt.Errorf("the time range %s to %s is empty", from.Format(time.RFC3339), to.Format(time.RFC3339))
	}
	return from, to, nil
}

// grafanaTimeFlag reads a time in a format that parseTimeFlag accepts.
func grafanaTimeFlag(s string) (time.Time, error) {
	secs, err := parseTimeFlag(s)
	if err != nil {
		return time.Time{}, err
	}
	n, err := strconv.ParseInt(secs, 10, 64)
	if err != nil {
		return time.Time{}, err
	}
	return time.Unix(n, 0).UTC(), nil
}

// parseGrafanaVars reads the --var name=value flags.
func parseGrafanaVars(cmd *cobra.Command) (map[string]string, error) {
	raw, _ := cmd.Flags().GetStringArray("var")
	vars := make(map[string]string, len(raw))
	for _, kv := range raw {
		name, value, ok := strings.Cut(kv, "=")
		if !ok || name == "" {
			return nil, fmt.Errorf("--var %q: want name=value", kv)
		}
		vars[name] = value
	}
	return vars, nil
}

// grafanaDashboardsDir is the directory of a run's dashboards.
func grafanaDashboardsDir(runDir string) string {
	return filepath.Join(runDir, "grafana", "dashboards")
}

func grafanaProvisioningDir(runDir string) string {
	return filepath.Join(runDir, "grafana", "provisioning")
}

// extractRunDashboards writes the dashboards of the first monitoring stack
// archive under extracted into dest. It creates dest even when there is no
// such archive, and warns on w when it cannot read one.
func extractRunDashboards(w io.Writer, extracted, dest string) {
	if err := os.MkdirAll(dest, 0o755); err != nil {
		_, _ = fmt.Fprintf(w, "warning: could not create the dashboards directory: %v\n", err)
		return
	}
	var stack string
	_ = filepath.WalkDir(extracted, func(path string, d os.DirEntry, err error) error {
		if err == nil && !d.IsDir() && grafana.IsStackArchive(d.Name()) {
			stack = path
			return filepath.SkipAll
		}
		return nil
	})
	if stack == "" {
		return
	}
	version, err := grafana.StackVersion(filepath.Base(stack))
	if err != nil {
		_, _ = fmt.Fprintf(w, "warning: no Grafana dashboards: %v\n", err)
		return
	}
	f, err := os.Open(stack)
	if err != nil {
		_, _ = fmt.Fprintf(w, "warning: no Grafana dashboards: %v\n", err)
		return
	}
	defer func() { _ = f.Close() }()
	n, err := grafana.ExtractDashboards(f, version, dest)
	if err != nil {
		_, _ = fmt.Fprintf(w, "warning: some Grafana dashboards are missing: %v\n", err)
	} else if n.Versioned == 0 {
		_, _ = fmt.Fprintf(w, "warning: %s holds no Grafana dashboards of version %s\n", filepath.Base(stack), version)
	}
}

// countDashboards returns how many dashboards the run's data directory holds.
func countDashboards(runID string) (int, error) {
	runDir, err := promRunDir(promDataRoot(), runID)
	if err != nil {
		return 0, err
	}
	entries, err := os.ReadDir(grafanaDashboardsDir(runDir))
	if err != nil {
		return 0, fmt.Errorf("reading the run's dashboards: %w", err)
	}
	return len(entries), nil
}

// writeGrafanaProvisioning writes the datasource and the dashboard provider
// of the run's Grafana.
func writeGrafanaProvisioning(runDir string) error {
	prov := grafanaProvisioningDir(runDir)
	files := map[string]string{
		filepath.Join(prov, "datasources", "prometheus.yaml"): grafanaDatasource,
		filepath.Join(prov, "dashboards", "argus.yaml"):       grafanaDashboardProvider,
	}
	for path, data := range files {
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			return fmt.Errorf("writing grafana provisioning: %w", err)
		}
		if err := os.WriteFile(path, []byte(data), 0o644); err != nil {
			return fmt.Errorf("writing grafana provisioning: %w", err)
		}
	}
	return nil
}

// grafanaRunArgs returns the run arguments of the run's Grafana: on the run
// network, with read-only provisioning and dashboards, published on loopback.
// token authenticates Grafana and the renderer to each other.
func grafanaRunArgs(name, network, renderer, token, runDir string) []string {
	prov := grafanaProvisioningDir(runDir)
	return []string{
		"run", "-d", "--name", name, "--network", network,
		"-e", "GF_AUTH_ANONYMOUS_ENABLED=true",
		"-e", "GF_AUTH_ANONYMOUS_ORG_ROLE=Editor",
		"-e", "GF_AUTH_DISABLE_LOGIN_FORM=true",
		"-e", "GF_ANALYTICS_REPORTING_ENABLED=false",
		"-e", "GF_ANALYTICS_CHECK_FOR_UPDATES=false",
		"-e", "GF_RENDERING_SERVER_URL=http://" + renderer + ":8081/render",
		"-e", "GF_RENDERING_CALLBACK_URL=http://" + name + ":3000/",
		"-e", "GF_RENDERING_RENDERER_TOKEN=" + token,
		"-v", filepath.Join(prov, "datasources") + ":/etc/grafana/provisioning/datasources:ro,z",
		"-v", filepath.Join(prov, "dashboards") + ":/etc/grafana/provisioning/dashboards:ro,z",
		"-v", grafanaDashboardsDir(runDir) + ":/var/lib/grafana/dashboards:ro,z",
		"-p", "127.0.0.1::3000",
		grafanaImage,
	}
}

// rendererRunArgs returns the run arguments of the run's image renderer, which
// only Grafana reaches, with the token Grafana presents.
func rendererRunArgs(name, network, token string) []string {
	return []string{"run", "-d", "--name", name, "--network", network, "-e", "AUTH_TOKEN=" + token, grafanaRendererImage}
}

// startGrafana starts the run's Prometheus, Grafana and renderer, unless they
// run already, and returns the host port of Grafana once it is ready. It
// holds the run's start lock throughout, so concurrent starts of the run
// take turns.
func startGrafana(cmd *cobra.Command, runID string) (string, error) {
	ctx := cmd.Context()
	unlock, err := lockRun(ctx, cmd.ErrOrStderr(), promDataRoot(), runID)
	if err != nil {
		return "", err
	}
	defer unlock()
	if _, err := startPrometheusLocked(cmd, runID); err != nil {
		return "", err
	}
	engine, err := containerEngine()
	if err != nil {
		return "", err
	}
	short := promShort(runID)
	name := grafanaPrefix + short
	renderer := grafanaRendererPrefix + short
	if containerExists(ctx, engine, name) && checkContainerRunning(ctx, engine, renderer) == nil {
		return awaitGrafana(ctx, engine, name)
	}

	runDir, err := promRunDir(promDataRoot(), runID)
	if err != nil {
		return "", err
	}
	if _, err := os.Stat(grafanaDashboardsDir(runDir)); err != nil {
		return "", fmt.Errorf("the Prometheus of run %s was started by an older argus: run `argus prometheus stop --run-id %s` and start again", runID, runID)
	}
	if err := writeGrafanaProvisioning(runDir); err != nil {
		return "", err
	}
	token, err := grafanaToken(runDir)
	if err != nil {
		return "", err
	}

	network := runNetPrefix + short
	for _, c := range []struct {
		name string
		args []string
	}{
		{renderer, rendererRunArgs(renderer, network, token)},
		{name, grafanaRunArgs(name, network, renderer, token, runDir)},
	} {
		if containerExists(ctx, engine, c.name) {
			if checkContainerRunning(ctx, engine, c.name) == nil {
				continue
			}
			_ = exec.CommandContext(ctx, engine, "rm", "-f", c.name).Run()
		}
		out, err := exec.CommandContext(ctx, engine, c.args...).CombinedOutput()
		if err != nil {
			removeGrafanaContainers(context.WithoutCancel(ctx), engine, short)
			return "", fmt.Errorf("%s run %s failed: %w\n%s", engine, c.name, err, out)
		}
	}
	return awaitGrafana(ctx, engine, name)
}

// grafanaToken returns the token that the run's Grafana and renderer share.
// The first start of the run creates it, and every later start reads it.
// The caller holds the run's start lock.
func grafanaToken(runDir string) (string, error) {
	path := filepath.Join(runDir, "grafana", "renderer-token")
	if data, err := os.ReadFile(path); err == nil {
		return string(data), nil
	}
	token := rand.Text()
	if err := os.WriteFile(path, []byte(token), 0o600); err != nil {
		return "", fmt.Errorf("writing the renderer token: %w", err)
	}
	return token, nil
}

// awaitGrafana returns the host port of the Grafana container name once it
// answers its health check. On failure it removes the Grafana containers.
func awaitGrafana(ctx context.Context, engine, name string) (string, error) {
	port, err := waitGrafanaReady(ctx, engine, name, grafanaReadyTimeout)
	if err == nil {
		return port, nil
	}
	if ctx.Err() != nil {
		return "", ctx.Err()
	}
	logs, _ := exec.CommandContext(ctx, engine, "logs", "--tail", "20", name).CombinedOutput()
	removeGrafanaContainers(ctx, engine, strings.TrimPrefix(name, grafanaPrefix))
	return "", fmt.Errorf("grafana in %s is not ready: %w\n%s", name, err, logs)
}

func waitGrafanaReady(ctx context.Context, engine, name string, timeout time.Duration) (string, error) {
	ctx, cancel := context.WithTimeoutCause(ctx, timeout, fmt.Errorf("not ready after %s", timeout))
	defer cancel()
	tick := time.NewTicker(500 * time.Millisecond)
	defer tick.Stop()
	for {
		if err := checkContainerRunning(ctx, engine, name); err != nil {
			return "", err
		}
		port, err := getContainerPort(ctx, engine, name, "3000/tcp")
		if err == nil && grafana.NewClient("http://localhost:"+port).Health(ctx) == nil {
			return port, nil
		}
		select {
		case <-ctx.Done():
			return "", context.Cause(ctx)
		case <-tick.C:
		}
	}
}

// removeGrafanaContainers removes the Grafana and renderer containers of the
// run whose ID starts with short. Missing containers are fine.
func removeGrafanaContainers(ctx context.Context, engine, short string) {
	_ = exec.CommandContext(ctx, engine, "rm", "-f", grafanaPrefix+short, grafanaRendererPrefix+short).Run()
}

// removeRunStack removes the Grafana and renderer containers and the network
// of the run whose ID starts with short, once its Prometheus is gone.
func removeRunStack(ctx context.Context, engine, short string) {
	removeGrafanaContainers(ctx, engine, short)
	_ = exec.CommandContext(ctx, engine, "network", "rm", runNetPrefix+short).Run()
}

// removeAllGrafanaContainers removes every argus Grafana and renderer
// container.
func removeAllGrafanaContainers(ctx context.Context, engine string) {
	var names []string
	for _, prefix := range []string{grafanaPrefix, grafanaRendererPrefix} {
		out, err := exec.CommandContext(ctx, engine, "ps", "-a", "--filter", "name="+prefix, "--format", "{{.Names}}").Output()
		if err == nil {
			names = append(names, withPrefix(out, prefix)...)
		}
	}
	if len(names) > 0 {
		_ = exec.CommandContext(ctx, engine, append([]string{"rm", "-f"}, names...)...).Run()
	}
}

// removeAllRunStacks removes every argus Grafana and renderer container and
// every run network, once the Prometheus containers are gone.
func removeAllRunStacks(ctx context.Context, engine string) {
	removeAllGrafanaContainers(ctx, engine)
	out, err := exec.CommandContext(ctx, engine, "network", "ls", "--filter", "name="+runNetPrefix, "--format", "{{.Name}}").Output()
	if err != nil {
		return
	}
	for _, network := range withPrefix(out, runNetPrefix) {
		_ = exec.CommandContext(ctx, engine, "network", "rm", network).Run()
	}
}

// withPrefix returns the names in the output of a ps or network ls that start
// with prefix. The name filter of the engines matches anywhere in a name.
func withPrefix(out []byte, prefix string) []string {
	var names []string
	for _, name := range strings.Fields(string(out)) {
		if strings.HasPrefix(name, prefix) {
			names = append(names, name)
		}
	}
	return names
}

func addGrafanaImageFlags(c *cobra.Command) {
	addRunRefFlags(c, true)
	c.Flags().String("from", "", "Start of the time range: Unix seconds, RFC 3339 or YYYY-MM-DD (default: the run's start)")
	c.Flags().String("to", "", "End of the time range: Unix seconds, RFC 3339 or YYYY-MM-DD (default: the run's end, or now)")
	c.Flags().Int("width", 1600, "Image width in pixels")
	c.Flags().Int("height", 600, "Image height in pixels")
	c.Flags().StringP("output", "o", "", "PNG file to write (default: a name from the run, the panel and a hash of the request, in the current directory)")
}

func addGrafanaScreenshotFlags(c *cobra.Command) {
	addGrafanaImageFlags(c)
	c.Flags().String("dashboard", "", "Text in the dashboard title, any case (required)")
	c.Flags().String("panel", "", "Text in the panel title, any case (required)")
	c.Flags().StringArray("var", nil, "Dashboard variable as name=value, repeatable, e.g. --var cluster=my-cluster")
	_ = c.MarkFlagRequired("dashboard")
	_ = c.MarkFlagRequired("panel")
}

func addGrafanaGraphFlags(c *cobra.Command) {
	addGrafanaImageFlags(c)
	c.Flags().String("query", "", "PromQL expression (required)")
	c.Flags().String("title", "", "Panel title (default: the query)")
	c.Flags().String("unit", "short", "Grafana unit of the values, e.g. bytes, percent, ops, s")
	c.Flags().String("legend", "", "Legend format, e.g. {{instance}}")
	_ = c.MarkFlagRequired("query")
}

func init() {
	addRunRefFlags(grafanaStartCmd, true)

	addRunRefFlags(grafanaStopCmd, false)
	grafanaStopCmd.Flags().Bool("all", false, "Stop all argus grafana containers")

	addGrafanaScreenshotFlags(grafanaScreenshotCmd)
	addGrafanaGraphFlags(grafanaGraphCmd)

	grafanaCmd.AddCommand(grafanaStartCmd, grafanaStopCmd, grafanaScreenshotCmd, grafanaGraphCmd)
	rootCmd.AddCommand(grafanaCmd)
}
