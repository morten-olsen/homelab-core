# Monitoring

The monitoring stack runs in the `monitoring` namespace and is managed by the `charts/monitor` Helm chart, deployed via ArgoCD.

## Stack

| Component | Purpose |
|---|---|
| **Prometheus** (kube-prometheus-stack) | Metrics collection, rule evaluation |
| **Alertmanager** | Alert routing and deduplication |
| **Grafana** | Dashboards (private, at `grafana.olsen.cloud`) |
| **Blackbox Exporter** | HTTP health probes for internal services |
| **node-exporter hwmon** | Host CPU, NVMe, DIMM, board, and thermal-zone temperature metrics |

## Alert routing

All alerts flow through Alertmanager, which currently has no push receiver: every route ends at the `null` receiver, so alerts are visible only in Alertmanager and Grafana.

The former `ntfy-alertmanager` bridge was removed because it could not deliver (ntfy rejected it with 403) and its failures fed `AlertmanagerFailedToSendAlerts`. Push delivery is to be redesigned separately.

## Falco workload exceptions

`charts/core/values.yaml` appends exceptions to individual Falco rules.
HOMEIT-540 excludes only the expected FlareSolverr ChromeDriver execution from
**Drop and execute new binary in container**, using one tuple of equalities:

| Field | Required value |
|---|---|
| Namespace / container | `prod-containarr` / `flaresolverr` |
| Image repository | `ghcr.io/flaresolverr/flaresolverr` |
| Image tag reported by Falco | `cd2872fa4a3e0bb10acee4063771adeba71feb8bf75311dd481a7a1ce3c32d36` |
| Executable / process | `/app/chromedriver` / `chromedriver` |
| Parent / grandparent | `python` / `dumb-init` |
| UID | `1000` |

The current containerd sensor reports the image **config digest** as
`container.image.tag`; this is not a mutable `latest` allowance. That config was
verified under pinned image index
`sha256:c80ae007ce2ccdcd217a12426e4f039ef763ff90738c808d38810c3e59323767`.
Missing or changed metadata and image upgrades do not match this exception.
Review image provenance and driver handling before updating the tuple.
Other executables, identities and Falco rules retain their existing coverage.

HOMEIT-538 correlated all five retained executions with successful browser
requests and verified that this image's vendored `undetected_chromedriver`
patches its bundled driver in place at startup. That explains its writable
overlayfs executable. This exception is not an integrity check: malicious
replacement of the driver matching every field would also be excluded from
this rule. Live byte comparison remains tracked in HOMEIT-528.

Before deployment, run `scripts/ci/validate-charts.sh` and compile the rendered
custom rules with Falco 0.45.2 and container plugin 0.7.6. After an approved
GitOps push, verify the reconciled `falco-rules` ConfigMap, sensor readiness
and rule-loading logs, then correlate a normal FlareSolverr request with the
absence of a new matching drop-and-execute event. Native rule compilation alone
does not prove live event suppression.

## Custom alert rules

Defined in `charts/monitor/templates/prometheus-rules.yaml`. These replace or supplement noisy defaults with homelab-appropriate thresholds and patience windows.

### Node
- **NodeIOPressure** — full I/O stalls >10% over 1m, sustained 30s → warning.
  Inspect NVMe and CI disk writes and reduce CI concurrency if services stall.
- **NodeDiskWarning** — root or CI FS <15% free for 5m → warning
- **NodeDiskCritical** — root or CI FS <5% free for 5m → critical
- **NodeMemoryPressure** — memory >90% for 15m → warning
- **NodeHighLoad** — load15 >6 for 15m → warning

### Pods
- **PodCrashLooping** — >3 restarts in 15m, sustained 15m → critical
- **PodStuckNotReady** — running but not ready for 30m → warning

### Storage
- **PVCAlmostFull** — PVC <15% free for 5m → warning
- **PVCFull** — PVC <3% free for 5m → critical

### HTTP probes
- **ServiceDown** — HTTP probe failing for 3m → critical
- **ServiceSlowResponse** — probe >5s for 10m → warning

## Disabled default rules

Several kube-prometheus-stack defaults are disabled as they don't apply to a single-node k3s cluster or produce constant noise:

| Disabled | Reason |
|---|---|
| `kubeProxy` rule group | k3s has no kube-proxy pod |
| `kubeSchedulerAlerting/Recording` groups | k3s embeds the scheduler |
| `KubeControllerManagerDown` | k3s embeds the controller manager |
| `KubeSchedulerDown` | k3s embeds the scheduler |
| `KubeProxyDown` | k3s has no kube-proxy pod |
| `CPUThrottlingHigh` | Fires constantly on JVM/interpreted workloads, not actionable |
| `KubePodNotReady` | Replaced by `PodStuckNotReady` with a 30m patience window |

