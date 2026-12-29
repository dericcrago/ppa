#!/usr/bin/env bash

# Sign the source packages that build.sh made and upload them to Launchpad.
# The signing key is only available here, where nothing from the packages is run.

export DEB_SIGN_PROGRAM="gpg --pinentry-mode loopback --passphrase-file ${HOME}/signing.passphrase"

UPLOAD_FAILURES=0

cd "${HOME}"/source_packages || exit

for CHANGES in *_source.changes; do
  debsign -k"${DEBSIGN_KEYID}" -p"${DEB_SIGN_PROGRAM}" "${CHANGES}" || exit

  UPLOADED=false
  for ATTEMPT in 1 2 3 4 5 6; do
    if dput "${LAUNCHPAD_PPA}" "${CHANGES}"; then
      UPLOADED=true
      break
    fi
    if [[ "${ATTEMPT}" -lt 6 ]]; then
      DELAY=$((5 * ATTEMPT))
      echo "dput: ${CHANGES} upload failed (attempt ${ATTEMPT}/6); retrying in ${DELAY}s"
      sleep "${DELAY}"
    fi
  done

  if [[ "${UPLOADED}" != true ]]; then
    echo "ERROR: ${CHANGES} upload failed after 6 attempts"
    UPLOAD_FAILURES=$((UPLOAD_FAILURES + 1))
  fi
done

if [[ "${UPLOAD_FAILURES}" -ne 0 ]]; then
  echo "ERROR: ${UPLOAD_FAILURES} package(s) failed to upload after retries"
  exit 1
fi
