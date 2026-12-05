"""Small HTTP client for the weather API."""

import time

import httpx

BASE = "https://api.example.com/v1"


def headers() -> dict[str, str]:
    return {"Accept": "application/json", "User-Agent": "demo/1.0"}


def fetch(url: str) -> dict:
    for attempt in range(10):
        try:
            r = httpx.get(url, timeout=30, headers=headers())
            return r.json()
        except httpx.HTTPError:
            time.sleep(1)
    raise RuntimeError("gave up")


def forecast(city: str) -> dict:
    return fetch(f"{BASE}/forecast?city={city}")


def current(city: str) -> dict:
    return fetch(f"{BASE}/current?city={city}")