## HTTP probing (Blackbox Exporter)

`charts/monitor/templates/blackbox-probes.yaml` defines two `Probe` CRDs that tell Prometheus to run HTTP checks via the Blackbox Exporter every 60 seconds against internal cluster services.

**Platform services** (`probe_group=platform`): argocd, grafana, alertmanager, pihole, ntfy

**Application services** (`probe_group=application`): jellyfin, jellyfin-kids, immich, home-assistant, vaultwarden, mealie, homebox, miniflux, n8n, forgejo, audiobookshelf, komga, readeck, vikunja

All probes target internal ClusterIP services (`*.svc.cluster.local`), not external URLs. This tests that the application is running, independent of Istio gateway health.

The `ServiceDown` and `ServiceSlowResponse` alert rules fire on `probe_success == 0` and `probe_duration_seconds > 5` respectively, routing through the same Alertmanager pipeline as infrastructure alerts.

## Configuration

To add a new HTTP probe target, add the internal service URL to the appropriate list in `charts/monitor/templates/blackbox-probes.yaml`.

To change alert thresholds or add new rules, edit `charts/monitor/templates/prometheus-rules.yaml`.

## Host thermal dashboard

`charts/monitor/templates/grafana-dashboard-host-thermals.yaml` defines the
**Homelab Host Thermals** dashboard from existing node-exporter metrics. It uses
`node_hwmon_temp_celsius`, `node_hwmon_temp_crit_celsius`,
`node_thermal_zone_temp`, and `node_boot_time_seconds` to trend CPU, NVMe, DIMM,
board/WMI, and ACPI thermal-zone readings alongside reboot markers.

The ACPI thermal zone includes the known bogus Gigabyte reading documented in the
stability investigation; use the dashboard for trend/correlation, not as proof
that the bogus ACPI critical threshold is real.

## Gateway WASM health

`charts/monitor/templates/istio-monitors.yaml` uses one merged scrape of the
gateway's pod IP on 15020 `/stats/prometheus`. The existing `istio-gateway`
PodMonitor retains its `app=gateway` selector and `istio-ingress` scope. No
Service, public route, admin endpoint, RBAC grant or gateway pod change is added.

The gateway declares only `http-envoy-prom` (15090). The PodMonitor discovers
that single port and relabels `__address__` to 15020. `portNumber: 15020` would
drop the target because that port is undeclared. This address is reachable from
Prometheus's config-reloader container with its BusyBox HTTP client.

Runtime verification found a trap: Prometheus has a native Istio sidecar, which
captures outbound traffic to 15090 and serves its own statistics. The old
15090 target was `up=1`, but its Istio series identified the Prometheus workload,
not the gateway. From the same container, gateway-IP:15020/stats/prometheus
returns the real gateway's `waf_filter_tx_total` and agent WASM health. Using the
merged endpoint once retains gateway Envoy, Coraza and agent statistics without
double scraping. Verify the source workload/transaction counter as well as `up`.

Use `up{job="monitoring/istio-gateway",instance=~".*:15020"}` for scrape health.
Module metrics include (fetch/conversion series may be absent before an attempt):

- `istio_agent_wasm_cache_entries`
- `istio_agent_wasm_remote_fetch_count`, grouped by `result`
- `istio_agent_wasm_config_conversion_count`, grouped by `result`

