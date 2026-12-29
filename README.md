# ppa

## Repo Overview

This repo uses GitHub Actions & Workflows to generate and upload Debian & Ubuntu builds to the https://launchpad.net/~ansible PPAs. See https://github.com/ansible-community/ppa/issues/1 for the latest PPA x Ansible x Ubuntu version matrix.

## Repo Structure

### Branches

The `main` branch decides what to build. Each major Ansible release has a branch of its own, `ansible-X`, with the packaging and the workflows that build it, because the builds differ between versions of Ansible. `latest_builds/matrix.yml` lists the branches that are still being built.

### Files / Directories

```
(main) % tree -L 3 -a .
.
├── .github
│   ├── SECURITY.md
│   ├── dependabot.yml
│   └── workflows
│       └── latest_builds.yml
├── LICENSE
├── README.md
├── latest_builds
│   ├── latest_builds.py
│   ├── matrix.yml
│   └── requirements.txt
└── test
    ├── README.md
    ├── main.sh
    ├── script.lib
    ├── test_vault.yml
    └── vault_pass
```

```
(ansible-15) % tree -L 4 -a .
.
├── .github
│   ├── scripts
│   │   ├── build.sh
│   │   ├── install_build_depends.sh
│   │   ├── install_upload_depends.sh
│   │   ├── remove_existing_ansible.sh
│   │   ├── setup_dput.sh
│   │   ├── setup_gpg.sh
│   │   ├── upload.sh
│   │   ├── verify_package.sh
│   │   └── verify_package_steps.sh
│   └── workflows
│       ├── ansible-core.yml
│       ├── ansible.yml
│       ├── build.yml
│       └── upload.yml
├── LICENSE
├── README.md
├── ansible
│   └── packaging
│       ├── debian
│       │   ├── control
│       │   ├── copyright
│       │   ├── copyright.license
│       │   ├── py3dist-overrides
│       │   ├── rules
│       │   ├── rules.license
│       │   └── source
│       └── templates
│           └── changelog
└── ansible-core
    └── packaging
        ├── debian
        │   ├── ansible-core.dirs
        │   ├── ansible-core.install
        │   ├── ansible-core.manpages
        │   ├── clean
        │   ├── control
        │   ├── copyright
        │   ├── copyright.license
        │   ├── rules
        │   ├── rules.license
        │   └── source
        └── templates
            └── changelog
```

## GitHub Actions / Workflows

Currently, GitHub will only run `cron` scheduled workflows on the `main` branch (also note: `cron` scheduled workflows are disabled after 60 days of "inactivity"). So instead of running each of the individual branches as their own scheduled workflow, we use the `latest_builds.yml` workflow on the `main` branch to kick off builds on the other branches as necessary. It starts them with the workflow's own `GITHUB_TOKEN` (granted `actions: write`), so no personal access token is needed.

### `.github/workflows/latest_builds.yml` (`main`)

This runs `latest_builds/latest_builds.py`, which compares PyPI with the https://launchpad.net/~ansible PPAs in `latest_builds/matrix.yml`. Launchpad can take more than a day to publish an upload, so each run works out where every release is and takes the next step:

