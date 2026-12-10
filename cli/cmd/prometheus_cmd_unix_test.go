//go:build unix

package cmd

import (
	"archive/tar"
	"bytes"
	"context"
	"io"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/adrg/xdg"
	"github.com/klauspost/compress/zstd"
	"github.com/rs/zerolog"
	"github.com/scylladb/argus/cli/internal/api"
	"github.com/scylladb/argus/cli/internal/cache"
	"github.com/scylladb/argus/cli/internal/config"
	"github.com/spf13/cobra"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

// fakeEngine logs its name and arguments. It keeps one file per container
// in $FAKE_ENGINE_STATE/c and one per network in $FAKE_ENGINE_STATE/n, and
// honours --filter name=<regexp> in ps and network ls. These variables
// change its answers:
//   - FAKE_ENGINE_RUN_FAILS: `run` fails.
//   - FAKE_ENGINE_EXITED: the containers report exited. A file
//     $FAKE_ENGINE_STATE/x/<name> makes that one container report exited.
//   - FAKE_ENGINE_INSPECT_FAILS: `inspect` fails.
//   - FAKE_ENGINE_RM_FAILS: `rm` fails.
//   - FAKE_ENGINE_PORT: `port <name> 9090/tcp` prints this port.
//   - FAKE_ENGINE_GRAFANA_PORT: `port <name> 3000/tcp` prints this port.
//   - FAKE_ENGINE_ROOTLESS: `info` reports rootless Podman. Unset, `info`
//     fails as it does on Docker.
const fakeEngine = `#!/bin/sh
S="$FAKE_ENGINE_STATE"
mkdir -p "$S/c" "$S/n" "$S/x"
echo "${0##*/} $@" >> "$S/log"
list() {
  dir=$1; shift; pat=""
  while [ $# -gt 0 ]; do
    [ "$1" = --filter ] && { pat=$(echo "${2#name=}" | sed 's#^\^/#^#'); shift; }
    shift
  done
  ls "$dir" | grep -E -- "$pat"
  return 0
}
case "$1" in
  info) [ -n "$FAKE_ENGINE_ROOTLESS" ] || { echo "can't evaluate field Host" >&2; exit 1; }
        echo true; exit 0;;
  ps) shift; list "$S/c" "$@"; exit 0;;
  run) [ -n "$FAKE_ENGINE_RUN_FAILS" ] && { echo "run failed" >&2; exit 125; }
       touch "$S/c/$4"; rm -f "$S/x/$4"; exit 0;;
  port) case "$3" in
          3000/tcp) echo "127.0.0.1:$FAKE_ENGINE_GRAFANA_PORT";;
          *) echo "127.0.0.1:$FAKE_ENGINE_PORT";;
        esac; exit 0;;
  inspect) [ -n "$FAKE_ENGINE_INSPECT_FAILS" ] && { echo "inspect failed" >&2; exit 1; }
           [ -f "$S/c/$4" ] || { echo "no such container" >&2; exit 1; }
           { [ -n "$FAKE_ENGINE_EXITED" ] || [ -f "$S/x/$4" ]; } && echo false || echo true; exit 0;;
  rm) [ -n "$FAKE_ENGINE_RM_FAILS" ] && { echo "rm failed" >&2; exit 1; }
      shift; for n in "$@"; do [ "$n" = -f ] || rm -f "$S/c/$n"; done; exit 0;;
  network) case "$2" in
             create) touch "$S/n/$3";;
             rm) rm -f "$S/n/$3";;
             ls) shift 2; list "$S/n" "$@";;
           esac; exit 0;;
esac
exit 0
`

const promCmdArchive = "monitor-set-1e72eebe.tar.zst"

// promCmdEnv points the cache root at a temp dir, puts the fake engine on
// PATH as docker and as podman, and stores the run's monitor-set archive in
// the cache. It returns the command context, the fake engine's state dir and
// the cache entry dir.
func promCmdEnv(t *testing.T) (context.Context, string, string) {
	t.Helper()
	return promCmdEnvWith(t, nil)
}

// promCmdEnvWith is promCmdEnv with more files in the monitor-set archive.
func promCmdEnvWith(t *testing.T, monitorSet map[string]string) (context.Context, string, string) {
	t.Helper()
	t.Cleanup(xdg.Reload)
	cacheHome := t.TempDir()
	t.Setenv("XDG_CACHE_HOME", cacheHome)
	xdg.Reload()
	require.True(t, strings.HasPrefix(config.CacheDir(), cacheHome), "the test must not touch the real cache")

	state := t.TempDir()
	bin := t.TempDir()
	for _, engine := range []string{"docker", "podman"} {
		require.NoError(t, os.WriteFile(filepath.Join(bin, engine), []byte(fakeEngine), 0o755))
	}
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
	t.Setenv(promEngineEnv, "")
	t.Setenv("FAKE_ENGINE_STATE", state)
	prom := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}))
	t.Cleanup(prom.Close)
	t.Setenv("FAKE_ENGINE_PORT", strings.TrimPrefix(prom.URL, "http://127.0.0.1:"))

	appCache := cache.New(config.CacheDir())
	key := cache.PrometheusLogKey(promTestRunID)
	require.NoError(t, cache.Set(appCache, key, promCmdArchive, "", time.Hour))
	entry, err := appCache.EntryDir(key)
	require.NoError(t, err)
	inner := tarZst(t, map[string]string{
		"20260426T074320Z-abc/01KXX1KQAPXZBAGCXV0AJVZ75R/meta.json": `{"version":1}`,
	})
	files := map[string]string{"monitor/prometheus_data_x.tar.zst": inner}
	maps.Copy(files, monitorSet)
	outer := tarZst(t, files)
	require.NoError(t, os.WriteFile(filepath.Join(entry, promCmdArchive), []byte(outer), 0o644))

	// Nothing listens on port 1, so a test that reaches the API fails.
	client, err := api.New("http://127.0.0.1:1")
	require.NoError(t, err)
	ctx := contextWithLogger(context.Background(), zerolog.Nop())
	ctx = contextWithAPIClient(ctx, client)
	ctx = contextWithCache(ctx, appCache)
	return ctx, state, entry
}