Coraza 0.6.0 exposes `waf_filter_tx_total`, an unlabeled transaction counter,
not the ticket's assumed `wasmcustom_coraza_*` family. It does not attach the
configured owner/identifier labels to that total. Use the PodMonitor's pod/job
labels. Discover other series from runtime before adding dashboard queries;
rule logs are not interchangeable with interruption metrics in DetectionOnly.
The [0.6.0 metrics implementation](https://github.com/corazawaf/coraza-proxy-wasm/blob/0.6.0/wasmplugin/metrics.go)
provides transaction and actual-interruption counters, not an anomaly histogram
or per-rule detection counter. Review sanitized rule-log counts for false
positives; do not present absent interruption series as a would-block count.

Scrape health and successful fetching do not prove request inspection. Follow
the [WAF runtime checks](networking.md#controlled-inspection-check), compare
per-port transaction and sanitized rule-log deltas, then confirm retention in
Prometheus. Keep rule counts aggregate; never put request/audit content in
metric labels or panels. Retention is 30 days or 50GiB, whichever removes data
first. Burn-in starts only after public-positive/private-negative inspection
and retained telemetry are verified; the initial deployment's elapsed time is
not evidence of this.

### Coraza detection-only dashboard

**Homelab Coraza — Detection only** (`homelab-coraza`) is provisioned by
`templates/grafana-dashboard-coraza.yaml` through the existing dashboard sidecar.
It uses the existing private Grafana and Prometheus datasource, with a UTC,
last-24-hours default and one-minute refresh. No collector, service, exposure,
credential or WAF configuration is added.

The persistent notice states DetectionOnly/FAIL_OPEN and incomplete application
checks. It is a configuration reference, not a live engine-mode sensor. Activity
uses `waf_filter_tx_total`; initialization uses agent cache/fetch/conversion
metrics. Neither successful scraping nor a fetched module proves inspection of
every request. An observed idle rate is distinct from missing data.

The instant table is a snapshot **at the selected range end**, normally now.
It starts from fresh `kube_pod_info`, requires an available inventory collector,
and matches each current pod IP to its actual `:15020` target. Departed targets
and old IPs cannot supply current success. Down/missing scrapes make module and
transaction evidence Unknown; missing metrics on a successful scrape are Missing
or Not observed. Unlisted fetch/conversion result types are not proven zero
errors. Counts are since the current proxy start, including container restarts.
An empty table means pod coverage is unknown, not that every pod is healthy.

UI freshness checks use 30 seconds for the 15-second gateway source and 90
seconds for the 30-second inventory source. They prevent stale success in the
snapshot; they do **not** define an accepted retained-coverage gap tolerance.
Historical RSS/CPU/restart views retain departed pods, use name-stable colours
and do not connect null gaps or replace missing samples with zero. Request
latency is gateway-wide, including private traffic and long-lived HTTP101/gRPC;
it is not a public-request SLO or WAF overhead measurement. Derived rates can
bridge collection gaps and do not certify continuous coverage.

Rule-hit rankings, anomaly distributions and would-block counts are shown as
unavailable rather than fabricated charts. The duplicate message counters are
filtered for NetBird at scrape time; affected counters are not used by this
dashboard. Links
lead to the controlled runtime procedure and sanitized task evidence, never raw
requests or audit records.

`tests/coraza_dashboard_test.py` exercises the rendered PromQL with promtool
fixtures for missing/down targets, missing modules, observed error results,
inventory failure, IP rollover, counter reset and idle/absent traffic. Run it
through `tests/render.sh` or the full `scripts/ci/validate-charts.sh` gate.

### Gateway duplicate message timestamps

HOMEIT-431 traced `PrometheusDuplicateTimestamps` to four conflicting samples
per gateway scrape: `istio_request_messages_total` and
`istio_response_messages_total`, each for NetBird management and signal. Each
pair had identical labels and different counter values in both the merged
15020 endpoint and Envoy's direct 15090 endpoint. A single healthy target did
not prove that every sample was retained. Changing scrape ports or timestamps
would not repair this exporter output.

`templates/gateway-telemetry.yaml` adds `gateway_listener_port` to only those
two metric families through the [Istio Telemetry API](https://istio.io/latest/docs/reference/config/telemetry/),
using `string(destination.port)`. The Telemetry resource
selects `app=gateway` in `istio-ingress`; it does not change mesh-wide metrics.
The label is the downstream local listener port, bounded by configured
listeners (currently private 80/443 and public 18080/18443), rather than a
request path, client address or connection ID. Existing queries that sum across
listeners still work. No samples or alerts are disabled.

A temporary live diagnostic confirmed xDS applied the two overrides, and
nonexistent gRPC methods returned `UNIMPLEMENTED` through private TLS 443 and
public TLS 18443. Newly generated message counters were retained as distinct
listener-labeled identities. Old listener/stream scopes continued to expose
unlabeled conflicting counters; this diagnostic alone did not clear the alert
or prove an upstream allocator fix. Remove temporary diagnostic resources when
finished, and make the retained configuration through GitOps.

The December 2 follow-up found collisions even with `gateway_listener_port`:
eight conflicting identities (two metric families, two NetBird workloads, two
TLS listeners) on both 15020 and 15090. Listener labeling alone is insufficient.
The gateway PodMonitor therefore drops only these two message-counter families
when `source_workload=gateway`, `destination_workload_namespace=prod` and
`destination_workload` is `netbird-management` or `netbird-signal`. This loses
message-count telemetry for those workloads, including any nonconflicting
samples in that scope; it preserves all other workloads and metric families.
Before applying this filter, the 35 provisioned Grafana dashboard ConfigMaps,
237 live Prometheus rules and application GitOps sources had no consumers of
these counters; Prometheus had no remote-write destinations. Gateway latency,
request/response bytes, Envoy, WAF transaction and agent health remain scraped.
No gateway restart, data deletion or alert suppression is needed.

When reconsidering this filter, first verify an exporter repair against the
entire raw merged payload; listener labels alone do not prove unique identities.
After reconciliation, require no increase in
`prometheus_target_scrapes_sample_duplicate_timestamp_total` over the full
five-minute rule lookback, no new ingest warnings, healthy gateway targets and
no active `PrometheusDuplicateTimestamps` in Prometheus or Alertmanager.
