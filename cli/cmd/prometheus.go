package cmd

import (
	"context"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
	"time"

	"github.com/scylladb/argus/cli/internal/api"
	"github.com/scylladb/argus/cli/internal/cache"
	"github.com/scylladb/argus/cli/internal/config"
	"github.com/scylladb/argus/cli/internal/logging"
	"github.com/scylladb/argus/cli/internal/models"
	"github.com/spf13/cobra"
)

const (
	promContainerPrefix = "argus-prom-"
	runNetPrefix        = "argus-mon-"
	promMaxTTL          = 1 * time.Hour
	promImage           = "docker.io/prom/prometheus:latest"
	promReadyTimeout    = 2 * time.Minute
	promEngineEnv       = "ARGUS_CONTAINER_ENGINE"
	// promCreatedAtLayout parses the CreatedAt of `ps` after the zone name
	// is cut. Docker prints whole seconds, Podman prints nanoseconds. A zone
	// with no abbreviation prints the offset as its name, as in +0545 +0545.
	promCreatedAtLayout = "2006-01-02 15:04:05.999999999 -0700"
)

const promConfig = `global:
  scrape_interval: 15s
  evaluation_interval: 15s
`

// ---------------------------------------------------------------------------
// Parent command: run prometheus
// ---------------------------------------------------------------------------

var prometheusCmd = &cobra.Command{
	Use:   "prometheus",
	Short: "Manage ephemeral Prometheus containers for test run metrics",
	Long: `Download monitoring data from a test run and launch a local Prometheus
instance to explore metrics. Containers are automatically pruned after 1 hour.

The command uses docker when it is on PATH, else podman. Set
ARGUS_CONTAINER_ENGINE to select the engine command. Use one engine on a
host. A start or stop with the other engine does not see the containers of
the first, and it removes their data.`,
}

// ---------------------------------------------------------------------------
// Subcommand: run prometheus list
// ---------------------------------------------------------------------------

var promListCmd = &cobra.Command{
	Use:   "list",
	Short: "List running Prometheus containers",
	RunE: func(cmd *cobra.Command, _ []string) error {
		cmd.SilenceUsage = true
		engine, err := containerEngine()
		if err != nil {
			return err
		}

		out := OutputterFrom(cmd.Context())

		names, err := promContainerNames(cmd.Context(), engine)
		if err != nil {
			return err
		}
		if len(names) == 0 {
			_, _ = fmt.Fprintln(cmd.OutOrStdout(), "No argus prometheus containers found.")
			return nil
		}

		entries := make([]PromContainerEntry, 0, len(names))
		for _, name := range names {
			port, _ := getContainerPort(cmd.Context(), engine, name, "9090/tcp")
			runID := readRunIDFromDataDir(name)
			entries = append(entries, PromContainerEntry{
				Container: name,
				RunID:     runID,
				Port:      port,
			})
		}

		return out.Write(models.NewTabularSlice(entries))
	},
}

// ---------------------------------------------------------------------------
// Subcommand: run prometheus start
// ---------------------------------------------------------------------------

var promStartCmd = &cobra.Command{
	Use:   "start",
	Short: "Download metrics and start a Prometheus container for a test run",
	RunE: func(cmd *cobra.Command, _ []string) error {
		cmd.SilenceUsage = true
		runID, err := resolveRunRef(cmd)
		if err != nil {
			return err
		}
		port, err := startPrometheus(cmd, runID)
		if err != nil {
			return err
		}
		_, _ = fmt.Fprintf(cmd.OutOrStdout(), "Prometheus running at http://localhost:%s\n", port)
		return nil
	},
}

// startPrometheus starts the Prometheus container of runID, unless it runs
// already, and returns its host port once it is ready.
func startPrometheus(cmd *cobra.Command, runID string) (string, error) {
	unlock, err := lockRun(cmd.Context(), cmd.ErrOrStderr(), promDataRoot(), runID)
	if err != nil {
		return "", err
	}
	defer unlock()
	return startPrometheusLocked(cmd, runID)
}

