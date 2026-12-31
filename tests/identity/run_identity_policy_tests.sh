#!/bin/sh
# Isolated Git identity-policy regression tests. Does not touch the real remote.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
WORKDIR=$(mktemp -d)
trap 'rm -rf "$WORKDIR"' EXIT

pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1" >&2; exit 1; }
blocked() { echo "BLOCKED: $1"; }

make_repo() {
  dest=$1
  mkdir -p "$dest"
  git -C "$dest" init -b main >/dev/null
  git -C "$dest" config user.name echelong
  git -C "$dest" config user.email 186010546+echelong@users.noreply.github.com
  git -C "$dest" config user.useConfigOnly true
  mkdir -p "$dest/scripts" "$dest/.githooks"
  cp "$ROOT/scripts/git_identity.py" "$dest/scripts/git_identity.py"
  cp "$ROOT/.githooks/prepare-commit-msg" "$dest/.githooks/prepare-commit-msg"
  cp "$ROOT/.githooks/commit-msg" "$dest/.githooks/commit-msg"
  cp "$ROOT/.githooks/pre-commit" "$dest/.githooks/pre-commit"
  cp "$ROOT/.githooks/pre-push" "$dest/.githooks/pre-push"
  chmod +x "$dest/.githooks/"* "$dest/scripts/git_identity.py"
  git -C "$dest" config core.hooksPath .githooks
}

commit_file() {
  repo=$1
  name=$2
  message=$3
  echo "$name" > "$repo/$name"
  git -C "$repo" add "$name"
  git -C "$repo" commit -m "$message" >/dev/null
}

# PASS: normal echelong commit
REPO="$WORKDIR/normal"
make_repo "$REPO"
commit_file "$REPO" ok.txt "Add a clean file"
AUTHOR=$(git -C "$REPO" log -1 --format='%an <%ae>')
COMMITTER=$(git -C "$REPO" log -1 --format='%cn <%ce>')
[ "$AUTHOR" = "echelong <186010546+echelong@users.noreply.github.com>" ] || fail "normal commit author"
[ "$COMMITTER" = "echelong <186010546+echelong@users.noreply.github.com>" ] || fail "normal commit committer"
pass "Normal echelong commit"

# PASS: clean echelong push
REMOTE="$WORKDIR/remote.git"
git init --bare -b main "$REMOTE" >/dev/null
git -C "$REPO" remote add origin "$REMOTE"
git -C "$REPO" push origin main >/dev/null
pass "Clean echelong push"

expect_blocked_commit() {
  label=$1
  repo=$2
  message=$3
  echo blocked > "$repo/blocked.txt"
  git -C "$repo" add blocked.txt
  if git -C "$repo" commit -m "$message" >/dev/null 2>"$WORKDIR/err.txt"; then
    fail "$label was not blocked"
  fi
  blocked "$label"
}

# prepare-commit-msg strips Codebuff attribution, then commit succeeds cleanly.
REPO2="$WORKDIR/strip"
make_repo "$REPO2"
echo strip > "$REPO2/strip.txt"
git -C "$REPO2" add strip.txt
git -C "$REPO2" commit -m "$(cat <<'EOF'
Keep the human description

Generated with Codebuff
Co-Authored-By: Codebuff <noreply@codebuff.com>
EOF
)" >/dev/null
BODY=$(git -C "$REPO2" log -1 --format=%B)
echo "$BODY" | grep -qi codebuff && fail "Codebuff attribution survived prepare-commit-msg"
pass "prepare-commit-msg strips Codebuff attribution"

# BLOCKED cases that remain after stripping, or identity failures.
# commit-msg still rejects Claude attribution if stripping is bypassed.
REPO3="$WORKDIR/claude"
make_repo "$REPO3"
echo claude > "$REPO3/claude.txt"
git -C "$REPO3" add claude.txt
if git -C "$REPO3" -c core.hooksPath=/dev/null commit -m "$(cat <<'EOF'
Human text

Co-Authored-By: Claude Opus <noreply@anthropic.com>
EOF
)" >/dev/null; then
  :
fi
# Now simulate commit-msg on that message file.
printf '%s\n' "Human text" "" "Co-Authored-By: Claude Opus <noreply@anthropic.com>" > "$WORKDIR/claude.msg"
if python3 "$ROOT/scripts/git_identity.py" check-message "$WORKDIR/claude.msg" >/dev/null 2>&1; then
  fail "Claude co-author attribution was not blocked"
fi
blocked "Claude co-author attribution"

printf '%s\n' "Human text" "" "Co-Authored-By: Codebuff <noreply@codebuff.com>" > "$WORKDIR/codebuff.msg"
if python3 "$ROOT/scripts/git_identity.py" check-message "$WORKDIR/codebuff.msg" >/dev/null 2>&1; then
  fail "Codebuff co-author attribution was not blocked"
fi
blocked "Codebuff co-author attribution"

printf '%s\n' "Human text" "" "Co-Authored-By: Cursor Agent <agent@cursor.com>" > "$WORKDIR/other.msg"
if python3 "$ROOT/scripts/git_identity.py" check-message "$WORKDIR/other.msg" >/dev/null 2>&1; then
  fail "Other AI attribution was not blocked"
fi
blocked "Other AI attribution"

# Unauthorized author / committer
REPO4="$WORKDIR/badauthor"
make_repo "$REPO4"
git -C "$REPO4" config user.name "NotEchelong"
echo x > "$REPO4/x.txt"
git -C "$REPO4" add x.txt
if git -C "$REPO4" commit -m "Unauthorized author" >/dev/null 2>&1; then
  fail "Unauthorized author was not blocked"
fi
blocked "Unauthorized author"

REPO5="$WORKDIR/badcommitter"
make_repo "$REPO5"
echo y > "$REPO5/y.txt"
git -C "$REPO5" add y.txt
if GIT_COMMITTER_NAME="Bot" GIT_COMMITTER_EMAIL="bot@example.com" git -C "$REPO5" commit -m "Unauthorized committer" >/dev/null 2>&1; then
  fail "Unauthorized committer was not blocked"
fi
blocked "Unauthorized committer"

# Unauthorized historical commits in a push
REPO6="$WORKDIR/history"
make_repo "$REPO6"
commit_file "$REPO6" base.txt "Base commit"
git -C "$REPO6" -c core.hooksPath=/dev/null commit --allow-empty --author="Intruder <intruder@example.com>" -m "Unauthorized historical commit" >/dev/null
REMOTE6="$WORKDIR/remote6.git"
git init --bare -b main "$REMOTE6" >/dev/null
git -C "$REPO6" remote add origin "$REMOTE6"
if git -C "$REPO6" push origin main >/dev/null 2>&1; then
  fail "Unauthorized historical commits in a push were not blocked"
fi
blocked "Unauthorized historical commits in a push"

# Reintroduction of contaminated history
REPO7="$WORKDIR/contam"
make_repo "$REPO7"
commit_file "$REPO7" clean.txt "Clean start"
git -C "$REPO7" -c core.hooksPath=/dev/null commit --allow-empty -m "$(cat <<'EOF'
Contaminated

Co-Authored-By: Codebuff <noreply@codebuff.com>
EOF
)" >/dev/null
REMOTE7="$WORKDIR/remote7.git"
git init --bare -b main "$REMOTE7" >/dev/null
git -C "$REPO7" remote add origin "$REMOTE7"
if git -C "$REPO7" push origin main >/dev/null 2>&1; then
  fail "Reintroduction of contaminated history was not blocked"
fi
blocked "Reintroduction of contaminated history"

echo "identity-policy tests complete"
