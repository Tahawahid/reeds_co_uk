"""Continuous runner that cycles through Reed.co.uk search queries."""

from __future__ import annotations

import csv
import json
import logging
import random
import sys
import time
from dataclasses import asdict, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from reed_scraper import JobPosting, PageResult, ReedScraper, ScrapeConfig  # noqa: E402

LOGGER = logging.getLogger("reed_runner")

QUERIES_PATH = PROJECT_ROOT / "search_queries.json"
STATE_PATH = PROJECT_ROOT / "search_state.json"
DATA_DIR = PROJECT_ROOT / "data"
RESULTS_DIR = DATA_DIR / "results"
MAX_PAGINATION = 400
BREAK_INTERVAL_SECONDS = 6 * 60 * 60  # every 6 hours
BREAK_MIN_SECONDS = 15 * 60
BREAK_MAX_SECONDS = 30 * 60
IDLE_SLEEP_SECONDS = 60 * 10  # 10 minutes when no pending queries

FIELDNAMES = [f.name for f in fields(JobPosting)]


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def load_queries() -> List[Dict[str, str]]:
    with QUERIES_PATH.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError("search_queries.json must contain a list")
    return data


def load_state() -> Dict[str, object]:
    if not STATE_PATH.exists():
        return {
            "version": 1,
            "order": [],
            "queries": {},
            "cycle": {
                "last_break_completed_at": None,
                "last_break_started_at": None,
                "last_cycle_completed_at": None,
            },
        }
    with STATE_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def save_state(state: Dict[str, object]) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def slugify(value: str) -> str:
    import re

    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "query"


def ensure_state_integrity(
    queries: List[Dict[str, str]], state: Dict[str, object]
) -> Dict[str, object]:
    existing = state.setdefault("queries", {})
    state.setdefault("order", [])
    new_order: List[str] = []
    for record in queries:
        key = record["query"]
        new_order.append(key)
        entry = existing.get(
            key,
            {
                "name": record["name"],
                "url": record["url"],
                "status": "pending",
                "next_page": 1,
                "last_completed_page": 0,
                "last_run_at": None,
                "output_file": str((RESULTS_DIR / f"{slugify(record['name'])}.csv").relative_to(PROJECT_ROOT)),
                "total_jobs_written": 0,
            },
        )
        entry["name"] = record["name"]
        entry["url"] = record["url"]
        if "output_file" not in entry:
            entry["output_file"] = str(
                (RESULTS_DIR / f"{slugify(record['name'])}.csv").relative_to(PROJECT_ROOT)
            )
        existing[key] = entry
    state["queries"] = existing
    state["order"] = new_order
    return state


def pick_next_query(state: Dict[str, object]) -> Optional[Tuple[str, Dict[str, object]]]:
    order: List[str] = state.get("order", [])
    queries: Dict[str, Dict[str, object]] = state.get("queries", {})
    for key in order:
        entry = queries.get(key)
        if not entry:
            continue
        if entry["status"] in {"pending", "in_progress"}:
            if entry.get("next_page", 1) > MAX_PAGINATION:
                entry["status"] = "completed"
                continue
            return key, entry
    return None


def add_page_parameter(url: str, page: int) -> str:
    from urllib.parse import urlencode, urlparse, urlunparse, parse_qs

    parsed = urlparse(url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    params["pageno"] = [str(page)]
    new_query = urlencode(params, doseq=True)
    return urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            new_query,
            parsed.fragment,
        )
    )


def get_output_path(entry: Dict[str, object]) -> Path:
    raw = entry.get("output_file")
    if raw is None:
        raw = str((RESULTS_DIR / "query.csv").relative_to(PROJECT_ROOT))
        entry["output_file"] = raw
    return PROJECT_ROOT / raw


def load_existing_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    ids: set[str] = set()
    try:
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                job_id = row.get("job_id")
                if job_id:
                    ids.add(job_id)
    except Exception as exc:  # pragma: no cover - defensive
        LOGGER.warning("Could not read %s to de-duplicate jobs: %s", path, exc)
    return ids


