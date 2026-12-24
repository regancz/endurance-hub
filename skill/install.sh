#!/usr/bin/env bash
# Install the coaching skill as a symlink so `git pull` keeps it current.
set -euo pipefail

target="${1:-$HOME/.claude/skills}"
source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$target"
ln -sfn "$source_dir" "$target/endurance-hub-coach"

echo "installed → $target/endurance-hub-coach"
echo "data tools: MCP (daily_snapshot / wellness_range / activities) or CLI (endurance snapshot --date YYYY-MM-DD)"
