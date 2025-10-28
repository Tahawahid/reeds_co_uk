"""High-level scraper that navigates Reed job listings."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Generator, Iterable, Optional
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .models import JobPosting, PageResult
from .rate_limiter import RateLimiter

LOGGER = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class ScrapeConfig:
    """Configuration for a scraping run."""

    start_url: str
    max_pages: Optional[int] = None


class ReedScraper:
    """Scraper for Reed job listing pages with pagination support."""

    BASE_URL = "https://www.reed.co.uk"

    def __init__(
        self,
        *,
        max_requests_per_minute: int = 10,
        min_requests_per_minute: int = 5,
        timeout: float = 30.0,
        session: Optional[requests.Session] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        if min_requests_per_minute <= 0 or max_requests_per_minute <= 0:
            raise ValueError("Request limits must be positive")
        if min_requests_per_minute > max_requests_per_minute:
            raise ValueError("min_requests_per_minute must be <= max_requests_per_minute")

        min_delay = 60.0 / max_requests_per_minute
        max_delay = 60.0 / min_requests_per_minute

        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", user_agent or DEFAULT_USER_AGENT)
        self.session.headers.setdefault("Accept-Language", "en-GB,en;q=0.8")
        self.session.headers.setdefault("Accept", "text/html,application/xhtml+xml")
        self.session.headers.setdefault("Referer", self.BASE_URL)
        self.rate_limiter = RateLimiter(
            min_delay=min_delay,
            max_delay=max_delay,
            max_requests=max_requests_per_minute,
            period=60.0,
        )
        self.max_retries = 3

    def __enter__(self) -> "ReedScraper":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self.session.close()

    def scrape(self, config: ScrapeConfig) -> Generator[JobPosting, None, None]:
        """Scrape job postings starting from the configured URL."""
        for page in self.scrape_pages(config):
            for job in page.jobs:
                yield job

    def scrape_pages(self, config: ScrapeConfig) -> Generator[PageResult, None, None]:
        """Scrape page-by-page to aid resume workflows."""
        next_url = config.start_url
        pages_seen = 0
        visited_pages: set[str] = set()

        while next_url:
            if config.max_pages is not None and pages_seen >= config.max_pages:
                LOGGER.info("Reached max page limit (%s); stopping", config.max_pages)
                break

            if next_url in visited_pages:
                LOGGER.info("Encountered previously visited page %s; stopping", next_url)
                break

            visited_pages.add(next_url)
            markup, resolved_url = self._fetch_page(next_url)
            if markup is None:
                LOGGER.warning("Skipping page %s due to fetch errors", next_url)
                break

            pages_seen += 1

            soup = BeautifulSoup(markup, "lxml")
            jobs = list(self._extract_jobs(soup, resolved_url))
            resolved = resolved_url or urljoin(self.BASE_URL, next_url)
            page_number = self._infer_page_number(resolved, pages_seen)

            potential_next = self._find_next_page(soup, resolved_url)
            limit_reached = (
                config.max_pages is not None and pages_seen >= config.max_pages
            )
            if limit_reached:
                potential_next = None

            yield PageResult(
                page_number=page_number,
                page_url=resolved,
                jobs=jobs,
                has_next=potential_next is not None,
            )

            next_url = potential_next

    # Internal helpers -------------------------------------------------

    def _fetch_page(self, url: str) -> tuple[Optional[str], Optional[str]]:
        target = urljoin(self.BASE_URL, url)
        last_error: Optional[Exception] = None

        for attempt in range(1, self.max_retries + 1):
            try:
                self.rate_limiter.acquire()
                LOGGER.debug("Requesting %s (attempt %s)", target, attempt)
                response = self.session.get(target, timeout=self.timeout, allow_redirects=True)
            except requests.RequestException as exc:
                last_error = exc
                self._backoff(attempt)
                continue

            if response.status_code == 429:
                retry_after = self._retry_after_seconds(response)
                LOGGER.warning("HTTP 429 for %s; sleeping for %ss", target, retry_after)
                self.rate_limiter.respect_retry_after(retry_after)
                continue

            if 500 <= response.status_code < 600:
                last_error = requests.HTTPError(
                    f"Server error {response.status_code} for {target}"
                )
                self._backoff(attempt)
                continue

            try:
                response.raise_for_status()
            except requests.HTTPError as exc:
                last_error = exc
                break

            return response.text, response.url

        if last_error is not None:
            LOGGER.error("Failed to fetch %s: %s", target, last_error)
        return None, None

    def _extract_jobs(self, soup: BeautifulSoup, page_url: Optional[str]) -> Iterable[JobPosting]:
        jobs: list[JobPosting] = []
        cards = soup.select('article[data-qa="job-card"]')
        for card in cards:
            job_id_raw = card.get("data-id", "")
            job_id = job_id_raw.removeprefix("job")

            title_el = card.select_one('[data-qa="job-card-title"]')
            if not title_el or not title_el.get("href"):
                continue
            title = title_el.get_text(strip=True)
            job_url = urljoin(page_url or self.BASE_URL, title_el["href"])

            posted_block = card.select_one(".job-card_jobResultHeading__postedBy__sK_25")
            posted_text = posted_block.get_text(" ", strip=True) if posted_block else None
            recruiter_el = posted_block.find("a") if posted_block else None
            recruiter = recruiter_el.get_text(strip=True) if recruiter_el else None
            posted_date = None
            if posted_text:
                separator = " by "
                if recruiter and separator in posted_text:
                    posted_date = posted_text.split(separator, 1)[0]
                else:
                    posted_date = posted_text

            salary: Optional[str] = None
            location: Optional[str] = None
            contract_type: Optional[str] = None
            extras: list[str] = []

            for li in card.select('ul[data-qa="job-card-options"] li'):
                text = " ".join(li.stripped_strings)
                icon = li.select_one("use")
                icon_ref = (icon.get("xlink:href") or icon.get("href")) if icon else ""
                if li.get("data-qa") == "job-card-location":
                    location = text or None
                elif icon_ref and "salary" in icon_ref:
                    salary = text or salary
                elif icon_ref and ("clock" in icon_ref or "time" in icon_ref):
                    contract_type = text or contract_type
                else:
                    extras.append(text)

            if extras:
                combined = "; ".join(filter(None, [contract_type, *extras]))
                contract_type = combined if combined else contract_type

            jobs.append(
                JobPosting(
                    job_id=job_id,
                    title=title,
                    url=job_url,
                    recruiter=recruiter,
                    posted_date=posted_date,
                    salary=salary,
                    location=location,
                    contract_type=contract_type,
                )
            )

        LOGGER.info("Parsed %s jobs from %s", len(jobs), page_url or self.BASE_URL)
        return jobs

    def _find_next_page(self, soup: BeautifulSoup, page_url: Optional[str]) -> Optional[str]:
        next_link = soup.select_one("a.page-link.next")
        if not next_link or not next_link.get("href"):
            return None
        href = next_link["href"]
        if href.startswith("#"):
            return None
        return urljoin(page_url or self.BASE_URL, href)

    def _infer_page_number(self, url: str, fallback: int) -> int:
        try:
            parsed = urlparse(url)
            params = parse_qs(parsed.query)
            if "pageno" in params and params["pageno"]:
                return int(params["pageno"][0])
        except (ValueError, TypeError):
            pass
        return fallback

    def _retry_after_seconds(self, response: requests.Response) -> float:
        raw = response.headers.get("Retry-After")
        if not raw:
            return 60.0
        try:
            return float(raw)
        except ValueError:
            try:
                stamp = datetime.strptime(raw, "%a, %d %b %Y %H:%M:%S %Z")
                return max(0.0, stamp.timestamp() - time.time())
            except ValueError:
                return 60.0

    def _backoff(self, attempt: int) -> None:
        delay = min(60.0, (2 ** attempt) + random.uniform(0.5, 1.5))
        LOGGER.debug("Backing off for %.2fs", delay)
        self.rate_limiter.respect_retry_after(delay)
