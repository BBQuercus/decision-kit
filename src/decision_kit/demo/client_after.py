"""Small HTTP client for the weather API."""

import time

import httpx

BASE = "https://api.example.com/v1"


def headers() -> dict[str, str]:
    return {"Accept": "application/json", "User-Agent": "demo/1.0"}


def fetch(url: str, retries: int = 3) -> dict:
    for attempt in range(retries):
        try:
            r = httpx.get(url, timeout=5, headers=headers())
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError:
            time.sleep(2**attempt)
    raise RuntimeError(f"{url}: gave up after {retries} tries")


def forecast(city: str) -> dict:
    return fetch(f"{BASE}/forecast?city={city}")


def current(city: str) -> dict:
    return fetch(f"{BASE}/current?city={city}")
