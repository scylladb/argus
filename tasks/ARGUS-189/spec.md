# ARGUS-189 — Capture one Grafana panel of a test run from the CLI

## Overview

`argus grafana` adds a local Grafana and a grafana-image-renderer next to the
run's Prometheus container from `argus prometheus start`, on a network that
Prometheus start creates for the run. The dashboards come
from the run itself: SCT puts the scylla-monitoring tree it ran into the
monitor-set archive (`monitoring_data_stack_<branch>_<ver>.tar.gz`), and the
CLI provisions its `grafana/build/ver_<ver>/` dashboards into Grafana.
`grafana screenshot` finds a panel by dashboard and panel title, the way SCT
does, and writes the `d-solo` render as a PNG. `grafana graph` puts a PromQL
expression into a one-panel dashboard and renders that panel the same way.
Every command that takes `--run-id` also takes `--build-id` and
`--build-number`.

## Constraints

- The host needs Docker or Podman only, with no browser. Zeus runs the CLI on such a host.
- Nothing a container writes may land in the cache as another user (ARGUS-159).
- The `name=argus-prom-` filters of `prometheus list`, `stop --all` and the prune must keep matching only Prometheus containers.
- `argus prometheus` keeps its output and its flags. Zeus parses `prometheus list`.

## Design

One run gets three containers on a network of its own:

```mermaid
flowchart LR
    CLI[argus CLI] -->|127.0.0.1:random| G[argus-grafana-run8]
    G -->|http://prometheus:9090| P[argus-prom-run8]
    G -->|render request| R[argus-grender-run8]
    R -->|load d-solo page| G
    subgraph net [network argus-mon-run8]
        G
        P
        R
    end
```

- **Prometheus** start creates the run network and runs Prometheus on it under the alias `prometheus`. A running container cannot join a network later on rootless Podman, whose default network mode is `pasta`. So the network lives with Prometheus, and `grafana stop` leaves it.
- **Grafana** takes its datasource and dashboards from read-only provisioning mounts and keeps its own database inside the container. It grants anonymous Editor access, enough to save a graph dashboard, and publishes on loopback only.
- **The renderer** has no published port. Only Grafana calls it. The two share a random token (`GF_RENDERING_RENDERER_TOKEN`, `AUTH_TOKEN`), because Grafana refuses to start with the default one. The first start of the run writes it to the run directory, so a concurrent start and a replaced renderer use the same token.
- **A start** reuses every container that runs, replaces one that exited, and accepts a name conflict when a concurrent start of the same run created the container first.
- **Prometheus start** also extracts the dashboards from the monitor-set archive, which it already unpacks, into the run's data directory. They live and expire with that directory.

A screenshot, from a cold start:

```mermaid
sequenceDiagram
    participant U as caller
    participant C as argus CLI
    participant A as Argus API
    participant E as docker / podman
    participant G as Grafana
    participant R as renderer
    U->>C: grafana screenshot --build-id J --build-number N --dashboard D --panel P
    C->>A: runs of build J #N
    A-->>C: one run
    C->>E: start network and Prometheus if missing (downloads the monitor-set)
    C->>E: start renderer and Grafana if missing
    C->>G: GET /api/search?query=D
    C->>G: GET /api/dashboards/uid/{uid}
    C->>C: first panel whose title holds P, depth first
    C->>A: run start_time, end_time
    C->>G: GET /render/d-solo/{uid}/{slug}?panelId=…
    G->>R: render
    R->>G: load the panel page
    R-->>G: PNG
    G-->>C: PNG
    C-->>U: file path
```

`graph` replaces the two lookups with one `POST /api/dashboards/db` of a new
ad-hoc dashboard, `argus-adhoc-<random>`, so concurrent graphs never share
one. `grafana start` stops after the containers and prints the
Grafana URL.

Naming a run:

```mermaid
flowchart TD
    F{flags} -->|--run-id| ID[use it]
    F -->|--build-id + --build-number| B[GET runs of the build]
    B -->|one run| ID
    B -->|no run| E1[error: build has no runs]
    B -->|several runs| E2[error listing run_id and plugin of each]
```

