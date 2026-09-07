#!/usr/bin/env python3
"""Consulta os endpoints principais da OpenF1 e salva amostras + tipos em JSON."""

import json
import sys
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from pathlib import Path

try:
    import pandas as pd
except ImportError:
    sys.exit("Dependência ausente. Instale com: python -m pip install pandas")

BASE_URL = "https://api.openf1.org/v1"
OUTPUT = Path(sys.argv[1] if len(sys.argv) > 1 else "tmp/openf1_api_samples.json")

CALLS = [
    ("meetings", {"year": 2023, "country_name": "Singapore"}),
    ("sessions", {"meeting_key": 1219}),
    ("drivers", {"session_key": 9158}),
    ("laps", {"session_key": 9161, "driver_number": 63, "lap_number": 8}),
    ("car_data", {"driver_number": 55, "session_key": 9159, "speed>=": 315}),
    ("location", {"session_key": 9161, "driver_number": 81,
                   "date>=": "2023-09-16T13:03:35.200",
                   "date<=": "2023-09-16T13:03:35.800"}),
    ("stints", {"session_key": 9165, "tyre_age_at_start>=": 3}),
    ("weather", {"meeting_key": 1208, "wind_direction>=": 130,
                  "track_temperature>=": 52}),
    ("session_result", {"session_key": 7782, "position<=": 3}),
    ("starting_grid", {"session_key": 7783, "position<=": 3}),
    ("position", {"meeting_key": 1217, "driver_number": 40, "position<=": 3}),
    ("intervals", {"session_key": 9165, "interval>": 0, "interval<": 0.005}),
    ("pit", {"session_key": 9877, "stop_duration<": 2.3}),
    ("race_control", {"flag": "BLACK AND WHITE", "driver_number": 1,
                       "date>=": "2023-01-01", "date<": "2023-09-01"}),
    ("overtakes", {"session_key": 9636, "overtaking_driver_number": 63,
                    "overtaken_driver_number": 4, "position": 1}),
    ("championship_drivers", {"session_key": 9839}),
    ("championship_teams", {"session_key": 9839}),
]


def json_shape(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        shapes = sorted({json_shape(item) for item in value})
        return f"array<{','.join(shapes)}>" if shapes else "array<empty>"
    return type(value).__name__


def inspect_result(data):
    result = {
        "json_shape": json_shape(data),
        "record_count": len(data) if isinstance(data, list) else None,
    }
    if isinstance(data, list) and data and all(isinstance(row, dict) for row in data):
        frame = pd.json_normalize(data)
        result.update({
            "columns": list(frame.columns),
            "pandas_dtypes": {column: str(dtype) for column, dtype in frame.dtypes.items()},
            "nullable_columns": [column for column in frame.columns if frame[column].isna().any()],
        })
    return result


def api_url(endpoint, params):
    # A OpenF1 usa `campo>=valor`; no formato de query, o `=` final é o separador.
    query_params = {
        key[:-1] if key.endswith((">=", "<=")) else key: value
        for key, value in params.items()
    }
    return f"{BASE_URL}/{endpoint}?{urlencode(query_params)}"


def fetch(endpoint, params):
    url = api_url(endpoint, params)
    request = Request(url, headers={"User-Agent": "f1-analytics-api-test/0.1"})
    with urlopen(request, timeout=30) as response:
        return url, response.status, json.load(response)


output = {
    "source": BASE_URL,
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "pandas_version": pd.__version__,
    "endpoints": {},
}

for endpoint, params in CALLS:
    print(f"Consultando {endpoint}...")
    try:
        url, status, data = fetch(endpoint, params)
        output["endpoints"][endpoint] = {
            "request": {"url": url, "params": params},
            "status_code": status,
            "inspection": inspect_result(data),
            "data": data,
        }
    except (HTTPError, URLError, TimeoutError) as error:
        output["endpoints"][endpoint] = {
            "request": {"url": api_url(endpoint, params), "params": params},
            "error": str(error),
        }

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Resultado salvo em {OUTPUT}")
