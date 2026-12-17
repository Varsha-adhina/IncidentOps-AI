"""Live FastAPI server smoke test: starts uvicorn, tests HTTP endpoints, seeds real HDFS samples, shuts down."""

from __future__ import annotations

import subprocess
import sys
import time

import httpx


def main() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "8011"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        health = None
        for _ in range(25):
            time.sleep(1)
            try:
                resp = httpx.get("http://127.0.0.1:8011/api/health", timeout=2)
                if resp.status_code == 200:
                    health = resp.json()
                    break
            except Exception:
                continue

        if health is None:
            raise RuntimeError("Server did not become healthy within 25s")

        print("HEALTH:", health["status"], "counts:", health["counts"], "embedding:", health["embedding_backend"])

        imp = httpx.post(
            "http://127.0.0.1:8011/api/dataset/hdfs/import-samples",
            json={"count": 4, "only_anomalies": False},
            timeout=30,
        )
        imp.raise_for_status()
        print("IMPORT:", imp.json())

        metrics = httpx.get("http://127.0.0.1:8011/api/dashboard/metrics", timeout=10)
        metrics.raise_for_status()
        print("METRICS TOTALS:", metrics.json()["totals"])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