// startPrometheusLocked is startPrometheus for a caller that holds the
// run's start lock.
func startPrometheusLocked(cmd *cobra.Command, runID string) (string, error) {
	ctx := cmd.Context()
	client := APIClientFrom(ctx)
	log := logging.For(LoggerFrom(ctx), "prometheus-start")

	root := promDataRoot()
	dataDir, err := promRunDir(root, runID)
	if err != nil {
		return "", err
	}

	engine, err := containerEngine()
	if err != nil {
		return "", err
	}

	// Prune stale containers and the data they leave behind
	pruneOldContainers(ctx, engine)
	removeOrphanDataDirs(cmd.ErrOrStderr(), root, func() ([]string, error) {
		return promContainerNames(ctx, engine)
	})

	// Check if container already exists for this run
	containerName := promContainerName(runID)
	if containerExists(ctx, engine, containerName) {
		port, err := promAwaitReady(ctx, engine, containerName)
		if err != nil {
			return "", fmt.Errorf("%w\nrun `argus prometheus stop --run-id %s` and start again", err, runID)
		}
		return port, nil
	}

	// Under the lock, a data directory without a container is what a dead
	// start left behind.
	if fileExists(dataDir) {
		removePromData(cmd.ErrOrStderr(), dataDir)
	}
	if err := claimRunDir(dataDir); err != nil {
		return "", err
	}
	started := false
	defer func() {
		if !started {
			removePromData(cmd.ErrOrStderr(), dataDir)
		}
	}()

	// 1. Check cache for previously downloaded archive
	appCache := CacheFrom(ctx)
	cacheKey := cache.PrometheusLogKey(runID)
	archivePath := cachedArchivePath(appCache, cacheKey)
	downloaded := archivePath == ""

	if downloaded {
		// 2. List logs and find the monitor-set archive
		log.Debug().Str("run_id", runID).Msg("listing logs to find monitor-set archive")
		monitorLog, err := findMonitorSetLog(ctx, client, runID)
		if err != nil {
			return "", fmt.Errorf("finding monitor-set log: %w", err)
		}
		log.Info().Str("log_name", monitorLog).Msg("found monitor-set archive")
		archivePath, err = childPath(dataDir, monitorLog)
		if err != nil {
			return "", fmt.Errorf("monitor-set log name: %w", err)
		}

		// 3. Download the archive
		pluginName, err := ResolveRunType(ctx, client, runID)
		if err != nil {
			return "", fmt.Errorf("resolving run type: %w", err)
		}

		route := fmt.Sprintf(api.TestRunLogDownload, pluginName, runID, monitorLog)
		req, err := client.NewRequest(ctx, "GET", route, nil)
		if err != nil {
			return "", fmt.Errorf("building download request: %w", err)
		}

		resp, err := client.DoStream(req)
		if err != nil {
			return "", fmt.Errorf("downloading log: %w", err)
		}
		defer func() { _ = resp.Body.Close() }()

		if resp.StatusCode < 200 || resp.StatusCode >= 300 {
			return "", fmt.Errorf("server returned %d: %s", resp.StatusCode, http.StatusText(resp.StatusCode))
		}

		archiveFile, err := os.Create(archivePath)
		if err != nil {
			return "", fmt.Errorf("creating archive file: %w", err)
		}
		if _, err := io.Copy(archiveFile, resp.Body); err != nil {
			_ = archiveFile.Close()
			return "", fmt.Errorf("saving archive: %w", err)
		}
		if err := archiveFile.Close(); err != nil {
			return "", fmt.Errorf("saving archive: %w", err)
		}
	} else {
		_ = cache.Set(appCache, cacheKey, filepath.Base(archivePath), "", cache.TTLPrometheusLog)
	}

	// 4. Extract outer archive to temp dir
	tempDir, err := os.MkdirTemp("", "argus-prom-download-*")
	if err != nil {
		return "", fmt.Errorf("creating temp dir: %w", err)
	}
	defer func() { _ = os.RemoveAll(tempDir) }()

	if err := extractTarZstFile(archivePath, tempDir); err != nil {
		return "", fmt.Errorf("extracting outer archive: %w", err)
	}

	// Keep the verified archive in the cache for the next start
	if downloaded {
		if err := cacheArchive(appCache, cacheKey, archivePath); err != nil {
			_, _ = fmt.Fprintf(cmd.ErrOrStderr(), "warning: could not cache the monitor-set archive: %v\n", err)
		}
	}

	extractRunDashboards(cmd.ErrOrStderr(), tempDir, grafanaDashboardsDir(dataDir))

	// 5. Find prometheus_data_*.tar.zst in extracted content
	promArchive, err := findPromDataArchive(tempDir)
	if err != nil {
		return "", err
	}
	log.Info().Str("path", promArchive).Msg("found prometheus data archive")

	// 6. Extract TSDB data to the run's data directory
	if err := extractTarZstFile(promArchive, dataDir); err != nil {
		return "", fmt.Errorf("extracting prometheus data: %w", err)
	}

	// Prometheus snapshots nest TSDB blocks inside a timestamped directory
	// (e.g. 20260426T074320Z-xxxx/). Prometheus expects blocks directly
	// under --storage.tsdb.path, so flatten the snapshot wrapper.
	if err := flattenSnapshotDir(dataDir); err != nil {
		return "", fmt.Errorf("flattening snapshot directory: %w", err)
	}

	// 7. Write minimal prometheus.yml
	configPath := filepath.Join(dataDir, "prometheus.yml")
	if err := writePromConfig(configPath, promConfig); err != nil {
		return "", err
	}

	// 8. Start the container on the run network
	short := promShort(runID)
	removeRunStack(ctx, engine, short)
	network := runNetPrefix + short
	if out, err := exec.CommandContext(ctx, engine, "network", "create", network).CombinedOutput(); err != nil {
		return "", fmt.Errorf("%s network create failed: %w\n%s", engine, err, out)
	}
	defer func() {
		if !started {
			removeRunStack(context.WithoutCancel(ctx), engine, short)
		}
	}()
	runArgs := promRunArgs(containerName, network, dataDir, configPath, os.Getuid(), os.Getgid(), rootlessPodman(ctx, engine))
	output, err := exec.CommandContext(ctx, engine, runArgs...).CombinedOutput()
	if err != nil {
		return "", fmt.Errorf("%s run failed: %w\n%s", engine, err, string(output))
	}

	port, err := promAwaitReady(ctx, engine, containerName)
	if err != nil {
		rmCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 30*time.Second)
		defer cancel()
		if out, rmErr := exec.CommandContext(rmCtx, engine, "rm", "-f", containerName).CombinedOutput(); rmErr != nil {
			_, _ = fmt.Fprintf(cmd.ErrOrStderr(), "warning: could not remove %s: %v\n%s", containerName, rmErr, out)
		}
		return "", err
	}
	started = true

	// Store run ID metadata for list command
	if err := os.WriteFile(filepath.Join(dataDir, "run_id"), []byte(runID), 0o644); err != nil {
		_, _ = fmt.Fprintf(cmd.ErrOrStderr(), "warning: could not record the run ID: %v\n", err)
	}

	return port, nil
}

