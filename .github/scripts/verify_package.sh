#!/usr/bin/env bash

# Build a source package the way Launchpad will, then install the result and test it.
# Exits non-zero if any of that fails, so that build.sh stops and the package is not uploaded.
#
# usage: verify_package.sh <dist> <directory holding the source package>

set -euo pipefail

DIST="$1"
SOURCE_DIR="$2"
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

CONTAINER=$(docker run --detach --rm \
  --env DEB_NAME --env DEB_VERSION --env LAUNCHPAD_PROJECT --env LAUNCHPAD_PPA \
  "ubuntu:${DIST}" sleep infinity)
trap 'docker rm --force "${CONTAINER}" > /dev/null' EXIT

in_container() {
  docker exec "${CONTAINER}" /verify_package_steps.sh "$1"
}

docker cp --quiet "${SCRIPTS_DIR}"/verify_package_steps.sh "${CONTAINER}":/
docker exec "${CONTAINER}" mkdir /source
for FILE in "${SOURCE_DIR}"/*; do
  if [[ -f "${FILE}" ]]; then
    docker cp --quiet "${FILE}" "${CONTAINER}":/source/
  fi
done

in_container prepare

# Launchpad builds packages without network access
docker network disconnect bridge "${CONTAINER}"
in_container build
docker network connect bridge "${CONTAINER}"

in_container test
