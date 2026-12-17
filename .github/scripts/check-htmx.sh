#!/usr/bin/env bash
# Check the vendored htmx (feueron_mobile/static/js/htmx.min.js): Dependabot and pip-audit
# don't see it.
#   - its SRI hash in base.html must match the file (else browsers refuse to run it)
#   - it must be the newest release of its major version (htmx 2.x)
#
# Usage: check-htmx.sh   (needs gh with GH_TOKEN, openssl)
# STRICT=1 (the weekly run): a newer release fails the run. Otherwise it is a warning.
set -euo pipefail

file=feueron_mobile/static/js/htmx.min.js
template=feueron_mobile/templates/base.html

have=$(grep -o 'version:"[0-9.]*"' "$file" | head -n1 | cut -d'"' -f2)
if [[ -z "$have" ]]; then
  echo "::error file=$file::No version string found in the vendored htmx."
  exit 1
fi
major=${have%%.*}

sri="sha384-$(openssl dgst -sha384 -binary "$file" | openssl base64 -A)"
if ! grep -qF "integrity=\"$sri\"" "$template"; then
  echo "::error file=$template::The SRI hash of htmx.min.js does not match the file (expected $sri)."
  exit 1
fi

# Stable releases only (no drafts, no pre-releases), newest of the same major version.
releases=$(gh api --paginate 'repos/bigskysoftware/htmx/releases?per_page=100' \
  --jq '.[] | select(.draft | not) | select(.prerelease | not) | .tag_name')
latest=$(sed -n "s/^v\{0,1\}\(${major}\.[0-9]*\.[0-9]*\)$/\1/p" <<<"$releases" | sort -V | tail -n1)
newest_any=$(sed -n 's/^v\{0,1\}\([0-9]*\.[0-9]*\.[0-9]*\)$/\1/p' <<<"$releases" | sort -V | tail -n1)

echo "Vendored htmx: $have. Newest ${major}.x: ${latest:-?}. Newest overall: ${newest_any:-?}."
if [[ -z "$latest" ]]; then
  echo "::error::Could not read the htmx releases."
  exit 1
fi
if [[ "${newest_any%%.*}" != "$major" ]]; then
  echo "::notice::htmx ${newest_any} is out (a new major version); moving to it needs a review of its changes."
fi
if [[ "$have" != "$latest" ]] && [[ "$(printf '%s\n%s\n' "$have" "$latest" | sort -V | tail -n1)" == "$latest" ]]; then
  msg="Vendored htmx $have is outdated: $latest is out. Update the file and its SRI hash (DEVELOPMENT.md)."
  if [[ "${STRICT:-0}" == "1" ]]; then
    echo "::error file=$file::$msg"
    exit 1
  fi
  echo "::warning file=$file::$msg"
fi
