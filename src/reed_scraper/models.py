"""Data structures used by the Reed scraper."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional


@dataclass(slots=True)
class JobPosting:
    """Structured representation of a single job listing."""

    job_id: str
    title: str
    url: str
    recruiter: Optional[str]
    posted_date: Optional[str]
    salary: Optional[str]
    location: Optional[str]
    contract_type: Optional[str]


@dataclass(slots=True)
class PageResult:
    """One page of job listings."""

    page_number: int
    page_url: str
    jobs: List[JobPosting]
    has_next: bool