// ---------------------------------------------------------------------------
// Subcommand: run prometheus stop
// ---------------------------------------------------------------------------

var promStopCmd = &cobra.Command{
	Use:   "stop",
	Short: "Stop and remove Prometheus container(s)",
	RunE: func(cmd *cobra.Command, _ []string) error {
		cmd.SilenceUsage = true
		ctx := cmd.Context()

		engine, err := containerEngine()
		if err != nil {
			return err
		}

		all, _ := cmd.Flags().GetBool("all")
		if !all && !runRefGiven(cmd) {
			return errors.New("either --run-id, --build-id with --build-number, or --all is required")
		}

		if all {
			return stopAllContainers(ctx, cmd, engine)
		}

		runID, err := resolveRunRef(cmd)
		if err != nil {
			return err
		}
		dir, err := promRunDir(promDataRoot(), runID)
		if err != nil {
			return err
		}

		containerName := promContainerName(runID)
		output, err := exec.CommandContext(ctx, engine, "rm", "-f", containerName).CombinedOutput()
		if err != nil {
			return fmt.Errorf("stopping container %s: %w\n%s", containerName, err, string(output))
		}
		_, _ = fmt.Fprintf(cmd.OutOrStdout(), "Stopped and removed %s\n", containerName)

		removeRunStack(ctx, engine, promShort(runID))
		removePromData(cmd.ErrOrStderr(), dir)
		return nil
	},
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// PromContainerEntry represents a running Prometheus container for tabular output.
type PromContainerEntry struct {
	Container string `json:"container"`
	RunID     string `json:"run_id"`
	Port      string `json:"port"`
}

func fileExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

// removePromData removes a run's data directory, or the whole data root, and
// warns on w about anything left behind.
func removePromData(w io.Writer, dir string) {
	if err := os.RemoveAll(dir); err != nil {
		_, _ = fmt.Fprintf(w, "warning: could not remove prometheus data: %v\n", err)
	}
}

// removeOrphanDataDirs removes the data directories under root whose container
// is gone. It lists the containers after it scans the directories: run_id is
// written once the container exists, so a run_id the scan saw has its
// container in the list.
func removeOrphanDataDirs(w io.Writer, root string, listContainers func() ([]string, error)) {
	entries, err := os.ReadDir(root)
	if err != nil {
		if !errors.Is(err, os.ErrNotExist) {
			_, _ = fmt.Fprintf(w, "warning: could not list prometheus data: %v\n", err)
		}
		return
	}
	var candidates []string
	for _, e := range entries {
		if !e.IsDir() {
			continue
		}
		// A directory without run_id belongs to a start that has not created
		// its container yet, unless that start is long gone.
		if !fileExists(filepath.Join(root, e.Name(), "run_id")) {
			info, err := e.Info()
			if err != nil || time.Since(info.ModTime()) < promMaxTTL {
				continue
			}
		}
		candidates = append(candidates, e.Name())
	}
	if len(candidates) == 0 {
		return
	}
	containers, err := listContainers()
	if err != nil {
		_, _ = fmt.Fprintf(w, "warning: skipping prometheus data cleanup: %v\n", err)
		return
	}
	for _, name := range candidates {
		if !slices.Contains(containers, promContainerName(name)) {
			removePromData(w, filepath.Join(root, name))
		}
	}
}

// lockRun takes the start lock of runID under root, waiting while another
// start of the run holds it, and returns its release. The lock goes with the
// process, so a start that dies never leaves it taken.
func lockRun(ctx context.Context, w io.Writer, root, runID string) (func(), error) {
	path, err := childPath(root, runID+".lock")
	if err != nil {
		return nil, fmt.Errorf("invalid run ID: %w", err)
	}
	if err := os.MkdirAll(root, 0o755); err != nil {
		return nil, fmt.Errorf("creating data directory: %w", err)
	}
	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE, 0o644)
	if err != nil {
		return nil, fmt.Errorf("locking the start of run %s: %w", runID, err)
	}
	waiting := false
	for {
		err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
		if err == nil {
			return func() { _ = f.Close() }, nil
		}
		if !errors.Is(err, syscall.EWOULDBLOCK) {
			_ = f.Close()
			return nil, fmt.Errorf("locking the start of run %s: %w", runID, err)
		}
		if !waiting {
			_, _ = fmt.Fprintf(w, "waiting for another start of run %s\n", runID)
			waiting = true
		}
		select {
		case <-ctx.Done():
			_ = f.Close()
			return nil, ctx.Err()
		case <-time.After(500 * time.Millisecond):
		}
	}
}

