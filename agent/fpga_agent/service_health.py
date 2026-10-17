"""Bounded startup probes. Credentials never appear in command arguments/logs."""
from __future__ import annotations

import json
import os
import sys
import urllib.request


def ready(kind: str) -> bool:
    model = os.environ.get("MODEL_NAME", "gpt-oss-20b")
    if kind == "model":
        url = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1").rstrip("/") + "/models"
        headers = {}
        if os.environ.get("LOCAL_LLM_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["LOCAL_LLM_API_KEY"]
    elif kind == "api":
        url = "http://127.0.0.1:" + os.environ.get("FPGA_API_PORT", "7860") + "/v1/health"
        headers = {"Authorization": "Bearer " + os.environ.get("FPGACHINA_TOKEN", "")}
    else:
        return False
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=3) as response:
            data = json.load(response)
        if kind == "model":
            from fpga_agent.provenance import selected_service_profile
            required=int(os.environ.get('MAX_MODEL_LEN',selected_service_profile(os.environ)['service']['max_model_len']))
            return any(row.get('id')==model and
                       (row.get('max_model_len') is None or int(row['max_model_len'])>=required)
                       for row in data.get('data',[]) if isinstance(row,dict))
        return data.get("ready") is True and data.get("track") == "rtl" and data.get("model") == model
    except (OSError, ValueError, TypeError, AttributeError):
        return False


if __name__ == "__main__":
    raise SystemExit(0 if len(sys.argv) == 2 and ready(sys.argv[1]) else 1)
