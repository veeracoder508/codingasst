"""Test each NVIDIA model. Run from the project folder: python check_models.py [short names]"""
import json
import os
import sys
import time

import requests

sys.path.insert(0, "src/codingasst/app")
from codingasst.app.models import NVIDIA_MODELS

URL = "https://integrate.api.nvidia.com/v1/chat/completions"
LIMIT = 90  # seconds per test
TOOL = {"type": "function", "function": {
    "name": "current_time", "description": "Get the current time",
    "parameters": {"type": "object", "properties": {}}}}


def check(model, options, tools):
    body = {"model": model, "messages": [{"role": "user", "content": "Say hi."}],
            "stream": True, **options}
    if tools:
        body["tools"] = [TOOL]
    start, first, thought, answer, calls = time.monotonic(), None, 0, 0, False
    result = "stream ended without [DONE]"
    try:
        with requests.post(URL, json=body, stream=True, timeout=(10, LIMIT),
                           headers={"Authorization": f"Bearer {os.environ['NVIDIA_API_KEY']}"}) as res:
            if res.status_code != 200:
                return f"HTTP {res.status_code}: {res.text[:200]}"
            for raw in res.iter_lines():
                if time.monotonic() - start > LIMIT:
                    result = "STILL RUNNING at time limit"
                    break
                line = raw.decode("utf-8", "replace")
                if not line.startswith("data: "):
                    continue
                if line == "data: [DONE]":
                    result = "finished"
                    break
                chunk = json.loads(line[6:])
                if chunk.get("error"):
                    return f"error: {chunk['error']}"
                if not chunk.get("choices"):
                    continue
                first = first or time.monotonic() - start
                delta = chunk["choices"][0].get("delta") or {}
                thought += len(delta.get("reasoning") or delta.get("reasoning_content") or "")
                answer += len(delta.get("content") or "")
                calls = calls or bool(delta.get("tool_calls"))
    except requests.RequestException as e:
        result = f"{type(e).__name__}"
    waited = "none" if first is None else f"{first:.1f}s"
    return (f"{result}; first reply {waited}; total {time.monotonic() - start:.1f}s; "
            f"reasoning {thought} chars; answer {answer} chars; tool call {calls}")


if __name__ == "__main__":
    if not os.environ.get("NVIDIA_API_KEY"):
        sys.exit("Set NVIDIA_API_KEY first.")
    for name in sys.argv[1:] or NVIDIA_MODELS:
        _, model, options = NVIDIA_MODELS[name]
        print(f"\n{name} ({model})", flush=True)
        for tools in (False, True):
            print(f"  {'with tool' if tools else 'no tool  '}: {check(model, options, tools)}", flush=True)