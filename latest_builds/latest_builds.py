"""Keep the PPAs in matrix.yml up to date with PyPI.

Launchpad can take more than a day to build and publish an upload, so nothing here waits for that. Instead, every run
works out where each release is, takes the next step, and reports the rest:

    not uploaded      build it, once the PPA has published the packages that it requires and its documentation is tagged
    uploaded          nothing to do while Launchpad builds and publishes it
    published         done

A run only succeeds if everything that is not published yet is on its way there, without anyone having to step in.
"""

import argparse
import os
import requests
import sys
import yaml

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache
from http.client import HTTPException
from httplib2 import HttpLib2Error
from launchpadlib.launchpad import Launchpad
from lazr.restfulclient.errors import RestfulError
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version
from pathlib import Path
from time import monotonic, sleep

try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader


MATRIX = Path(__file__).resolve().parent / "matrix.yml"
HTTP_TIMEOUT = 30  # seconds per request
POLL_INTERVAL = 30  # seconds between checks on the dispatched runs, and on Launchpad afterwards
RUN_TIMEOUT = 2 * 60 * 60  # seconds to wait for the dispatched runs before giving up on them
ACCEPT_TIMEOUT = 30 * 60  # seconds to wait for Launchpad to accept what those runs uploaded
# how long to wait for others before someone should have a look: Launchpad has taken up to 38 hours to publish an upload,
# other than twice in five years, and most documentation is tagged within an hour of the release
STUCK_AFTER = timedelta(days=2)

# what can go wrong while asking Launchpad
LAUNCHPAD_ERRORS = (RestfulError, HttpLib2Error, HTTPException, OSError)

TO_BUILD = "to build"
# the states of a Launchpad build that lead to a published package without anyone having to step in
IN_PROGRESS = {"Needs building", "Currently building", "Gathering build output", "Uploading build", "Successfully built"}


@dataclass
class Release:
    """The version of a package that a PPA should have, for the dists where it is not published yet."""

    package: str
    version: Version
    dists: list[str]
    github_branch: str
    launchpad_ppa: str
    status: str
    failed: bool = False
    run_url: str | None = None

    def __str__(self):
        return f"'{self.package}' '{self.version}' for {self.dists} in '{self.launchpad_ppa}'"


class PyPI:
    def __init__(self):
        self.session = requests.Session()
        self.responses = {}

    def get(self, path):
        if path not in self.responses:
            r = self.session.get(f"https://pypi.org/pypi/{path}/json", timeout=HTTP_TIMEOUT)
            r.raise_for_status()
            self.responses[path] = r.json()
        return self.responses[path]

    def latest(self, package, specifiers):
        """The newest release that matches, leaving out yanked ones, or None."""
        versions = []
        for version, files in self.get(package)["releases"].items():
            try:
                if not any(f["yanked"] for f in files):
                    versions.append(Version(version))
            except InvalidVersion:
                continue
        return max(SpecifierSet(specifiers).filter(versions), default=None)

    def requirements(self, package, version):
        return [Requirement(r) for r in self.get(f"{package}/{version}")["info"]["requires_dist"] or []]

    def released(self, package, version):
        return min(datetime.fromisoformat(f["upload_time_iso_8601"]) for f in self.get(f"{package}/{version}")["urls"])


@cache
def docs_tagged(version):
    """Whether the documentation of an ansible-core release is tagged, which happens after the release itself.

    The ansible-core packages include files from that tag.
    """
    url = f"https://github.com/ansible/ansible-documentation/archive/refs/tags/v{version}.tar.gz"
    r = requests.head(url, allow_redirects=True, timeout=HTTP_TIMEOUT)
    if r.status_code == 404:
        return False
    r.raise_for_status()
    return True


class PPA:
    """The newest version of each package that a PPA has, as {(package, dist): version}."""

    def __init__(self, archive):
        self.archive = archive
        self.load_uploaded()
        self.published = newest(
            (bp.binary_package_name, bp.distro_arch_series_link.split("/")[-2], bp.binary_package_version)
            for bp in archive.getPublishedBinaries(status="Published")
        )

    def load_uploaded(self):
        """Launchpad never accepts a version twice, so an upload counts from when it is accepted, even if it is deleted.

        Superseded uploads, most of a PPA's history, are left out: each was replaced by a higher version that is counted.
        """
        self.uploaded = newest(
            (sp.source_package_name, sp.distro_series_link.split("/")[-1], sp.source_package_version)
            for sp in self.archive.getPublishedSources(status=["Pending", "Published", "Deleted", "Obsolete"])
        )

    def has_uploaded(self, package, version, dist):
        return (package, dist) in self.uploaded and self.uploaded[package, dist] >= version

    def has_published(self, package, version, dist):
        return (package, dist) in self.published and self.published[package, dist] >= version

    def satisfies(self, requirement, dist):
        """Whether apt could install what a package requires."""
        version = self.published.get((requirement.name, dist))
        return version is not None and requirement.specifier.contains(version, prereleases=True)

    def find_build(self, package, dist):
        """Launchpad's build of the newest upload."""
        for build in self.archive.getBuildRecords(source_name=package):  # newest first, and matches parts of names too
            version = upstream_version(build.source_package_version)
            if (build.source_package_name, build.distro_series_link.split("/")[-1], version) == (package, dist, self.uploaded[package, dist]):
                return build
        return None


