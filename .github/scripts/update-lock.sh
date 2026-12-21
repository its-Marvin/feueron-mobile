#!/usr/bin/env bash
# Keep docker/requirements-docker.txt (everything the image installs, pinned with hashes) in step
# with pyproject.toml, docker/requirements-docker.in and the base image. Dependabot can't do this:
# it compiles the lock without pyproject.toml and drops the app's own dependencies.
#
#   update-lock.sh compile [--upgrade]
#       Runs pip-compile in the base image the Dockerfile pins (same Python, same platform). First
#       sets playwright in requirements-docker.in to the base image's version. --upgrade takes the
#       newest allowed versions, also of the tools themselves (.github/pip-tools.txt); without it
#       only what the inputs require changes. This step runs code from PyPI: the tools from
#       .github/pip-tools.txt (hashes checked) and wheels only, never a setup.py. The checkout is
#       mounted read-only, so that code can't touch .git; only the outputs are copied back.
#       Use it locally too, after changing dependencies. Needs docker.
#
#   update-lock.sh propose DIR
#       Takes the compiled files from DIR (as the compile job left them) and, if they differ,
#       commits them. On main: to the branch $BRANCH, then starts Tests and Docker image on it and
#       opens a pull request (or, where Actions may not open pull requests, an issue with a link).
#       On any other branch (a Dependabot base-image PR): to that branch, then starts the checks.
#       Runs only git and gh, never code from PyPI. Needs GH_TOKEN, GITHUB_REPOSITORY,
#       GITHUB_REF_NAME and a full clone (fetch-depth: 0).
set -euo pipefail

BRANCH=deps/lock-update
BOT_NAME="github-actions[bot]"
BOT_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
# the files compile produces, with the name they have in DIR
FILES=(
  "requirements-docker.txt:docker/requirements-docker.txt"
  "requirements-docker.in:docker/requirements-docker.in"
  "pip-tools.txt:.github/pip-tools.txt"
)
LOCK=docker/requirements-docker.txt

base_image() {
  local image
  image=$(sed -n 's/^FROM \(mcr\.microsoft\.com\/playwright\/python:[^ ]*\).*/\1/p' docker/Dockerfile | head -n 1)
  [ -n "$image" ] || { echo "no Playwright base image in docker/Dockerfile" >&2; return 1; }
  echo "$image"
}

compile() {
  local upgrade="" image version out
  case "${1:-}" in
    --upgrade) upgrade=--upgrade ;;
    "") ;;
    *) echo "usage: $0 compile [--upgrade]" >&2; exit 2 ;;
  esac
  image=$(base_image)

  # playwright follows the base image's tag (v1.66.1-noble → 1.66.1)
  version=$(sed -n 's/^[^:]*:v\([0-9][0-9.]*\)-.*/\1/p' <<<"$image")
  [ -n "$version" ] || { echo "no version in the base image's tag: $image" >&2; exit 1; }
  sed -i "s/^playwright==.*/playwright==$version/" docker/requirements-docker.in
  grep -qx "playwright==$version" docker/requirements-docker.in \
    || { echo "no playwright pin in docker/requirements-docker.in" >&2; exit 1; }

  out=$(mktemp -d)
  # shellcheck disable=SC2016  # expanded in the container
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e UPGRADE="$upgrade" \
    -v "$PWD":/src:ro -v "$out":/out --entrypoint bash "$image" -c '
    set -euo pipefail
    mkdir /tmp/w && cd /tmp/w
    tar -C /src --exclude=./.git -cf - . | tar -xf -
    pip install -q --require-hashes --no-deps --only-binary=:all: --target /tmp/pt -r .github/pip-tools.txt
    export PYTHONPATH=/tmp/pt
    compile() { python -m piptools compile $UPGRADE --no-build-isolation --generate-hashes --allow-unsafe \
      --strip-extras --quiet --pip-args=--only-binary=:all: "$@"; }
    compile --output-file .github/pip-tools.txt .github/pip-tools.in
    compile --output-file docker/requirements-docker.txt pyproject.toml docker/requirements-docker.in
    cp .github/pip-tools.txt docker/requirements-docker.txt /out/'
  cp "$out/requirements-docker.txt" docker/requirements-docker.txt
  cp "$out/pip-tools.txt" .github/pip-tools.txt
  rm -rf "$out"
  git diff --stat -- "${FILES[@]#*:}" || true
}

