"""CLI script to preprocess HDFS_v1 (if needed) and run the full empirical evaluation suite."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.database import SessionLocal, init_db
from app.services.evaluation import run_full_evaluation
from app.services.hdfs_dataset import get_hdfs_dataset_status, preprocess_hdfs_subset


def main() -> None:
    init_db()
    status = get_hdfs_dataset_status()
    if status["raw_available"] and not status["processed_available"]:
        print("Preprocessing LogHub HDFS_v1 subset...")
        prep = preprocess_hdfs_subset()
        print("Preprocess summary:", json.dumps(prep, indent=2))

    db = SessionLocal()
    try:
        report = run_full_evaluation(db)
        print(json.dumps(report, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