Matching: titles match as case-insensitive substrings. The first dashboard
in search order wins. Panels are searched depth first, including the nested
`panels` of collapsed rows, and the first match wins. Every other matching
panel goes to stderr with its id and title.

| Condition | Behavior |
|---|---|
| The archive has no `monitoring_data_stack_*` | Grafana starts with no dashboards; `screenshot` fails, naming the run and pointing to `graph` |
| No dashboard or panel matches | Fail, naming the title that missed; for a panel, list the dashboard's panel titles |
| The renderer answers 5xx while it starts | Retry for up to 60 s, then fail with Grafana's body |
| Grafana's `/api/health` is not 200 within 2 min | Fail with the tail of the Grafana container log, and remove the Grafana containers |
| The run's Prometheus runs but its data dir has no dashboards (started by an older CLI, so not on the run network) | Every `grafana` command fails: stop and start Prometheus again |
| Prometheus stops (`stop`, `stop --all`, the one-hour prune), or its start fails | The run's Grafana, renderer and network go with it |
| The run has not ended: Argus sends `end_time` as the Unix epoch | The range ends now |
| The renderer exited while Grafana runs | The next command starts a new renderer with the run's token |

## Contracts

### Inputs

```text
GET /api/v1/test/{build_id}/{build_number}           # Argus: runs[].run_id, runs[].plugin_name
GET /api/v1/run/{plugin}/{run_id}                    # Argus: start_time, end_time, logs
monitor-set-*.tar.zst
  */monitoring_data_stack_{branch}_{ver}.tar.gz      # first one found
    */grafana/build/ver_{ver}/*.json                 # dashboards, top level object
    */sct_monitoring_addons/*.json                   # dashboards, or {"dashboard": {...}}
GET  /api/search?query={title}&type=dash-db          # Grafana: [].uid, [].title, [].url
GET  /api/dashboards/uid/{uid}                       # Grafana: dashboard.panels[].{id,title,type,panels}, meta.slug
POST /api/dashboards/db                              # Grafana: {dashboard, overwrite: true} -> uid, slug
GET  /render/d-solo/{uid}/{slug}?panelId={id}&from={ms}&to={ms}&width={w}&height={h}&tz=UTC&var-{name}={value}
                                                     # Grafana: image/png
```

### Outputs

The CLI surface. Each command takes `--run-id <uuid>`, or `--build-id <job
path> --build-number <n>`.

```text
argus grafana start      <run>                       # prints: Grafana running at http://localhost:<port>
argus grafana stop       <run> | --all               # removes Grafana, renderer, network; Prometheus stays
argus grafana screenshot <run> --dashboard <title> --panel <title>
                         [--from <t>] [--to <t>] [--width 1600] [--height 600]
                         [--var <name>=<value>]... [-o <file.png>]
argus grafana graph      <run> --query <PromQL> [--title <t>] [--unit <grafana unit>] [--legend <fmt>]
                         [--from <t>] [--to <t>] [--width 1600] [--height 600] [-o <file.png>]
argus prometheus start   <run>                       # unchanged otherwise
argus prometheus stop    <run> | --all               # also removes the run's Grafana side
```

`<t>` is Unix seconds, RFC 3339 or `YYYY-MM-DD`, the formats `argus run
events` takes. The default `-o` is
`./grafana-<run8>-<dashboard slug>-<panel slug>.png`, and
`./grafana-<run8>-graph-<random>.png` for `graph`, from its dashboard uid. An existing file is
overwritten. The command prints this value, as a key and value table in text
mode:

```go
type GrafanaImage struct {
	Path      string `json:"path"`
	RunID     string `json:"run_id"`
	Dashboard string `json:"dashboard"` // the matched title
	Panel     string `json:"panel"`     // the matched title
	PanelID   int    `json:"panel_id"`
	From      string `json:"from"`      // RFC 3339, UTC
	To        string `json:"to"`
}
```

The run's files in the cache, all owned by the user:

