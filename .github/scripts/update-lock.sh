#!/usr/bin/env bash
# Regenerate docker/requirements-docker.txt with the newest versions pyproject.toml and
# requirements-docker.in allow, in the Docker base image (same Python, same platform), as
# DEVELOPMENT.md describes. Dependabot can't do this: it compiles the lock without
# pyproject.toml and drops the app's own dependencies.
#
# When something changed: commit to the branch $BRANCH (one branch, replaced each week),
# start the Tests workflow on it, and open a pull request. If GitHub doesn't let Actions
# open pull requests (repository setting), open an issue with a link to the branch instead.
#
# Usage: update-lock.sh   (needs git, gh, docker; GH_TOKEN, GITHUB_REPOSITORY)
set -euo pipefail

BRANCH=deps/lock-update
LOCK=docker/requirements-docker.txt

# the base image exactly as the Dockerfile pins it (tag and digest)
image=$(sed -n 's/^FROM \(mcr\.microsoft\.com\/playwright\/python:[^ ]*\).*/\1/p' docker/Dockerfile | head -n 1)
[ -n "$image" ] || { echo "no Playwright base image in docker/Dockerfile" >&2; exit 1; }

docker run --rm -v "$PWD":/src -w /src --user "$(id -u):$(id -g)" -e HOME=/tmp --entrypoint sh "$image" -c '
  pip install -q --target /tmp/pt pip-tools && PYTHONPATH=/tmp/pt python -m piptools compile --upgrade \
    --generate-hashes --allow-unsafe --strip-extras --quiet \
    --output-file docker/requirements-docker.txt pyproject.toml docker/requirements-docker.in'

if git diff --quiet -- "$LOCK"; then
  echo "The lock file is up to date."
  exit 0
fi

changes=$(git diff -U0 -- "$LOCK" | sed -n 's/^\([-+]\)\([A-Za-z0-9._-]*\)==\([^ ]*\).*/\1 \2 \3/p' \
  | awk '$1=="-"{old[$2]=$3} $1=="+"{new[$2]=$3} END{for (p in new) printf "- `%s` %s → %s\n", p, (p in old ? old[p] : "neu"), new[p]; for (p in old) if (!(p in new)) printf "- `%s` %s entfernt\n", p, old[p]}' \
  | sort)
echo "$changes"

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git switch -C "$BRANCH"
git commit -q -m "Update the pinned dependencies of the Docker image" -- "$LOCK"
git push -q --force origin "$BRANCH"

# a push with the workflow's own token starts no workflow; a dispatch does
gh workflow run tests.yml --ref "$BRANCH"

body=$(cat <<TEXT
Weekly update of \`$LOCK\`, generated in the base image \`${image%@*}\`:

$changes

The Tests workflow was started on this branch; its checks show up here. The branch is
replaced by next week's run, so merge or close this one first.
TEXT
)

if [ -n "$(gh pr list --head "$BRANCH" --state open --json number --jq '.[].number')" ]; then
  echo "The pull request for $BRANCH is open already: updated by the push."
elif ! gh pr create --base main --head "$BRANCH" --title "Update the pinned dependencies of the Docker image" --body "$body"; then
  # Actions may not open pull requests here (Settings → Actions → Workflow permissions)
  title="Docker dependencies: an update is ready"
  if [ -z "$(gh issue list --state open --search "in:title \"$title\"" --json number --jq '.[].number')" ]; then
    gh issue create --title "$title" --body "$body

Open the pull request: https://github.com/$GITHUB_REPOSITORY/compare/main...$BRANCH?expand=1"
  fi
fi
