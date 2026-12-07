#!/usr/bin/env bash
set -euo pipefail
err() { echo -e "\033[1;31m[error]\033[0m $*" >&2; exit 1; }
require_env() {
  for var in "$@"; do
    [[ -z "${!var:-}" ]] && err "Required env var $var is not set." || true
  done
}
export HELLO='world'
export WORLD='hello'
echo "calling require_env..."
require_env HELLO WORLD
echo "after require_env - OK"
