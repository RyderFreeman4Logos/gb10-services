#!/usr/bin/env bash
# Assemble only the reviewed text layer. Do not copy the Guard credential,
# local model files, or unrelated worktree contents into the release.
set -euo pipefail
umask 077
source_dir=$(cd "$(dirname "$0")" && pwd)
shared=$(cd "$source_dir/../qwen4-35b-a3b-unbound-nvfp4" && pwd)
[[ $# == 1 && $1 == /* && ! -e $1 && ! -L $1 ]]
mkdir -m700 "$1"
cd "$1"
cp "$source_dir"/{97-aeon4-shared.conf.in,shared_util.py,shared_guard.py,96-aeon4-v035.conf.in,95-aeon4.conf.in,95-aeon4-bridge.conf.in,accept.py,patch_responses.py,trial.py,verify_artifacts.py,artifacts.lock.json,cutover.sh} .
cp "$source_dir"/../inkling-2-mini-unbound-sglang/text-compat/inkling_bridge.py .
cp "$source_dir"/../../scripts/gb10_thermal.py .
cp "$shared"/{admission_probe.py,check-quality.py,compare-quality.py,long_context.py,qualify.py,tune.py,verify_scope.py} .
# Give the new image its own verifier. The old one remains bound to 0.33.
image=$(awk '/--entrypoint vllm ghcr.io/ {print $3}' 96-aeon4-v035.conf.in)
[[ $image =~ ^ghcr.io/aeon-7/aeon-vllm-ultimate@sha256:[0-9a-f]{64}$ ]]
sed "s|^AEON_IMAGE = .*|AEON_IMAGE = \"$image\"|" verify_scope.py > verify_scope_035.py
sha256sum -- * >release.sha256
sha256sum --check --strict --quiet release.sha256