// claimRunDir creates a run's data directory and fails when it exists. The
// caller holds the run's start lock, so the directory is a leftover that
// could not be removed.
func claimRunDir(dir string) error {
	if err := os.MkdirAll(filepath.Dir(dir), 0o755); err != nil {
		return fmt.Errorf("creating data directory: %w", err)
	}
	if err := os.Mkdir(dir, 0o755); errors.Is(err, fs.ErrExist) {
		return fmt.Errorf("%s is left from an earlier start and could not be removed: "+
			"remove it (files an older argus left as nobody need sudo rm -rf)", dir)
	} else if err != nil {
		return fmt.Errorf("creating data directory: %w", err)
	}
	return nil
}

// cachedArchivePath returns the monitor-set archive held by the cache entry
// at key, or "" when the entry or its archive is missing.
func cachedArchivePath(c *cache.Cache, key string) string {
	name, _, err := cache.Get[string](c, key)
	if err != nil {
		return ""
	}
	dir, err := c.EntryDir(key)
	if err != nil {
		return ""
	}
	archive, err := childPath(dir, name)
	if err != nil || !fileExists(archive) {
		return ""
	}
	return archive
}

// cacheArchive moves a downloaded archive into the cache entry at key, so it
// expires and clears with the entry. It removes the archive when the cache is
// disabled.
func cacheArchive(c *cache.Cache, key, archivePath string) error {
	dir, err := c.EntryDir(key)
	if errors.Is(err, cache.ErrDisabled) {
		return os.Remove(archivePath)
	}
	if err != nil {
		return err
	}
	name := filepath.Base(archivePath)
	if err := cache.Set(c, key, name, "", cache.TTLPrometheusLog); err != nil {
		return err
	}
	return os.Rename(archivePath, filepath.Join(dir, name))
}

