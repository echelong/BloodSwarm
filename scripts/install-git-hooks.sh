#!/bin/sh
# Enable BloodSwarm repository-managed Git hooks on this clone.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cd "$ROOT"

if [ ! -d .git ] && [ ! -f .git ]; then
  echo "install-git-hooks: not a Git checkout: $ROOT" >&2
  exit 1
fi

chmod +x .githooks/prepare-commit-msg .githooks/commit-msg .githooks/pre-commit .githooks/pre-push
chmod +x scripts/git_identity.py scripts/install-git-hooks.sh

git config --local core.hooksPath .githooks
git config --local user.name echelong
git config --local user.email 186010546+echelong@users.noreply.github.com
git config --local user.useConfigOnly true

echo "BloodSwarm Git hooks enabled from .githooks"
echo "Author and committer identity locked to echelong <186010546+echelong@users.noreply.github.com>"
