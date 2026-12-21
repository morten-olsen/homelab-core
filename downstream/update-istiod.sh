#!/usr/bin/env bash
# Extract the pinned upstream chart, retaining the traffic policy subresource.
set -euo pipefail
cd "$(dirname "$0")"
git diff --quiet -- istiod/ && git diff --cached --quiet -- istiod/ || { echo "Commit local chart edits first" >&2; exit 1; }
version=1.32.2
digest=a9dac4cecc539a40783b896ddca99f91de4293215a18ecab29aa09c64381c3c5
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
helm pull --repo https://blob.istio.io/istio-release/charts istiod --version "$version" -d "$tmp"
file="$tmp/istiod-$version.tgz"
echo "$digest  $file" | sha256sum --check
tar xzf "$file" -C "$tmp"
role="$tmp/istiod/templates/clusterrole.yaml"
test "$(grep -c '^    - xbackends/status$' "$role")" = 1
grep -qx '    - xbackendtrafficpolicies/status' "$role"
sed -i '/^    - xbackends\/status$/d' "$role"
curl -fsSL "https://raw.githubusercontent.com/istio/istio/$version/LICENSE" -o "$tmp/istiod/LICENSE"
helm lint "$tmp/istiod"
if [[ -d istiod ]]; then mv istiod "$tmp/previous"; fi
mv "$tmp/istiod" .