func extractTarZstFile(path, dest string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer func() { _ = f.Close() }()
	return extractTarZst(f, dest)
}

// containerEngine returns the command of the container engine.
func containerEngine() (string, error) {
	return resolveEngine(os.Getenv, exec.LookPath)
}

// resolveEngine returns the engine that promEngineEnv names, else docker when
// lookPath finds it, else podman.
func resolveEngine(getenv func(string) string, lookPath func(string) (string, error)) (string, error) {
	if engine := getenv(promEngineEnv); engine != "" {
		if _, err := lookPath(engine); err != nil {
			return "", fmt.Errorf("%s=%s: %w", promEngineEnv, engine, err)
		}
		return engine, nil
	}
	for _, engine := range []string{"docker", "podman"} {
		if _, err := lookPath(engine); err == nil {
			return engine, nil
		}
	}
	return "", fmt.Errorf("docker and podman are not in PATH: install one of them, or set %s to the engine command", promEngineEnv)
}

// rootlessPodman reports whether engine is Podman in rootless mode. Docker
// has no such field in its info, so the query fails there.
func rootlessPodman(ctx context.Context, engine string) bool {
	out, err := exec.CommandContext(ctx, engine, "info", "--format", "{{.Host.Security.Rootless}}").Output()
	return err == nil && strings.TrimSpace(string(out)) == "true"
}

// promShort returns the first 8 characters of runID, which name the
// containers and the network of the run.
func promShort(runID string) string {
	if len(runID) > 8 {
		return runID[:8]
	}
	return runID
}

func promContainerName(runID string) string {
	return promContainerPrefix + promShort(runID)
}

// childPath returns root/name when name is a single path element, so the path
// cannot leave root.
func childPath(root, name string) (string, error) {
	p := filepath.Join(root, name)
	if !filepath.IsLocal(name) || filepath.Dir(p) != root || filepath.Base(p) != name {
		return "", fmt.Errorf("%q is not a single path element", name)
	}
	return p, nil
}

// promDataRoot is the directory that holds one data directory per run.
func promDataRoot() string {
	return filepath.Join(config.CacheDir(), "prometheus")
}

// promRunDir returns the data directory of runID under root.
func promRunDir(root, runID string) (string, error) {
	dir, err := childPath(root, runID)
	if err != nil {
		return "", fmt.Errorf("invalid run ID: %w", err)
	}
	return dir, nil
}

