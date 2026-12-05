# weather-client

A small client for the weather API.

## Install

Clone the repo and run `pip install -e .`, then set `WEATHER_KEY` in your shell.

## Usage

```python
from weather import forecast
forecast("Basel")
```

Calls retry **ten times** with a 30 s timeout.