```text
~/.cache/argus-cli/prometheus/<run-id>/
  grafana/provisioning/datasources/prometheus.yaml   # name and uid "prometheus", isDefault, http://prometheus:9090
  grafana/provisioning/dashboards/argus.yaml         # file provider on /var/lib/grafana/dashboards
  grafana/dashboards/*.json
```

Container objects: `argus-prom-<run8>` (alias `prometheus`),
`argus-grafana-<run8>` and `argus-grender-<run8>` on the network
`argus-mon-<run8>`. Images: `docker.io/grafana/grafana:latest` and
`docker.io/grafana/grafana-image-renderer:latest`.

### Module API

The new package `cli/internal/grafana` does the HTTP and archive work, with
no container calls:

```go
type Panel struct {
	ID     int     `json:"id"`
	Title  string  `json:"title"`
	Type   string  `json:"type"`
	Panels []Panel `json:"panels"`
}

type Dashboard struct {
	UID    string
	Slug   string
	Title  string
	Panels []Panel
}

func IsStackArchive(name string) bool
func StackVersion(archiveName string) (string, error)
func ExtractDashboards(r io.Reader, version, dest string) (int, error)
func FindPanel(panels []Panel, title string) (match Panel, others []Panel, err error)

type Client struct{ /* base URL, http.Client */ }

func NewClient(baseURL string) *Client
func (c *Client) Health(ctx context.Context) error
func (c *Client) FindDashboard(ctx context.Context, title string) (Dashboard, error)
func (c *Client) PutAdhoc(ctx context.Context, p AdhocPanel) (Dashboard, error)
func (c *Client) Render(ctx context.Context, r RenderRequest) ([]byte, error)

type AdhocPanel struct{ Query, Title, Unit, Legend string }

type RenderRequest struct {
	UID, Slug     string
	PanelID       int
	From, To      time.Time
	Width, Height int
	Vars          map[string]string
}
```

## Risks

| Risk | Response |
|---|---|
| The renderer image is large (~1 GB), so the first pull is slow | Pulled once per host. The docs say so, and `start` shows the engine's pull progress on stderr |
| `latest` Grafana drops support for a panel type in old dashboards | Generated dashboards use only modern panel types. Pin a tag if a live check fails |
| Rootless Podman or an old Docker lacks DNS on a user network | Both have it by default (netavark, Docker user networks). Checked live on Docker 29 and rootless Podman 6.2 |
| A dashboard variable picks a value that hides the data | Grafana picks the first `cluster` itself, as the live check showed. `--var <name>=<value>` sets any variable |
| A PromQL expression in `--query` reaches Grafana as dashboard JSON | It is a JSON string field, marshalled, never templated |

## Deferred work

- Zeus calls `grafana screenshot` from its metrics skill. That change goes to the zeus repository after this one merges.
- Other test sources may ship dashboards later. `ExtractDashboards` reads a stream, so another archive layout only needs another finder.

## Decisions

- Grafana runs inside the CLI's container stack and shows the run's own dashboards from its archive, so a panel looks the same as it did during the run. (spec)
- The grafana-image-renderer container renders the panels, so the host needs no browser. (spec)
- Every command that names a run, the `prometheus` ones included, takes `--build-id` and `--build-number` as well as `--run-id`, because triage threads carry the Jenkins build. (spec)
- A build with several runs fails instead of picking one, because parallel stages have different clusters. (spec)
- Matching is case-insensitive, unlike SCT, because agents and people type titles from memory. (spec)
- The Grafana side has no TTL of its own. It lives and dies with the run's Prometheus. (spec)
- Prometheus start creates the run network, instead of Grafana start connecting a running Prometheus to it, because rootless Podman cannot connect a `pasta` container. (build)
- Time flags take the formats of `argus run events`, so the CLI has one time syntax. (build)
- Anonymous Grafana access is Editor, not Admin, so a local user cannot add a data source through it. (review)
- The renderer token lives in the run directory, not in each start, so concurrent starts agree on it. (review)
- Grafana keeps no data on the host, so its database never outlives the container and never belongs to another user. (spec)