changes_of() {  # "- `name` old → new" for every pin that changed in the file $1
  git diff -U0 -- "$1" | sed -n 's/^\([-+]\)\([A-Za-z0-9._-]*\)==\([^ ]*\).*/\1 \2 \3/p' \
    | awk '$1=="-"{old[$2]=$3} $1=="+"{new[$2]=$3} END{for (p in new) printf "- `%s` %s → %s\n", p, (p in old ? old[p] : "new"), new[p]; for (p in old) if (!(p in new)) printf "- `%s` %s removed\n", p, old[p]}' \
    | sort
}

propose() {
  local dir=${1:?usage: $0 propose DIR} entry name path target image changes tools body
  for entry in "${FILES[@]}"; do
    name=${entry%%:*} path=${entry#*:}
    [ -f "$dir/$name" ] && [ ! -L "$dir/$name" ] || { echo "missing in $dir: $name" >&2; exit 1; }
    cp -- "$dir/$name" "$path"
  done
  if git diff --quiet -- "${FILES[@]#*:}"; then
    echo "The lock file is up to date."
    return 0
  fi
  image=$(base_image)
  changes=$(changes_of "$LOCK")
  changes=${changes:-"- no changes (only the playwright pin in requirements-docker.in or the tools)"}
  tools=$(changes_of .github/pip-tools.txt)
  echo "$changes"

  target=$GITHUB_REF_NAME
  if [ "$target" = main ]; then
    target=$BRANCH
    # never overwrite work pushed by hand to the open update branch (e.g. a code change a new
    # version needs): skip this week instead
    if git fetch -q origin "$BRANCH" 2>/dev/null \
      && [ -n "$(git log --format=%ae origin/main..FETCH_HEAD | grep -vxF "$BOT_EMAIL" || true)" ]; then
      echo "::warning::$BRANCH has commits not made by this workflow; merge or close its pull request first. Nothing was pushed."
      return 0
    fi
    git switch -q -C "$BRANCH"
  fi
  git config user.name "$BOT_NAME"
  git config user.email "$BOT_EMAIL"
  git commit -q -m "Update the pinned dependencies of the Docker image" -- "${FILES[@]#*:}"
  if [ "$target" = "$BRANCH" ]; then
    git push -q --force-with-lease origin "$BRANCH"
  else
    git push -q origin "HEAD:$target"
  fi

  # a push with the workflow's own token starts no workflow, not even for a pull request; a
  # dispatch does, and its checks show up on the pull request
  gh workflow run tests.yml --ref "$target"
  gh workflow run docker.yml --ref "$target"
  [ "$target" = "$BRANCH" ] || return 0

  body="Weekly update of \`$LOCK\`, generated in the base image \`${image%@*}\`:

$changes
${tools:+
Tools of the update itself (\`.github/pip-tools.txt\`, used from next week on):

$tools
}
The workflows Tests and Docker image were started on this branch; their checks show up here.
The branch is replaced by next week's run, so merge or close this one first."

  if [ -n "$(gh pr list --head "$BRANCH" --state open --json number --jq '.[].number')" ]; then
    echo "The pull request for $BRANCH is open already: updated by the push."
  elif ! gh pr create --base main --head "$BRANCH" --title "Update the pinned dependencies of the Docker image" --body "$body"; then
    # Actions may not open pull requests here (Settings → Actions → Workflow permissions)
    local title="Docker dependencies: an update is ready"
    if [ -z "$(gh issue list --state open --search "in:title \"$title\"" --json number --jq '.[].number')" ]; then
      gh issue create --title "$title" --body "$body

Open the pull request: https://github.com/$GITHUB_REPOSITORY/compare/main...$BRANCH?expand=1"
    fi
  fi
}

case "${1:-}" in
  compile) shift; compile "$@" ;;
  propose) shift; propose "$@" ;;
  *) echo "usage: $0 compile [--upgrade] | propose DIR" >&2; exit 2 ;;
esac