def append_jobs(path: Path, jobs: Iterable[JobPosting]) -> int:
    jobs = list(jobs)
    if not jobs:
        return 0
    existing_ids = load_existing_ids(path)
    new_jobs = [job for job in jobs if job.job_id and job.job_id not in existing_ids]
    if not new_jobs:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        for job in new_jobs:
            writer.writerow(asdict(job))
    return len(new_jobs)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_break(state: Dict[str, object]) -> None:
    cycle = state.setdefault("cycle", {})
    last_completed = cycle.get("last_break_completed_at")
    now = time.time()
    if last_completed is None:
        cycle["last_break_completed_at"] = now_iso()
        save_state(state)
        return

    try:
        last_completed_ts = datetime.fromisoformat(last_completed).timestamp()
    except ValueError:
        last_completed_ts = now
    if now - last_completed_ts < BREAK_INTERVAL_SECONDS:
        return

    duration = random.randint(BREAK_MIN_SECONDS, BREAK_MAX_SECONDS)
    cycle["last_break_started_at"] = now_iso()
    cycle["last_break_duration_seconds"] = duration
    save_state(state)
    LOGGER.info("Taking scheduled cooling-off break for %.1f minutes", duration / 60)
    time.sleep(duration)
    cycle["last_break_completed_at"] = now_iso()
    save_state(state)


def process_page(
    entry: Dict[str, object],
    page: PageResult,
) -> Tuple[int, bool]:
    output_path = get_output_path(entry)
    written = append_jobs(output_path, page.jobs)
    entry["total_jobs_written"] = entry.get("total_jobs_written", 0) + written
    entry["last_completed_page"] = page.page_number
    entry["next_page"] = page.page_number + 1
    entry["last_run_at"] = now_iso()
    done = not page.has_next or page.page_number >= MAX_PAGINATION
    if entry["next_page"] > MAX_PAGINATION:
        done = True
    if done:
        entry["status"] = "completed"
    else:
        entry["status"] = "in_progress"
    return written, done


def run_cycle(scraper: ReedScraper, state: Dict[str, object], queries: Dict[str, Dict[str, object]]) -> bool:
    picked = pick_next_query(state)
    if not picked:
        return False
    key, entry = picked
    query_meta = queries[key]
    start_page = entry.get("next_page", 1)
    if start_page > MAX_PAGINATION:
        entry["status"] = "completed"
        return True

    target_url = query_meta["url"]
    if start_page > 1:
        target_url = add_page_parameter(target_url, start_page)

    remaining_pages = MAX_PAGINATION - start_page + 1
    config = ScrapeConfig(start_url=target_url, max_pages=remaining_pages)
    LOGGER.info(
        "Processing '%s' (page %s to %s)",
        entry["name"],
        start_page,
        min(MAX_PAGINATION, start_page + remaining_pages - 1),
    )

    pages_processed = 0
    jobs_written = 0
    for page in scraper.scrape_pages(config):
        pages_processed += 1
        written, done = process_page(entry, page)
        jobs_written += written
        save_state(state)
        LOGGER.info(
            "Page %s -> %s new jobs%s",
            page.page_number,
            written,
            "" if done else " (continuing)",
        )
        if done:
            break

    if pages_processed == 0:
        entry["status"] = "completed"
        entry["next_page"] = MAX_PAGINATION + 1
        save_state(state)

    LOGGER.info(
        "Finished batch for '%s': %s pages, %s new jobs",
        entry["name"],
        pages_processed,
        jobs_written,
    )
    return True


def main() -> int:
    configure_logging()
    DATA_DIR.mkdir(exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    queries = load_queries()
    base_config = {record["query"]: record for record in queries}

    state = ensure_state_integrity(queries, load_state())
    save_state(state)

    with ReedScraper() as scraper:
        while True:
            ensure_break(state)
            progressed = run_cycle(scraper, state, base_config)
            if progressed:
                continue
            LOGGER.info("All queries marked as completed. Sleeping for %.1f minutes.", IDLE_SLEEP_SECONDS / 60)
            state["cycle"]["last_cycle_completed_at"] = now_iso()
            save_state(state)
            time.sleep(IDLE_SLEEP_SECONDS)
    # pragma: no cover - loop never exits


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        LOGGER.info("Scraper interrupted by user.")