func readRunIDFromDataDir(containerName string) string {
	// Container name is "argus-prom-XXXXXXXX"; enumerate data dirs to find matching run_id
	promBase := promDataRoot()
	entries, err := os.ReadDir(promBase)
	if err != nil {
		return ""
	}
	for _, e := range entries {
		if !e.IsDir() {
			continue
		}
		runIDFile := filepath.Join(promBase, e.Name(), "run_id")
		data, err := os.ReadFile(runIDFile)
		if err != nil {
			continue
		}
		runID := strings.TrimSpace(string(data))
		if promContainerName(runID) == containerName {
			return runID
		}
	}
	return ""
}

// promContainerNames lists the names of all argus prometheus containers,
// running or not.
func promContainerNames(ctx context.Context, engine string) ([]string, error) {
	raw, err := exec.CommandContext(ctx, engine, "ps", "-a",
		"--filter", "name="+promContainerPrefix,
		"--format", "{{.Names}}",
	).Output()
	if err != nil {
		return nil, fmt.Errorf("%s ps: %w", engine, err)
	}
	return strings.Fields(string(raw)), nil
}

func containerExists(ctx context.Context, engine, name string) bool {
	out, err := exec.CommandContext(ctx, engine, "ps", "-a", "-q", "--filter", "name=^/"+name+"$").Output()
	return err == nil && len(strings.TrimSpace(string(out))) > 0
}

// checkContainerRunning returns nil while the container runs.
func checkContainerRunning(ctx context.Context, engine, name string) error {
	out, err := exec.CommandContext(ctx, engine, "inspect", "-f", "{{.State.Running}}", name).Output()
	if err != nil {
		return fmt.Errorf("%s inspect: %w", engine, err)
	}
	if strings.TrimSpace(string(out)) != "true" {
		return errors.New("container exited")
	}
	return nil
}

// promAwaitReady returns the host port once Prometheus in the container is
// ready, or an error carrying the tail of the container log.
func promAwaitReady(ctx context.Context, engine, name string) (string, error) {
	running := func() error { return checkContainerRunning(ctx, engine, name) }
	var port string
	err := running()
	if err == nil {
		if port, err = getContainerPort(ctx, engine, name, "9090/tcp"); err == nil {
			err = waitPromReady(ctx, "http://localhost:"+port, running, promReadyTimeout)
		}
	}
	if ctx.Err() != nil {
		return "", ctx.Err()
	}
	if err != nil {
		logs, _ := exec.CommandContext(ctx, engine, "logs", "--tail", "20", name).CombinedOutput()
		return "", fmt.Errorf("prometheus in %s is not ready: %w\n%s", name, err, logs)
	}
	return port, nil
}

// waitPromReady polls /-/ready until it answers 200, failing fast once running
// reports an error.
func waitPromReady(ctx context.Context, baseURL string, running func() error, timeout time.Duration) error {
	ctx, cancel := context.WithTimeoutCause(ctx, timeout, fmt.Errorf("not ready after %s", timeout))
	defer cancel()
	tick := time.NewTicker(500 * time.Millisecond)
	defer tick.Stop()
	for {
		if err := running(); err != nil {
			return err
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, baseURL+"/-/ready", nil)
		if err != nil {
			return err
		}
		if resp, err := http.DefaultClient.Do(req); err == nil {
			_ = resp.Body.Close()
			if resp.StatusCode == http.StatusOK {
				return nil
			}
		}
		select {
		case <-ctx.Done():
			return context.Cause(ctx)
		case <-tick.C:
		}
	}
}

// getContainerPort returns the host port that containerPort of the container
// name is published on.
func getContainerPort(ctx context.Context, engine, name, containerPort string) (string, error) {
	out, err := exec.CommandContext(ctx, engine, "port", name, containerPort).Output()
	if err != nil {
		return "", err
	}
	// Output format: "127.0.0.1:XXXXX\n"
	line := strings.TrimSpace(string(out))
	parts := strings.Split(line, ":")
	if len(parts) < 2 {
		return line, nil
	}
	return parts[len(parts)-1], nil
}

