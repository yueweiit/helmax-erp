"""Prepare the seven ajiERP sources pinned in upstream.lock.json, without checking out a branch."""

import argparse
import concurrent.futures
import json
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path


DEV = Path(__file__).resolve().parent
CACHE = DEV / ".state" / "upstream"


def prepare(app, commit, source_bench):
    destination = CACHE / app
    marker = destination / ".aji-revision"
    if marker.is_file() and marker.read_text().strip() == commit:
        return
    if destination.exists():
        raise RuntimeError(f"{destination} already exists with a different revision")
    with tempfile.TemporaryDirectory(dir=CACHE) as directory:
        temp = Path(directory)
        repo = source_bench / "apps" / app
        archive = temp / "source.tar"
        cached = repo.is_dir() and subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{commit}^{{commit}}"], stderr=subprocess.DEVNULL
        ).returncode == 0
        if cached:
            subprocess.run(
                ["git", "-C", str(repo), "archive", "--prefix=source/", "-o", str(archive), commit], check=True
            )
            root = temp / "source"
        else:
            url = f"https://codeload.github.com/Pazuma/ajiERP/tar.gz/{commit}"
            with urllib.request.urlopen(url, timeout=90) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
            root = temp / f"ajiERP-{commit}"
        with tarfile.open(archive) as source:
            source.extractall(temp, filter="data")
        if not (root / app / "hooks.py").is_file():
            raise RuntimeError(f"{app}@{commit}: missing Frappe hooks.py")
        if app == "erpnext":
            (root / app / "public" / "dist").symlink_to("/workspace/erpnext-dist")
        (root / ".aji-revision").write_text(commit + "\n")
        root.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_bench", type=Path)
    parser.add_argument("--state-dir", type=Path)
    args = parser.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    lock = json.loads((DEV / "upstream.lock.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {app: pool.submit(prepare, app, commit, args.source_bench) for app, commit in lock.items()}
        for app, job in jobs.items():
            job.result()
            print(f"{app} {lock[app]}", flush=True)
    if args.state_dir:
        assets = args.state_dir / "sites" / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        public_apps = (args.state_dir / "sites" / "apps.txt").read_text().splitlines()
        targets = {
            p.name: f"/workspace/base-assets/{p.name}"
            for p in (args.source_bench / "sites" / "assets").iterdir()
            if not p.is_symlink()
        }
        targets.update({app: f"/workspace/development/frappe-bench/apps/{app}/{app}/public" for app in public_apps})
        for filename, target in targets.items():
            link = assets / filename
            if not link.exists() and not link.is_symlink():
                link.symlink_to(target)
