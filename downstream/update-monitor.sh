#!/usr/bin/env bash
# Keep the patch reviewable and produce the same archive on each run.
set -euo pipefail
cd "$(dirname "$0")"
version=96.9.1
digest=509b1c02ad48cb91a69e0bb7eaf2548d02fb356e50174e30bb34f7e4d5d8eafe
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
helm pull --repo https://prometheus-community.github.io/helm-charts kube-prometheus-stack --version "$version" -d "$tmp"
file="kube-prometheus-stack-$version.tgz"
echo "$digest  $tmp/$file" | sha256sum --check
tar -xzf "$tmp/$file" -C "$tmp"
patch --batch --fuzz=0 -d "$tmp" -p0 < operator-role.patch
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --mode='u=rwX,g=rX,o=rX' -C "$tmp" -cf - kube-prometheus-stack | gzip -n > "$tmp/downstream.tgz"
helm lint "$tmp/downstream.tgz"
mv "$tmp/downstream.tgz" "monitor/charts/$file"