func stopAllContainers(ctx context.Context, cmd *cobra.Command, engine string) error {
	out, err := exec.CommandContext(ctx, engine, "ps", "-a", "-q", "--filter", "name="+promContainerPrefix).Output()
	if err != nil {
		return fmt.Errorf("listing containers: %w", err)
	}

	ids := strings.Fields(string(out))
	if len(ids) == 0 {
		_, _ = fmt.Fprintln(cmd.OutOrStdout(), "No argus prometheus containers found.")
	} else {
		args := append([]string{"rm", "-f"}, ids...)
		output, err := exec.CommandContext(ctx, engine, args...).CombinedOutput()
		if err != nil {
			return fmt.Errorf("removing containers: %w\n%s", err, string(output))
		}
		_, _ = fmt.Fprintln(cmd.OutOrStdout(), "All argus prometheus containers stopped and removed.")
	}

	removeAllRunStacks(ctx, engine)
	removePromData(cmd.ErrOrStderr(), promDataRoot())
	return nil
}

func pruneOldContainers(ctx context.Context, engine string) {
	out, err := exec.CommandContext(ctx, engine, "ps", "-a",
		"--filter", "name="+promContainerPrefix,
		"--format", "{{.Names}}\t{{.CreatedAt}}",
	).Output()
	if err != nil {
		return
	}
	for _, name := range staleContainers(string(out), time.Now().Add(-promMaxTTL)) {
		_ = exec.CommandContext(ctx, engine, "rm", "-f", name).Run()
		removeRunStack(ctx, engine, strings.TrimPrefix(name, promContainerPrefix))
	}
}

// staleContainers returns the containers created before cutoff, from lines
// of `ps --format '{{.Names}}\t{{.CreatedAt}}'`.
func staleContainers(psOutput string, cutoff time.Time) []string {
	var stale []string
	for line := range strings.Lines(psOutput) {
		name, createdAt, ok := strings.Cut(strings.TrimSpace(line), "\t")
		if !ok {
			continue
		}
		if zone := strings.LastIndexByte(createdAt, ' '); zone > 0 {
			createdAt = createdAt[:zone]
		}
		created, err := time.Parse(promCreatedAtLayout, createdAt)
		if err == nil && created.Before(cutoff) {
			stale = append(stale, name)
		}
	}
	return stale
}

// fetchRun returns the typed run of runID.
func fetchRun(ctx context.Context, client *api.Client, runID string) (any, error) {
	runType, err := ResolveRunType(ctx, client, runID)
	if err != nil {
		return nil, err
	}

	handler, ok := RunTypeHandlers[runType]
	if !ok {
		return nil, fmt.Errorf("unknown run type %q", runType)
	}

	route := fmt.Sprintf(api.TestRunGet, runType, runID)
	req, err := client.NewRequest(ctx, "GET", route, nil)
	if err != nil {
		return nil, err
	}
	return handler(client, req)
}

func findMonitorSetLog(ctx context.Context, client *api.Client, runID string) (string, error) {
	run, err := fetchRun(ctx, client, runID)
	if err != nil {
		return "", err
	}

	entries, err := runLogEntries(run)
	if err != nil {
		return "", err
	}

	for _, entry := range entries {
		if strings.HasPrefix(entry.Name, "monitor-set") || strings.Contains(entry.Name, "monitor-set") {
			return entry.Name, nil
		}
	}

	return "", fmt.Errorf("no monitor-set archive found in logs for run %s", runID)
}

func findPromDataArchive(dir string) (string, error) {
	var found string
	err := filepath.Walk(dir, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		if !info.IsDir() && strings.HasPrefix(info.Name(), "prometheus_data_") && strings.HasSuffix(info.Name(), ".tar.zst") {
			found = path
			return filepath.SkipAll
		}
		return nil
	})
	if err != nil && err != filepath.SkipAll {
		return "", fmt.Errorf("searching for prometheus data: %w", err)
	}
	if found == "" {
		return "", fmt.Errorf("no prometheus_data_*.tar.zst found in extracted logs")
	}
	return found, nil
}

