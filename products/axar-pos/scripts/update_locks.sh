#!/bin/sh
# scripts/update_locks.sh              after a change in requirements*.txt: writes the two lock files again
# scripts/update_locks.sh --upgrade    also takes newer versions of what the listed libraries need themselves
#   requirements.lock       what a server or a till runs (deploy/selfhost/Dockerfile)
#   requirements-test.lock  the same versions, plus the tools of the tests (CI)
# Needs uv (https://docs.astral.sh/uv/). Look through the diff before committing: every line is code that will run.
set -eu
cd "$(dirname "$0")/.."
export UV_CUSTOM_COMPILE_COMMAND="scripts/update_locks.sh"
lock() { uv pip compile --quiet --universal --python-version 3.12 --generate-hashes "$@"; }
lock "$@" requirements.txt -o requirements.lock
lock "$@" -c requirements.lock requirements-e2e.txt -o requirements-test.lock
