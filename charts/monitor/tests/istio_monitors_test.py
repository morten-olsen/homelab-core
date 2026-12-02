"""Validate discovery and sample filtering for the gateway's agent endpoint."""
import json
from pathlib import Path
import re
import subprocess

chart = Path(__file__).resolve().parents[1]
output = subprocess.check_output([
    "helm", "template", "monitor", str(chart), "--namespace", "monitoring",
    "--show-only", "templates/istio-monitors.yaml"
], text=True)
documents = subprocess.check_output(
    ["yq", "-o=json", "-I=0", "."], input=output, text=True
)
objects = [json.loads(line) for line in documents.splitlines()]
monitor, = [obj for obj in objects if obj["kind"] == "PodMonitor"]
assert monitor["metadata"]["namespace"] == "monitoring"
spec = monitor["spec"]
assert spec["namespaceSelector"] == {"matchNames": ["istio-ingress"]}
assert spec["selector"] == {"matchLabels": {"app": "gateway"}}
assert len(spec["podMetricsEndpoints"]) == 1, "Scrape merged metrics once; avoid the sidecar-intercepted 15090 endpoint"
agent, = spec["podMetricsEndpoints"]
assert agent["port"] == "http-envoy-prom", "Discover one declared port per gateway"
assert agent["path"] == "/stats/prometheus" and agent["interval"] == "15s"
rewrite, = agent["relabelings"]
assert rewrite["sourceLabels"] == ["__address__"]
assert rewrite["targetLabel"] == "__address__"
assert rewrite["replacement"] == "${1}:15020"
match = re.fullmatch(rewrite["regex"], "10.42.0.93:15090")
assert match and match.group(1) == "10.42.0.93", "Use the pod IP, not a Service or admin port"
drop, = agent["metricRelabelings"]
assert drop["sourceLabels"] == [
    "__name__", "source_workload", "destination_workload_namespace", "destination_workload"
]
assert drop["action"] == "drop" and set(drop) == {"sourceLabels", "regex", "action"}
for metric in ["istio_request_messages_total", "istio_response_messages_total"]:
    for workload in ["netbird-management", "netbird-signal"]:
        assert re.fullmatch(drop["regex"], f"{metric};gateway;prod;{workload}")
# Preserve useful gateway families and these counters for every other workload.
for metric in ["waf_filter_tx_total", "istio_agent_wasm_cache_entries",
               "istio_requests_total", "istio_request_duration_milliseconds_bucket",
               "istio_request_bytes_sum", "istio_response_bytes_sum", "envoy_server_uptime"]:
    assert not re.fullmatch(drop["regex"], f"{metric};gateway;prod;netbird-management")
for identity in ["istio_request_messages_total;other;prod;netbird-management",
                 "istio_response_messages_total;gateway;staging;netbird-signal",
                 "istio_request_messages_total;gateway;prod;other",
                 "istio_request_messages_total;gateway;prod;netbird-management-extra"]:
    assert not re.fullmatch(drop["regex"], identity)
assert {obj["kind"] for obj in objects} == {"PodMonitor", "ServiceMonitor"}
print("ok: a single merged gateway scrape avoids sidecar interception and retains WAF transactions")

# gRPC streams on private/public listeners can otherwise export the same
# identity twice. Retain the producer labels; the scrape filter is limited to NetBird.
output = subprocess.check_output([
    "helm", "template", "monitor", str(chart), "--namespace", "monitoring",
    "--show-only", "templates/gateway-telemetry.yaml"
], text=True)
documents = subprocess.check_output(
    ["yq", "-o=json", "-I=0", "."], input=output, text=True
)
telemetry, = [json.loads(line) for line in documents.splitlines()]
assert telemetry["apiVersion"] == "telemetry.istio.io/v1"
assert telemetry["kind"] == "Telemetry"
assert telemetry["metadata"]["namespace"] == "istio-ingress"
assert telemetry["metadata"]["name"] == "gateway-grpc-message-identity"
assert telemetry["spec"]["selector"] == {"matchLabels": {"app": "gateway"}}
metrics, = telemetry["spec"]["metrics"]
assert metrics["providers"] == [{"name": "prometheus"}]
assert {rule["match"]["metric"] for rule in metrics["overrides"]} == {
    "GRPC_REQUEST_MESSAGES", "GRPC_RESPONSE_MESSAGES"
}
assert len(metrics["overrides"]) == 2
for rule in metrics["overrides"]:
    assert rule == {
        "match": {"metric": rule["match"]["metric"]},
        "tagOverrides": {
            "gateway_listener_port": {"value": "string(destination.port)"}
        }
    }, "Retain all counters and labels; add only a bounded listener-port dimension"
assert set(telemetry["spec"]) == {"selector", "metrics"}
print("ok: gateway gRPC message counters retain their private/public listener identity")
