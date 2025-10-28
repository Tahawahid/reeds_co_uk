# Reed.co.uk Job Scraper

Python 3.11 scraper for Reed.co.uk job listings. It navigates paginated search pages, extracts key job attributes, and respects conservative rate limiting (1–5 requests per minute) to avoid tripping anti-bot measures.

## Prerequisites

- Python 3.11.x
- Windows PowerShell or a similar shell

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt
```

> The repository already includes `.venv/` creation in the instructions. Running the commands above will recreate or update the environment as needed.
> `main.py` automatically adds the local `src/` directory to `PYTHONPATH`, so you can run it directly without installing the package.

## Continuous Bulk Scrape

The project ships with `search_queries.json` (320+ targeted keywords) and a stateful runner that fans out through every query while respecting a tighter rate limit (5–10 requests per minute) plus periodic cooling-off breaks.

Run the long-lived process with:

```powershell
python run_all.py
```

What it does:

- Reads `search_queries.json` and stores progress in `search_state.json` (`pending` vs `completed`, next page pointer, timestamps, job totals).
- Writes per-query CSV exports under `data/results/<keyword>.csv`, adding only new job IDs.
- Caps pagination at 400 pages per query, so you capture the full listing backlog.
- After every six hours of activity the runner sleeps for a random 15–30 minute window before resuming, on top of the 5–10 requests/minute limiter.
- When interrupted or restarted, it resumes from the last unfinished query and page.

No additional arguments are required; the runner loops forever, idling for 10 minutes once all queries are marked complete before checking again.

## Usage

```powershell
python main.py --start-url https://www.reed.co.uk/jobs/full-stack-developer-jobs --max-pages 3 --output data/full-stack-developer.csv --format csv
```

Key arguments:

- `--start-url` *(required)*: Search or category URL from Reed (see `links_type.txt` for examples).
- `--max-pages`: Optional page cap. The scraper stops when pagination ends or the limit is reached.
- `--output`: Optional output path. Without this flag, jobs are logged to the console.
- `--format`: `csv` (default) or `json` when `--output` is provided.
- `--log-level`: Adjust verbosity (`DEBUG`, `INFO`, etc.).

Example JSON export:

```powershell
python main.py --start-url https://www.reed.co.uk/jobs/part-time-jobs --max-pages 2 --output data/part-time-jobs.json --format json
```

## How It Works

- **Rate limiting:** Core requests jitter between roughly 6 and 12 seconds (5–10 requests per minute) while enforcing a hard cap on bursts.
- **Resilience:** Transient HTTP errors (429, 5xx) trigger exponential backoff while preserving the rate limit.
- **Parsing:** Job data points (title, recruiter, salary, location, contract type, link, etc.) come from the listing cards inside the HTML (`freeformatter-out.html` is a saved reference of Reed’s structure).
- **Extensibility:** `ScrapeConfig` and `ReedScraper` in `src/reed_scraper/` can be reused from other scripts or unit tests.

## Project Layout

```
main.py                    # CLI entry point
src/reed_scraper/          # Scraper package (models, rate limiter, parser)
links_type.txt             # Reference URLs for job types and searches
freeformatter-out.html     # Sample HTML page used for development
requirements.txt           # Python dependencies
```

## Next Steps

- Combine the scraper with a scheduler (e.g. Windows Task Scheduler) for periodic exports.
- Extend `JobPosting` with additional fields by parsing detail pages when needed.
- Persist results to a database or Google Sheets using a custom writer module.
