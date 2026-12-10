# ARGUS-189 — Capture one Grafana panel of a test run from the CLI

## Problem

A person or an agent triaging a test run cannot get a picture of one chart
from the run's monitoring data. Evidence for a Jira issue is usually a single
chart, such as memory or disk usage around a nemesis. What exists today:

- SCT uploads full-dashboard screenshots taken during the run. A full
  dashboard holds dozens of panels, and the chart that matters is one of them.
  SCT also captures single panels, but only the panels that the test
  configuration named before the run started.
- `argus prometheus start` brings the run's metrics back as a local
  Prometheus. It has no Grafana, so there are no dashboards and no images.
  The data can be queried as numbers, never seen as the chart that the run's
  dashboards draw.
- To look at an arbitrary metric as a time series, someone has to run their
  own Grafana or plotting tool against that Prometheus.

The `argus prometheus` commands name a run only by its UUID. A person who
holds a Jenkins job and build number, which is what a build link and most
triage threads carry, has to look the run up first.

## Who it affects

- Zeus, the triage agent, which runs `argus prometheus start` today and
  needs visual evidence it can attach to the Jira issues it files.
- Engineers who triage SCT runs and file Scylla issues with charts.
- SCT runs only: their monitor-set archive is the source of the metrics.

## Evidence

Jira ARGUS-189, "CLI option to capture a screenshot of a specific Grafana
panel (for attaching to Jira issues)", Task:

> Today ARGUS only supports full-dashboard screenshots.
> When zeus or a user needs to attach visual evidence to a Jira issue, a full
> dashboard can include too much noise. Capturing only the relevant panel would
> make the screenshot clearer, for example a memory panel or disk usage panel.

> Add a CLI option such as:
> argus grafana screenshot --dashboard <title> --panel <title>
> The CLI option must:
> Resolve the dashboard by title
> Look up the panel ID by title using substring matching
> Capture a screenshot of only that panel using Grafana's d-solo endpoint
> zeus must be able to invoke this on demand during triage.
> The resulting image must be attachable to a Jira issue as evidence.

The SCT reference, `sdcm/logcollector.py` at `215a728ae`, finds a panel in
a running Grafana by substring, through nested rows:

```python
    @staticmethod
    def _find_panel_id(panels: list, panel_title: str) -> Optional[int]:
        for panel in panels:
            title = panel.get("title") or ""
            if panel_title in title:
                return panel.get("id")
            nested = panel.get("panels", [])
            if nested:
                result = MonitoringStack._find_panel_id(nested, panel_title)
                if result is not None:
                    return result
        return None
```

The monitor-set archive that SCT uploads already carries the monitoring
stack of the run, dashboards included, next to the Prometheus snapshot.
`sdcm/logcollector.py`:

```python
        PrometheusSnapshots(name="prometheus_data"),
        MonitoringStack(name="monitoring-stack"),
        GrafanaScreenShot(name="grafana-screenshot"),
```

```python
        archive_name = os.path.join(
            monitor_base_dir, f"monitoring_data_stack_{monitor_branch}_{monitor_version}.tar.gz"
        )
        if not node.remoter.run(
            f"tar czvf '{archive_name}' --exclude='gpx_scylladb_*' -C '{monitor_base_dir}' '{monitor_install_dir_name}'",
```

The CLI starts only Prometheus from that archive. `cli/cmd/prometheus.go`:

```go
	promImage           = "docker.io/prom/prometheus:latest"
```

```go
	promStartCmd.Flags().String("run-id", "", "Run UUID (required)")
	_ = promStartCmd.MarkFlagRequired("run-id")
```

Zeus drives the run's metrics through these commands,
`runtime/.opencode/skills/metrics/SKILL.md` in the zeus repository:

```
argus prometheus start --run-id $RUN_ID   # downloads archive, starts container
argus prometheus list                     # [{container, run_id, port}]
argus prometheus stop --run-id $RUN_ID     # stop one
argus prometheus stop --all                # stop all — ALWAYS do this when done
```

## What good looks like

- One CLI call, given a run, a dashboard title and a panel title, writes a
  PNG of only that panel, drawn the way the run's own dashboards draw it.
  The time range defaults to the run's duration. The file can be attached to
  a Jira issue as it is.
- Titles match by substring, through collapsed rows, as in SCT. When several
  panels match, the caller learns which one was taken and what else matched.
- One CLI call, given a run and a PromQL expression, writes a PNG of that
  expression as a time series.
- The same run's dashboards can be opened in a browser on a local Grafana.
- Every command that takes `--run-id` also takes a Jenkins job path and build
  number. A build with several runs is refused, and the error names the runs.
- Stopping the run's Prometheus leaves no Grafana container, network or file
  behind. Every file under the CLI's cache stays owned by the user.
- Zeus needs only Docker or Podman on its host, and no browser.

## Out of scope

- Uploading the image to Jira. The caller attaches the file.
- Dashboards for runs whose archive has no monitoring stack. Those runs get
  no panel screenshot. The PromQL graph still works on them.
- Editing dashboards, or keeping changes made in the local Grafana.
- The zeus skills that will call the new commands. They live in the zeus
  repository.