// flattenSnapshotDir detects if TSDB blocks are nested inside a snapshot
// subdirectory and moves them up to the data directory root. Prometheus
// snapshots wrap blocks in a timestamped directory (e.g. 20260426T074320Z-...)
// but Prometheus expects blocks directly under its --storage.tsdb.path.
func flattenSnapshotDir(dataDir string) error {
	entries, err := os.ReadDir(dataDir)
	if err != nil {
		return fmt.Errorf("reading data dir: %w", err)
	}

	for _, entry := range entries {
		if !entry.IsDir() {
			continue
		}

		candidateDir := filepath.Join(dataDir, entry.Name())

		// Check if this directory contains TSDB blocks (subdirs with meta.json)
		subEntries, err := os.ReadDir(candidateDir)
		if err != nil {
			continue
		}

		hasBlocks := false
		for _, sub := range subEntries {
			if sub.IsDir() {
				metaPath := filepath.Join(candidateDir, sub.Name(), "meta.json")
				if _, err := os.Stat(metaPath); err == nil {
					hasBlocks = true
					break
				}
			}
		}

		if !hasBlocks {
			continue
		}

		// Move all entries from the snapshot directory up to dataDir. TSDB
		// blocks are identity-addressed by ULID and namespaced per run, so a
		// pre-existing destination (from an earlier flatten of this same
		// run, or a leftover from an interrupted one) is safe to replace.
		for _, sub := range subEntries {
			src := filepath.Join(candidateDir, sub.Name())
			dst := filepath.Join(dataDir, sub.Name())
			if _, err := os.Stat(dst); err == nil {
				if err := os.RemoveAll(dst); err != nil {
					return fmt.Errorf("removing existing %s before re-extraction: %w", dst, err)
				}
			} else if !errors.Is(err, os.ErrNotExist) {
				return fmt.Errorf("checking existing %s before re-extraction: %w", dst, err)
			}
			if err := os.Rename(src, dst); err != nil {
				return fmt.Errorf("moving %s to %s: %w", src, dst, err)
			}
		}

		// Remove the now-empty snapshot directory
		_ = os.Remove(candidateDir)
		return nil // only one snapshot directory expected
	}

	return nil
}

func writePromConfig(configPath, contents string) error {
	if err := os.WriteFile(configPath, []byte(contents), 0o644); err != nil {
		return fmt.Errorf("writing prometheus config: %w", err)
	}
	return nil
}

// promRunArgs returns the run arguments that start Prometheus as the calling
// user on the run's data directory, reachable as prometheus on network.
// keepID maps the calling user into the container unchanged, which rootless
// Podman needs to write the directory.
func promRunArgs(containerName, network, dataDir, configPath string, uid, gid int, keepID bool) []string {
	args := []string{"run", "-d", "--name", containerName, "--network", network, "--network-alias", "prometheus"}
	// os.Getuid reports -1 on Windows, where the container keeps the image's user.
	if uid != -1 {
		args = append(args, "--user", fmt.Sprintf("%d:%d", uid, gid))
		if keepID {
			args = append(args, "--userns=keep-id")
		}
	}
	// z relabels the mounts so an SELinux-enforcing host lets the container read them.
	return append(args,
		"-v", dataDir+":/prometheus:z",
		"-v", configPath+":/etc/prometheus/prometheus.yml:ro,z",
		"-p", "127.0.0.1::9090",
		promImage,
		"--config.file=/etc/prometheus/prometheus.yml",
		"--storage.tsdb.path=/prometheus",
		"--storage.tsdb.retention.time=90d",
		"--storage.tsdb.no-lockfile",
		"--web.listen-address=:9090",
	)
}

// ---------------------------------------------------------------------------
// Registration
// ---------------------------------------------------------------------------

func init() {
	addRunRefFlags(promStartCmd, true)

	addRunRefFlags(promStopCmd, false)
	promStopCmd.Flags().Bool("all", false, "Stop all argus prometheus containers")

	prometheusCmd.AddCommand(promListCmd, promStartCmd, promStopCmd)
	rootCmd.AddCommand(prometheusCmd)
}
