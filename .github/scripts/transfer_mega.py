import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def validate_catalog(entries):
    if not isinstance(entries, list) or len(entries) != 10:
        raise ValueError("Expected exactly ten catalog entries.")
    ids, names = set(), set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid entry.")
        ident = entry.get("id", "")
        name = entry.get("fileName", "")
        url = entry.get("url", "")
        digest = entry.get("sha256", "")
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", ident):
            raise ValueError("Invalid ID.")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]*\.zip", name, re.I):
            raise ValueError("Invalid archive name.")
        if not isinstance(url, str) or not re.fullmatch(r"https://mega\.nz/file/[A-Za-z0-9_-]{8}#[A-Za-z0-9_-]{43}", url):
            raise ValueError("Invalid public MEGA file link.")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError("Invalid SHA-256.")
        if ident.casefold() in ids or name.casefold() in names:
            raise ValueError("Duplicate ID or archive name.")
        ids.add(ident.casefold())
        names.add(name.casefold())
    return entries


def verify_archive(path, sha256, check_zip=True):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest().casefold() != sha256.casefold():
        raise ValueError("SHA-256 mismatch.")
    if check_zip and not zipfile.is_zipfile(path):
        raise ValueError("Not a ZIP archive.")


def run_quiet(args, env, timeout):
    result = subprocess.run(args, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    if result.returncode != 0:
        raise RuntimeError("External command failed.")


def main():
    entries = validate_catalog(json.loads(os.environ["EQS_MEGA_CATALOG"]))
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = "attachments-v1"
    base_env = os.environ.copy()
    base_env.pop("EQS_MEGA_CATALOG", None)
    mega_env = base_env.copy()
    mega_env.pop("GH_TOKEN", None)
    mega_env.pop("GITHUB_TOKEN", None)
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as temp:
        root = Path(temp)
        assets = []
        for index, entry in enumerate(entries, 1):
            folder = root / str(index)
            folder.mkdir()
            print(f"Downloading {index}/10: {entry['id']}", flush=True)
            run_quiet(["mega-get", entry["url"], str(folder)], mega_env, 1800)
            files = list(folder.iterdir())
            if len(files) != 1 or not files[0].is_file() or files[0].is_symlink():
                raise ValueError("Unexpected MEGA download contents.")
            verify_archive(files[0], entry["sha256"])
            target = root / entry["fileName"]
            files[0].rename(target)
            assets.append(str(target))
            print(f"Verified {index}/10: {entry['id']}", flush=True)
        # Never replace an existing release or tag.
        for endpoint in (f"repos/{repo}/releases/tags/{tag}", f"repos/{repo}/git/ref/tags/{tag}"):
            check = subprocess.run(["gh", "api", endpoint], env=base_env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if check.returncode == 0:
                raise ValueError("Release or tag already exists; no overwrite allowed.")
        run_quiet(["gh", "release", "create", tag, "--repo", repo, "--draft",
                   "--target", os.environ["GITHUB_SHA"], "--title", "EQS Attachments v1",
                   "--notes", "SHA-256 verified EQS attachment packages."], base_env, 300)
        run_quiet(["gh", "release", "upload", tag, "--repo", repo, *assets], base_env, 1800)
        run_quiet(["gh", "release", "edit", tag, "--repo", repo,
                   "--draft=false", "--latest=false"], base_env, 300)
        print("Published ten verified assets in attachments-v1.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Do not include subprocess arguments or secret values in logs.
        print(f"Transfer stopped ({type(exc).__name__}). No unverified asset was published.",
              file=sys.stderr)
        sys.exit(1)

