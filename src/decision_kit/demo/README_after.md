# weather-client

A small client for the weather API.

## Install

Run `uv add weather-client`, then set `WEATHER_KEY` in your shell.

## Usage

```python
from weather import forecast
forecast("Basel")
```

Calls retry **three times** with a 5 s timeout and exponential back-off.

- Errors from the API (4xx, 5xx) now raise at once.
