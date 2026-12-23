#!/usr/bin/env bash
# Installs guitarr's Python dependencies (make install, CI and Docker), on Linux and macOS, Python 3.11 to 3.13.
#
# basic-pitch 0.4.0 asks for TensorFlow, which needs NumPy 1.x (clashing with the pinned NumPy 2.x) and
# doesn't exist for Python 3.12+ on macOS. We install it without dependencies and run its bundled ONNX
# model with onnxruntime instead (same model, different runtime), which works on every one of them.
#
# Usage: scripts/install.sh [--dev] [--deps-only]
set -euo pipefail
cd "$(dirname "$0")/.."

skip='^(basic-pitch|ruff|pytest|httpx|playwright|axe-playwright)'
project=1
for arg in "$@"; do
  case "$arg" in
    --dev) skip='^basic-pitch' ;;
    --deps-only) project=0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
grep -vE "$skip" requirements.txt > /tmp/guitarr-requirements.txt
pip install -r /tmp/guitarr-requirements.txt
pip install --no-deps basic-pitch==0.4.0
pip install "mir_eval==0.8.2" "resampy==0.4.2" "scikit-learn==1.9.1" "typing_extensions==4.16.0" "onnxruntime==1.32.0"
if [[ $project == 1 ]]; then pip install --no-deps -e .; fi
