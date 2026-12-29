#!/usr/bin/env bash

export MAINTAINER='Ansible Community Builds <ansible-community-builds@redhat.com>'
export TARBALL_BASE_URL='https://files.pythonhosted.org/packages/source'

# handle different release types better in the changelog
DEB_VERSION_EXTRA=$(echo "${DEB_VERSION}" | grep -Po '[a-z]+.*' || true)

if [[ -n "${DEB_VERSION_EXTRA}" ]]; then
  DEB_VERSION_BASE=$(echo "${DEB_VERSION}" | grep -Po '^[\d+\.]+')
  export DEB_CHANGELOG_VERSION="${DEB_VERSION_BASE}"~"${DEB_VERSION_EXTRA}"
else
  export DEB_CHANGELOG_VERSION="${DEB_VERSION}"
fi

# Debian and Ubuntu may package the same release from a different tarball. Launchpad rejects ours if Ubuntu
# already has one with the same name, so mark the version to keep the names apart.
DEB_CHANGELOG_VERSION+="+pypi"

rm -rf "${HOME:?}"/"${DEB_NAME:?}"
mkdir -p "${HOME}"/"${DEB_NAME}" && cd "$_" || exit
wget -nv -O "${DEB_NAME}"-"${DEB_VERSION}".tar.gz "${TARBALL_BASE_URL}"/"${DEB_NAME:0:1}"/"${DEB_NAME//-/_}"/"${DEB_NAME//-/_}"-"${DEB_VERSION}".tar.gz

DATE=$(date -Ru)
export DATE

mkdir -p "${HOME}"/source_packages

for DIST in ${DEB_DIST}; do
  export DIST
  UBUNTU_VERSION=$(ubuntu-distro-info --series="${DIST}" --release) || exit
  export UBUNTU_VERSION="${UBUNTU_VERSION%% *}" # "26.04 LTS" -> "26.04"

  mkdir -p "${DIST}"
  tar -C "${DIST}" -xzf "${DEB_NAME}"-"${DEB_VERSION}".tar.gz --one-top-level="${DEB_NAME}"-"${DEB_VERSION}" --strip-components=1
  cp -av "${DEB_NAME}"-"${DEB_VERSION}".tar.gz "${DIST}"/"${DEB_NAME}"_"${DEB_CHANGELOG_VERSION}".orig.tar.gz

  cd "${DIST}"/"${DEB_NAME}"-"${DEB_VERSION}" || exit

  # restore debian dir from this repo
  cp -a "${HOME}"/work/ppa/ppa/"${DEB_NAME}"/packaging/debian ./
  envsubst < "${HOME}"/work/ppa/ppa/"${DEB_NAME}"/packaging/templates/changelog > ./debian/changelog

  # include the default configuration files if ansible-core (latest_builds.py waits until this tag is there)
  if [[ "${DEB_NAME}" == "ansible-core" ]]; then
    wget -nv -P debian/etc/ansible https://raw.githubusercontent.com/ansible/ansible-documentation/v"${DEB_VERSION}"/examples/{ansible.cfg,hosts} || exit
  fi

  # upload.sh signs the packages, in a job of its own
  debuild --no-lintian -S -us -uc || exit
  cd - || exit

  "${HOME}"/work/ppa/ppa/.github/scripts/verify_package.sh "${DIST}" "${DIST}" || exit
  dcmd cp "${DIST}"/*_source.changes "${HOME}"/source_packages/ || exit
done
