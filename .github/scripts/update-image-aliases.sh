#!/usr/bin/env bash
# Point every alias tag of the image at the newest published version it covers:
#   :X and :X.Y  the highest stable release in that line whose image was published
#   :latest      the release GitHub marks as "Latest"
#
# Usage: update-image-aliases.sh IMAGE   (needs gh, jq, docker buildx)
#
# Runs one at a time (the workflow's docker-aliases concurrency group). GitHub keeps only
# one pending job per group and cancels older pending ones, so a run can't rely on the
# run for its own release happening: each run reconciles *all* aliases from the full
# list of releases. Whichever run comes last therefore leaves every alias right, and a
# fix for an older line (v1.1.5 after v1.2.0) can't move an alias backwards.
set -euo pipefail

image="$1"

# stable (not draft, not pre-release) semver releases, oldest to newest version
stable=$(gh api "repos/$GITHUB_REPOSITORY/releases" --paginate \
  | jq -r '.[] | select((.draft or .prerelease) | not) | .tag_name' \
  | sed 's/^v//' | { grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' || true; } | sort -V)

published() {   # 0: the image of version $1 exists, 1: it doesn't; stops on other errors
  local out
  if out=$(docker buildx imagetools inspect "$image:$1" 2>&1 > /dev/null); then
    return 0
  fi
  if grep -qiE 'not found|manifest unknown' <<< "$out"; then
    return 1
  fi
  echo "::error::Could not check $image:$1: $out" >&2
  exit 2
}

newest_published_in() {   # newest stable version starting with "$1." that has an image
  local version
  for version in $({ grep -E "^${1//./\\.}\." <<< "$stable" || true; } | sort -rV); do
    if published "$version"; then
      echo "$version"
      return 0
    else
      status=$?
      [ "$status" -eq 1 ] || exit "$status"
    fi
  done
}

point() {       # point :$1 at the published image of version $2
  local alias="$1" target="$2"
  if [ -z "$target" ]; then
    echo ":$alias - no published stable release yet, left unchanged"
  else
    docker buildx imagetools create --tag "$image:$alias" "$image:$target"
    echo ":$alias -> $target"
  fi
}

# every major line (X) and minor line (X.Y) that has a stable release; a release
# whose image was never published (failed build or check) is passed over
for line in $(cut -d. -f1 <<< "$stable" | sort -un) $(cut -d. -f1,2 <<< "$stable" | sort -uV); do
  target=$(newest_published_in "$line")
  point "$line" "$target"
done

# :latest follows GitHub's "Latest" release only; if its image isn't there (yet), keep :latest
latest=""
if latest_tag=$(gh api "repos/$GITHUB_REPOSITORY/releases/latest" --jq .tag_name 2> /dev/null); then
  latest="${latest_tag#v}"
fi
if [ -n "$latest" ] && ! published "$latest"; then
  echo ":latest - image $latest isn't published yet; a later run sets it"
else
  point latest "$latest"
fi