def upstream_version(debian_version):
    """The PyPI version that a package was made from, e.g. "2.22.0~b2+pypi-1ppa~ubuntu26.04" -> Version("2.22.0b2")."""
    try:
        return Version(debian_version.split("-")[0].split("+")[0].replace("~", ""))
    except InvalidVersion:
        return None


def newest(packages):
    versions = {}
    for package, dist, debian_version in packages:
        version = upstream_version(debian_version)
        if version is not None and version >= versions.get((package, dist), version):
            versions[package, dist] = version
    return versions


def env(name):
    value = os.environ.get(name)
    if not value:
        sys.exit(f"`{name}` not found!")
    return value


def describe(error):
    """An error in one line, because Launchpad's include the whole response."""
    return f"{type(error).__name__}: {error}".splitlines()[0]


def is_stuck(since):
    return datetime.now(timezone.utc) - since > STUCK_AFTER


def find_status(ppa, pypi, packages, package, version, dist):
    """Where a release is for one dist, as (status, failed), or None if it is published."""
    if ppa.has_published(package, version, dist):
        return None

    if ppa.has_uploaded(package, version, dist):
        build = ppa.find_build(package, dist)
        if build is None:
            return "uploaded, but Launchpad has no build for it", True
        return f"on Launchpad since {build.datecreated:%Y-%m-%d}: {build.buildstate}", is_stuck(build.datecreated) or build.buildstate not in IN_PROGRESS

    for requirement in pypi.requirements(package, version):
        if requirement.name not in packages or ppa.satisfies(requirement, dist):
            continue
        required = packages[requirement.name]
        coming = pypi.latest(required["name"], required["version_specifier_set"])
        if dist not in required["dists"] or coming is None or not requirement.specifier.contains(coming, prereleases=True):
            return f"needs {requirement}, which matrix.yml does not provide", True
        return f"waiting for {requirement}", False

    if package == "ansible-core" and not docs_tagged(version):
        released = pypi.released(package, version)
        return f"waiting since {released:%Y-%m-%d} for ansible-documentation to be tagged v{version}", is_stuck(released)

    return TO_BUILD, False


def find_releases(matrix, archives, pypi, errors):
    """Compare each matrix entry's PPA with PyPI and return every release that is not published yet."""
    ppas = {}
    releases = []

    for name, config in matrix.items():
        launchpad_ppa = config.get("launchpad_ppa", name)
        print(f"checking '{name}' (PPA '{launchpad_ppa}')")
        if launchpad_ppa not in archives:
            errors.append(f"'{name}': PPA '{launchpad_ppa}' not found in the Launchpad project")
            continue
        if launchpad_ppa not in ppas:
            try:
                ppas[launchpad_ppa] = PPA(archives[launchpad_ppa])
            except LAUNCHPAD_ERRORS as e:
                errors.append(f"'{name}': reading PPA '{launchpad_ppa}' failed: {describe(e)}")
                continue

        packages = {package["name"]: package for package in config["packages"]}
        for package in config["packages"]:
            try:
                version = pypi.latest(package["name"], package["version_specifier_set"])
                if version is None:
                    print(f"  '{package['name']}' has no version matching '{package['version_specifier_set']}'")
                    continue
                dists_by_status = {}
                for dist in package["dists"]:
                    status = find_status(ppas[launchpad_ppa], pypi, packages, package["name"], version, dist)
                    dists_by_status.setdefault(status, []).append(dist)
            except (requests.RequestException, *LAUNCHPAD_ERRORS) as e:
                errors.append(f"'{name}': checking '{package['name']}' failed: {describe(e)}")
                continue

            for status, dists in dists_by_status.items():
                print(f"  '{package['name']}' '{version}' for {dists}: {status[0] if status else 'published'}")
                if status:
                    releases.append(Release(package["name"], version, dists, config.get("github_branch", name), launchpad_ppa, *status))

    return releases, ppas


