#!/usr/bin/env bash
# Build the image and prove it works: config check and the whole test suite run inside it.
set -euo pipefail
cd "$(dirname "$0")/.."
docker build --target runtime -t cadence:ci .
docker build --target test -t cadence:ci-test .
docker run --rm -e CADENCE_ENV=test cadence:ci config check
docker run --rm cadence:ci-test -q
echo "Image builds, config is valid, tests pass inside the image."
