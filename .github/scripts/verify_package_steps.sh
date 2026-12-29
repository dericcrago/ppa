#!/usr/bin/env bash

# The steps verify_package.sh runs inside a clean Ubuntu container.

set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C.UTF-8

check() {
  echo "=== ${DEB_NAME} ${DEB_VERSION}: $1"
}

prepare() {
  check "install the build dependencies"
  # Ubuntu's container images leave out man pages, which are part of what is tested
  rm -f /etc/dpkg/dpkg.cfg.d/excludes
  apt-get -qq update
  apt-get -qq install --no-install-recommends dpkg-dev > /dev/null
  dpkg-source --extract /source/*.dsc /build
  apt-get -qq build-dep --no-install-recommends /build > /dev/null
}

build() {
  check "build the binary package"
  cd /build
  dpkg-buildpackage --build=binary --no-sign
}

test_package() {
  if [[ "${DEB_NAME}" == "ansible" ]]; then
    check "add the PPA, for ansible-core"
    apt-get -qq install software-properties-common > /dev/null
    add-apt-repository --yes "ppa:${LAUNCHPAD_PROJECT#\~}/${LAUNCHPAD_PPA}" > /dev/null
  fi

  check "install"
  apt-get -qq install /"${DEB_NAME}"_*.deb > /dev/null
  dpkg-query --show ansible-core "${DEB_NAME}"

  check "Python requirements are satisfied by the installed packages"
  python3 - "${DEB_NAME}" << 'PYTHON'
import sys
from importlib.metadata import requires, version
from packaging.requirements import Requirement

failed = False
for requirement in map(Requirement, requires(sys.argv[1])):
    if requirement.marker and not requirement.marker.evaluate():
        continue
    installed = version(requirement.name)
    ok = requirement.specifier.contains(installed, prereleases=True)
    print(f"{'ok' if ok else 'ERROR'}: needs {requirement}, found {installed}")
    failed |= not ok
sys.exit(failed)
PYTHON

  mkdir /tmp/work
  cd /tmp/work

  if [[ "${DEB_NAME}" == "ansible-core" ]]; then
    check "version"
    ansible --version | tee version
    grep --quiet --fixed-strings "[core ${DEB_VERSION}]" version

    check "configuration files and man pages"
    ls /etc/ansible/ansible.cfg /etc/ansible/hosts
    for COMMAND in ansible ansible-config ansible-console ansible-doc ansible-galaxy ansible-inventory ansible-playbook ansible-pull ansible-vault; do
      ls /usr/share/man/man1/"${COMMAND}".1.gz
      "${COMMAND}" --help > /dev/null
    done

    check "ansible-test"
    ansible-test --version
  else
    check "version"
    ansible-community --version | tee version
    grep --quiet --fixed-strings "${DEB_VERSION}" version

    check "a module from a bundled collection"
    ansible localhost -m community.general.ini_file -a "path=/tmp/work/test.ini section=a option=b value=c"
    grep --quiet "b = c" test.ini
  fi

  check "ping"
  ansible localhost -m ansible.builtin.ping

  check "ansible-doc"
  ansible-doc ansible.builtin.ping > /dev/null

  check "playbook with facts and a vaulted variable"
  echo "password" > vault_password
  echo "secret: from the vault" > vault.yml
  ansible-vault encrypt --vault-password-file vault_password vault.yml
  cat > playbook.yml << 'YAML'
- hosts: localhost
  connection: local
  vars_files: vault.yml
  tasks:
    - ansible.builtin.assert:
        that:
          - secret == "from the vault"
          - ansible_facts.distribution == "Ubuntu"
    - ansible.builtin.copy:
        content: "{{ secret }}"
        dest: /tmp/work/result
        mode: "0600"
YAML
  ansible-playbook --vault-password-file vault_password playbook.yml
  grep --quiet "from the vault" result

  check "create, build and install a collection"
  ansible-galaxy collection init test.example
  ansible-galaxy collection build test/example
  ansible-galaxy collection install --offline test-example-1.0.0.tar.gz

  check "passed"
}

case "$1" in
  prepare) prepare ;;
  build) build ;;
  test) test_package ;;
  *) echo "unknown step: $1" && exit 2 ;;
esac