func tarZst(t *testing.T, files map[string]string) string {
	t.Helper()
	var buf bytes.Buffer
	zw, err := zstd.NewWriter(&buf)
	require.NoError(t, err)
	tw := tar.NewWriter(zw)
	for name, data := range files {
		require.NoError(t, tw.WriteHeader(&tar.Header{Name: name, Mode: 0o644, Size: int64(len(data)), Typeflag: tar.TypeReg}))
		_, err := tw.Write([]byte(data))
		require.NoError(t, err)
	}
	require.NoError(t, tw.Close())
	require.NoError(t, zw.Close())
	return buf.String()
}

func runPromCmd(t *testing.T, ctx context.Context, run *cobra.Command, runID string) (string, error) {
	t.Helper()
	c := &cobra.Command{RunE: run.RunE}
	addRunRefFlags(c, false)
	c.Flags().Bool("all", false, "")
	require.NoError(t, c.Flags().Set("run-id", runID))
	c.SetContext(ctx)
	var out bytes.Buffer
	c.SetOut(&out)
	c.SetErr(&out)
	err := c.RunE(c, nil)
	return out.String(), err
}

func engineLog(t *testing.T, state string) string {
	t.Helper()
	log, err := os.ReadFile(filepath.Join(state, "log"))
	require.NoError(t, err)
	return string(log)
}

func TestPromStart_ReusesTheCachedArchive(t *testing.T) {
	ctx, state, entry := promCmdEnv(t)

	out, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.NoError(t, err)
	assert.Equal(t, "Prometheus running at http://localhost:"+os.Getenv("FAKE_ENGINE_PORT")+"\n", out)
	assert.FileExists(t, filepath.Join(entry, promCmdArchive))
	runDir := filepath.Join(promDataRoot(), promTestRunID)
	assert.FileExists(t, filepath.Join(runDir, "run_id"))
	assert.DirExists(t, filepath.Join(runDir, "01KXX1KQAPXZBAGCXV0AJVZ75R"))
	assert.Contains(t, engineLog(t, state), "--user ")
}

func TestPromStart_FailedRunLeavesNoRunDir(t *testing.T) {
	ctx, _, entry := promCmdEnv(t)
	t.Setenv("FAKE_ENGINE_RUN_FAILS", "1")

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.ErrorContains(t, err, "docker run failed")
	assert.NoDirExists(t, filepath.Join(promDataRoot(), promTestRunID))
	assert.FileExists(t, filepath.Join(entry, promCmdArchive))
}

func TestPromStart_ExitedContainerIsRemoved(t *testing.T) {
	ctx, state, _ := promCmdEnv(t)
	t.Setenv("FAKE_ENGINE_EXITED", "1")

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.ErrorContains(t, err, "container exited")
	assert.Contains(t, engineLog(t, state), "rm -f argus-prom-1e72eebe")
	assert.NoDirExists(t, filepath.Join(promDataRoot(), promTestRunID))
}

func TestPromStart_WarnsWhenTheContainerStays(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)
	t.Setenv("FAKE_ENGINE_EXITED", "1")
	t.Setenv("FAKE_ENGINE_RM_FAILS", "1")

	out, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.ErrorContains(t, err, "container exited")
	assert.Contains(t, out, "warning: could not remove argus-prom-1e72eebe: exit status 1\nrm failed\n")
}

