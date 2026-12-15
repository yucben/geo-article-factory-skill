#!/usr/bin/env bash
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
chmod +x "$repo_root/.githooks/pre-commit"
git -C "$repo_root" config --local core.hooksPath .githooks
echo "Installed local pre-commit hook (.githooks/pre-commit) for $repo_root"
