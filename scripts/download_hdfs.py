"""Download and extract the official LogHub HDFS_v1 dataset without modifying original files."""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

ZENODO_URL = "https://zenodo.org/records/8196385/files/HDFS_v1.zip?download=1"
EXPECTED_MD5 = "76a24b4d9a6164d543fb275f89773260"


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_hdfs_v1(raw_root: Path, force: bool = False) -> Path:
    raw_root.mkdir(parents=True, exist_ok=True)
    zip_path = raw_root / "HDFS_v1.zip"
    extract_dir = raw_root / "HDFS_v1"

    if extract_dir.exists() and any(extract_dir.iterdir()) and not force:
        print(f"HDFS_v1 already extracted at: {extract_dir}")
        return extract_dir

    if not zip_path.exists() or force:
        print(f"Downloading HDFS_v1.zip from {ZENODO_URL} ...")
        req = urllib.request.Request(
            ZENODO_URL,
            headers={"User-Agent": "IncidentResponseAgent/1.0"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp, zip_path.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            last_pct = -1
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if total:
                    pct = int(downloaded * 100 / total)
                    if pct >= last_pct + 10:
                        last_pct = pct
                        print(f"  {pct}% ({downloaded // (1024*1024)} MB / {total // (1024*1024)} MB)")
        print(f"Downloaded to {zip_path}")

    actual_md5 = md5_file(zip_path)
    print(f"Archive MD5: {actual_md5} (expected: {EXPECTED_MD5})")
    if actual_md5 != EXPECTED_MD5:
        print("WARNING: MD5 mismatch against documented Zenodo checksum.", file=sys.stderr)

    extract_dir.mkdir(parents=True, exist_ok=True)
    print(f"Extracting {zip_path} -> {extract_dir} ...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)

    print("Extracted files:")
    for item in sorted(extract_dir.rglob("*")):
        if item.is_file():
            size_mb = item.stat().st_size / (1024 * 1024)
            print(f"  - {item.relative_to(extract_dir)} ({size_mb:.2f} MB)")
    return extract_dir


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parents[1]
    raw_dir = Path(os.getenv("HDFS_RAW_DIR", str(project_root / "data" / "raw"))).resolve()
    if raw_dir.name == "HDFS_v1":
        raw_dir = raw_dir.parent
    force_flag = "--force" in sys.argv
    download_hdfs_v1(raw_dir, force=force_flag)