func TestPromStart_InspectFailureIsNotAnExit(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)
	t.Setenv("FAKE_ENGINE_INSPECT_FAILS", "1")

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.ErrorContains(t, err, "docker inspect")
	assert.NotContains(t, err.Error(), "container exited")
}

func TestPromStart_InterruptRemovesTheContainer(t *testing.T) {
	ctx, state, _ := promCmdEnv(t)
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	prom := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		cancel()
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer prom.Close()
	t.Setenv("FAKE_ENGINE_PORT", strings.TrimPrefix(prom.URL, "http://127.0.0.1:"))

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.ErrorIs(t, err, context.Canceled)
	assert.Contains(t, engineLog(t, state), "rm -f argus-prom-1e72eebe")
	assert.NoDirExists(t, filepath.Join(promDataRoot(), promTestRunID))
}

func TestPromStart_ReplacesWhatADeadStartLeft(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)
	runDir := filepath.Join(promDataRoot(), promTestRunID)
	require.NoError(t, os.MkdirAll(runDir, 0o755))
	marker := filepath.Join(runDir, "half-extracted")
	require.NoError(t, os.WriteFile(marker, nil, 0o644))

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.NoError(t, err)
	assert.NoFileExists(t, marker)
	assert.FileExists(t, filepath.Join(runDir, "run_id"))
}

// A second start waits while the first holds the lock, then uses the
// container the first one started.
func TestPromStart_WaitsForAnotherStartOfTheRun(t *testing.T) {
	ctx, state, _ := promCmdEnv(t)
	unlock, err := lockRun(ctx, io.Discard, promDataRoot(), promTestRunID)
	require.NoError(t, err)
	done := make(chan error, 1)
	go func() {
		_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)
		done <- err
	}()

	select {
	case err := <-done:
		t.Fatalf("the second start did not wait: %v", err)
	case <-time.After(time.Second):
	}
	require.NoError(t, os.MkdirAll(filepath.Join(state, "c"), 0o755))
	require.NoError(t, os.WriteFile(filepath.Join(state, "c", "argus-prom-1e72eebe"), nil, 0o644))
	unlock()

	require.NoError(t, <-done)
	assert.NotContains(t, engineLog(t, state), " run -d ")
}

func TestPromStop_RemovesTheRunDirAndKeepsTheArchive(t *testing.T) {
	ctx, _, entry := promCmdEnv(t)
	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)
	require.NoError(t, err)

	out, err := runPromCmd(t, ctx, promStopCmd, promTestRunID)

	require.NoError(t, err)
	assert.Equal(t, "Stopped and removed argus-prom-1e72eebe\n", out)
	assert.NoDirExists(t, filepath.Join(promDataRoot(), promTestRunID))
	assert.FileExists(t, filepath.Join(entry, promCmdArchive))
}

func TestPromStartAndStop_RunTheEngineFromTheEnv(t *testing.T) {
	ctx, state, _ := promCmdEnv(t)
	t.Setenv(promEngineEnv, "podman")

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)
	require.NoError(t, err)
	_, err = runPromCmd(t, ctx, promStopCmd, promTestRunID)
	require.NoError(t, err)

	log := engineLog(t, state)
	assert.Contains(t, log, "podman run -d --name argus-prom-1e72eebe ")
	assert.Contains(t, log, "podman rm -f argus-prom-1e72eebe")
	assert.NotContains(t, log, "docker ")
}

func TestRootlessPodman_ReadsTheEngineInfo(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)
	t.Setenv("FAKE_ENGINE_ROOTLESS", "1")

	assert.True(t, rootlessPodman(ctx, "podman"))
}

func TestRootlessPodman_IsFalseWhenInfoFails(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)

	assert.False(t, rootlessPodman(ctx, "docker"))
}

func TestPromStart_ReportsAMissingEngine(t *testing.T) {
	ctx, _, _ := promCmdEnv(t)
	t.Setenv(promEngineEnv, "argus-no-such-engine")

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.ErrorContains(t, err, promEngineEnv+"=argus-no-such-engine")
}

func TestPromStart_FailedRunRemovesTheRunNetwork(t *testing.T) {
	ctx, state, _ := promCmdEnv(t)
	t.Setenv("FAKE_ENGINE_RUN_FAILS", "1")

	_, err := runPromCmd(t, ctx, promStartCmd, promTestRunID)

	require.Error(t, err)
	assert.Contains(t, engineLog(t, state), "docker network create argus-mon-1e72eebe")
	assert.NoFileExists(t, filepath.Join(state, "n", "argus-mon-1e72eebe"))
}
