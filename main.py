"""Command-line interface for the Reed job scraper."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from dataclasses import asdict, fields
from pathlib import Path
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from reed_scraper import JobPosting, ReedScraper, ScrapeConfig


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrape job listings from Reed.co.uk with pagination support."
    )
    parser.add_argument(
        "--start-url",
        required=True,
        help="Listing URL to scrape (e.g. https://www.reed.co.uk/jobs/full-stack-developer-jobs)",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Maximum number of pages to traverse (default: scrape until pagination ends).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write results (CSV or JSON).",
    )
    parser.add_argument(
        "--format",
        choices=("csv", "json"),
        default="csv",
        help="Serialization format when --output is specified (default: csv).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="Logging verbosity (DEBUG, INFO, WARNING, ERROR).",
    )
    return parser.parse_args(argv)


def configure_logging(level: str) -> None:
    log_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def write_results(jobs: Iterable[JobPosting], target: Path, fmt: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    jobs = list(jobs)
    if fmt == "csv":
        fieldnames = [f.name for f in fields(JobPosting)]
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for job in jobs:
                writer.writerow(asdict(job))
    else:
        payload = [asdict(job) for job in jobs]
        with target.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    configure_logging(args.log_level)

    config = ScrapeConfig(start_url=args.start_url, max_pages=args.max_pages)

    with ReedScraper() as scraper:
        jobs = list(scraper.scrape(config))

    if args.output:
        write_results(jobs, args.output, args.format)
        logging.info("Wrote %s job(s) to %s", len(jobs), args.output)
    else:
        for job in jobs:
            logging.info(
                "%s | %s | %s", job.title, job.location or "Unknown location", job.url
            )

    if not jobs:
        logging.warning("No jobs were retrieved. Adjust the start URL or pagination limit.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