def dispatch_build(github, actions_url, workflow_id, release, launchpad_project):
    """Start the workflow that builds a release and return the API URL of its run."""
    data = {
        "ref": release.github_branch,
        "inputs": {
            "DEB_DIST": " ".join(release.dists),
            "DEB_VERSION": str(release.version),
            "LAUNCHPAD_PROJECT": launchpad_project,
            "LAUNCHPAD_PPA": release.launchpad_ppa,
        },
        "return_run_details": True,
    }
    r = github.post(f"{actions_url}/workflows/{workflow_id}/dispatches", json=data, timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    run = r.json()
    release.run_url = run["html_url"]
    print(f"building {release}: {release.run_url}")
    return run["run_url"]


def build(releases, launchpad_project):
    """Build and upload releases on GitHub, all at once, and record how each of the runs ended."""
    actions_url = f"{env('GITHUB_API_URL')}/repos/{env('GITHUB_REPOSITORY')}/actions"
    github = requests.Session()
    github.headers.update({"Accept": "application/vnd.github+json", "Authorization": f"Bearer {env('GITHUB_TOKEN')}"})

    r = github.get(f"{actions_url}/workflows", params={"per_page": 100}, timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    workflows = {workflow["name"]: workflow["id"] for workflow in r.json()["workflows"]}

    runs = {}
    for release in releases:
        # until its run says otherwise
        release.failed = True
        release.status = f"still running after {RUN_TIMEOUT // 60} minutes"
        try:
            runs[dispatch_build(github, actions_url, workflows[release.package], release, launchpad_project)] = release
        except (requests.RequestException, KeyError) as e:
            release.status = f"could not start or follow its run: {e!r}"

    deadline = monotonic() + RUN_TIMEOUT
    while runs and monotonic() < deadline:
        sleep(POLL_INTERVAL)
        for run_url, release in list(runs.items()):
            try:
                r = github.get(run_url, timeout=HTTP_TIMEOUT)
                r.raise_for_status()
                run = r.json()
            except requests.RequestException as e:
                print(f"checking {release.run_url} failed, will retry: {e}")
                continue
            if run["status"] == "completed":
                release.status = run["conclusion"]
                release.failed = run["conclusion"] != "success"
                print(f"{release}: {release.status}")
                del runs[run_url]


def confirm_accepted(releases, ppas):
    """Check that Launchpad accepted what was uploaded. It only rejects an upload afterwards, in an email."""
    waiting = list(releases)
    for release in waiting:
        release.failed = True
        release.status = "uploaded, but not accepted by Launchpad: look for an email that says why"

    deadline = monotonic() + ACCEPT_TIMEOUT
    while waiting and monotonic() < deadline:
        for release in list(waiting):
            ppa = ppas[release.launchpad_ppa]
            try:
                ppa.load_uploaded()
            except LAUNCHPAD_ERRORS as e:
                print(f"checking '{release.launchpad_ppa}' failed, will retry: {describe(e)}")
                continue
            if all(ppa.has_uploaded(release.package, release.version, dist) for dist in release.dists):
                release.failed = False
                release.status = "uploaded"
                print(f"{release}: accepted by Launchpad")
                waiting.remove(release)
        if waiting:
            sleep(POLL_INTERVAL)


def report(releases, errors):
    """Print a summary table (also written to the GitHub job summary when available)."""
    lines = ["## latest builds", ""]
    if releases:
        lines += ["| | package | version | dists | PPA | branch | status |", "| --- | --- | --- | --- | --- | --- | --- |"]
        for r in releases:
            status = f"[{r.status}]({r.run_url})" if r.run_url else r.status
            lines.append(f"| {'❌' if r.failed else ''} | {r.package} | {r.version} | {' '.join(r.dists)} | {r.launchpad_ppa} | {r.github_branch} | {status} |")
    elif not errors:
        lines.append("Everything is published.")
    if errors:
        lines += ["", "### errors", ""] + [f"- {e}" for e in errors]

    summary = "\n".join(lines) + "\n"
    print("\n" + summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(summary)


def main():
    parser = argparse.ArgumentParser(description="Build what the PPAs in matrix.yml are missing from PyPI.")
    parser.add_argument("--dry-run", action="store_true", help="only report where each release is, without starting any builds")
    args = parser.parse_args()

    launchpad_project = env("LAUNCHPAD_PROJECT")

    with open(MATRIX) as f:
        matrix = yaml.load(f, Loader=SafeLoader)

    launchpad = Launchpad.login_anonymously("read-only", "production", f"{Path.home()}/.launchpadlib/cache/", timeout=HTTP_TIMEOUT, version="devel")
    archives = {archive.name: archive for archive in launchpad.projects[launchpad_project].ppas}

    errors = []
    releases, ppas = find_releases(matrix, archives, PyPI(), errors)

    if not args.dry_run:
        to_build = [release for release in releases if release.status == TO_BUILD]
        if to_build:
            build(to_build, launchpad_project)
            confirm_accepted([release for release in to_build if not release.failed], ppas)

    report(releases, errors)
    return 1 if errors or any(release.failed for release in releases) else 0


if __name__ == "__main__":
    sys.exit(main())