| Release | What the run does |
| --- | --- |
| Not uploaded | Builds and uploads it with the workflows below, and checks that Launchpad accepted it |
| Not uploaded, and it requires an `ansible-core` that the PPA has not published | Reports what it is waiting for, so that a later run builds it |
| Not uploaded, and [ansible-documentation](https://github.com/ansible/ansible-documentation) is not tagged for it yet (only `ansible-core`, which includes files from there) | The same |
| Uploaded | Reports how far Launchpad is with building it |
| Published | Nothing |

A run that succeeds means that every release is published or on its way, not that all of them are published. The run fails if a build fails, if Launchpad does not accept an upload (it sends the reason by email), if Launchpad could not build a package or has not published it within two days, if the documentation is not tagged within two days, or if nothing in `latest_builds/matrix.yml` provides the `ansible-core` that a release requires. It also fails if it could not read PyPI or one of the PPAs, but still takes care of the others. The job summary lists every release that is not published yet. To see that list without building anything:

```bash
LAUNCHPAD_PROJECT='~ansible' python3 latest_builds/latest_builds.py --dry-run
```

### `.github/workflows/{ansible-core,ansible}.yml` (`ansible-X`)

Each of these builds and uploads one of the packages, using the workflows below.

### `.github/workflows/build.yml` (`ansible-X`)

This makes the source packages. From `ansible-15` on, it also builds, installs and tests each of them in a container of the Ubuntu release that it is for, and it never has access to the signing key, because it runs code from PyPI. Before `ansible-15`, it signs and uploads the packages as well.

### `.github/workflows/upload.yml` (`ansible-15` and later)

This signs the source packages and uploads them to Launchpad.

### Triggering Jobs Manually

`latest builds` can be started from the GitHub Actions UI at any time. It only starts the builds that are needed.

To build something that it would not, start the workflow of that package on its branch with the [GitHub CLI](https://cli.github.com). The usual reason is a change to the packaging of a release that is already on Launchpad: it never accepts the same version twice, so the new build needs a higher `DEB_RELEASE`. For example, to build `ansible` 15.1.0 again for the `ansible-15` PPA:

```bash
gh workflow run ansible.yml --repo ansible-community/ppa --ref ansible-15 \
    -f DEB_DIST="resolute stonking" \
    -f DEB_VERSION=15.1.0 \
    -f DEB_RELEASE=2ppa \
    -f LAUNCHPAD_PROJECT='~ansible' \
    -f LAUNCHPAD_PPA=ansible-15
```

| Input | Description |
| --- | --- |
| `DEB_DIST` | Code names of the Ubuntu releases to build for, separated by spaces |
| `DEB_VERSION` | Version on PyPI |
| `DEB_RELEASE` | Counts our own builds of that version: `1ppa` (the default), `2ppa`, ... |
| `LAUNCHPAD_PROJECT` | Launchpad user or team that has the PPA, including the `~` |
| `LAUNCHPAD_PPA` | Name of the PPA |

## Lifecycle

### Test Environment

High level general steps

1. Setup launchpad project with GPG keys
    1. Create a PPA for each of the versions you intend to test via the `latest_builds/matrix.yml`
1. Fork this repo
    1. Create / Update repo secrets appropriately
    1. Verify the workflows are available under the repo actions (there should be one for each package you intend to build). **Note:** At the time of this writing, there seems to be an issue with workflows needing an event other than `workflow_dispatch` to register. Here is a brief example of a workaround:
        1. Check out a new branch based on the latest `ansible-X` branch
            ```bash
            git checkout -b workflows ansible-X
            ```
        1. Modify each of the `.github/workflows/ansible{,-core}.yml` files so that the `on` value also includes `push`
            ```
            on:
              push:
                branches:
                  - workflows
            ```
        1. Commit and push that to your fork. At this point you should now see the workflows registered under your repo actions.
        1. You may now delete that branch entirely.
1. Wait for scheduled jobs / Trigger Jobs Manually

### New versions

Using Ansible 15, which contains `ansible-core` 2.22, as the example:

1. Find out which Ubuntu releases can run it, by comparing the Python version and the dependencies that `ansible-core` requires on PyPI with what [Ubuntu provides](https://packages.ubuntu.com). Leave out releases that are [no longer supported](https://ubuntu.com/about/release-cycle).
1. Create the `ansible-15` branch from the `ansible-14` branch, and on it, update the dependencies in `ansible-core/packaging/debian/control` to match those of `ansible-core`.
1. Create the `testing-ansible-15` and `ansible-15` PPAs.
1. On the `main` branch, add `ansible-15` to `.github/dependabot.yml`, and its first PPA to `latest_builds/matrix.yml`:
    ```yaml
    testing-ansible-15:  # name of the PPA, unless launchpad_ppa is set
      github_branch: ansible-15  # the default is the name of the entry
      packages:
        - name: ansible-core
          version_specifier_set: ">=2.22.0a,<2.23.0a"  # the "a" includes pre-releases
          dists:
            - resolute
            - stonking
        - name: ansible
          version_specifier_set: ">=15.0.0a,<16.0.0a"
          dists:
            - resolute
            - stonking
    ```
    See https://packaging.pypa.io/en/latest/specifiers.html for more about `version_specifier_set`.
1. Once those builds are published and tested (see [test/README.md](test/README.md) for an example), add the other PPAs in the same way:

    | Entry | `launchpad_ppa` | Versions | When |
    | --- | --- | --- | --- |
    | `testing-ansible-ansible-15` | `testing-ansible` | including pre-releases | after testing |
    | `ansible-15` | | final releases only | any time, because it does nothing until there is one |
    | `ansible-ansible-15` | `ansible` | final releases only | after the first final release is tested |

    `testing-ansible` and `ansible` hold several major versions, but only one for each Ubuntu release. When an Ubuntu release moves to the new version, remove it from the entry that it was in.
1. Update the version matrix in https://github.com/ansible-community/ppa/issues/1.

### Old versions

Old versions will begin to age out automatically in 1 of 2 ways:

1. Once the Ubuntu version hits the end of its lifecycle, launchpad will start rejecting new builds for that version. At the point, it's a good idea to remove that dist from the matrix to save on unnecessary builds.
1. Shortly after a new major release of Ansible, the previous major release will stop updating, therefore it will not trigger any new builds for older versions.

Previously, old PPAs / releases were left alone for archival purposes.

## Repo Requirements

### Secrets

| Name | Description | Example |
| --- | --- | --- |
| `DEBSIGN_KEYID` | Deb signing key ID | `4697549E1287BC6A1A481B98DE6FE1F1C7DBF004` |
| `LAUNCHPAD_PROJECT` | Launchpad project name | `~ansible` |
| `SIGNING_KEY` | Armored signing key | <pre>-----BEGIN PGP PRIVATE KEY BLOCK-----<br/><br/>xcaGBGFLvFkBEADQbd7DocOo9XzMo5PD<br/>RX4Nxw4UHWJGjzdBZgmKzk+vLuTR+Cr8<br/>...<br/>tTtohAGXcR9EYhHemdVrew==<br/>=4DaA<br/>-----END PGP PRIVATE KEY BLOCK-----</pre> |
| `SIGNING_OWNERTRUST` | Import-able ownertrust string | `4697549E1287BC6A1A481B98DE6FE1F1C7DBF004:6:` |
| `SIGNING_PASSPHRASE` | Signing key passphrase | `PASSPHRASE_USED_FOR_SIGNING_KEY` |
