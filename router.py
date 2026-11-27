#!/usr/bin/env python3
"""Two-machine multi-model router: plan -> fan out -> merge.

One orchestrator model splits a task into subtasks, worker models run them
in parallel, and the orchestrator merges the results. Every model is just an
OpenAI-compatible HTTP endpoint, so Ollama, llama.cpp, LM Studio, Lemonade,
OpenVINO Model Server, Foundry Local, or a cloud API (Kimi, etc.) all plug in.

Stdlib only. Usage:
    python3 router.py ping
    python3 router.py run "your task here"
"""
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Edit this, or drop an endpoints.json next to this file with the same shape.
DEFAULT_ENDPOINTS = {
    "orchestrator": {"name": "desktop-gpu", "url": "http://localhost:11434/v1", "model": "qwen3:32b"},
    "workers": [
        {"name": "laptop-gpu", "url": "http://192.168.1.50:11434/v1", "model": "qwen3:8b"},
        {"name": "laptop-npu", "url": "http://192.168.1.50:8000/api/v1", "model": "Phi-4-mini-instruct"},
    ],
}

MAX_SUBTASKS = 8
THINK_TAGS = re.compile(r"<think>.*?</think>", re.DOTALL)

# Only http/https, and no redirects (a redirect could forward your API key elsewhere).
OPENER = urllib.request.OpenerDirector()
for handler in (urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(),
                urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor(),
                urllib.request.UnknownHandler()):
    OPENER.add_handler(handler)


def load_endpoints():
    config_file = Path(__file__).with_name("endpoints.json")
    if config_file.exists():
        return json.loads(config_file.read_text())
    return DEFAULT_ENDPOINTS


def chat(endpoint, prompt, timeout=300):
    """Send one prompt to an OpenAI-compatible endpoint, return the reply text."""
    headers = {"Content-Type": "application/json"}
    key_env = endpoint.get("api_key_env")
    if key_env and os.environ.get(key_env):
        if not endpoint["url"].startswith("https://"):
            raise ValueError(f"{endpoint['name']}: refusing to send an API key over plain http")
        headers["Authorization"] = f"Bearer {os.environ[key_env]}"
    body = json.dumps({
        "model": endpoint["model"],
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    url = endpoint["url"].rstrip("/") + "/chat/completions"
    request = urllib.request.Request(url, data=body, headers=headers)
    with OPENER.open(request, timeout=timeout) as response:
        reply = json.load(response)["choices"][0]["message"]["content"]
    return THINK_TAGS.sub("", reply).strip()


def plan(task, orchestrator):
    """Ask the orchestrator to split the task. Falls back to one subtask."""
    prompt = (
        f"Split this task into at most {MAX_SUBTASKS} small, independent subtasks "
        "that a small model can each do alone. Reply with ONLY a JSON array of strings.\n\n"
        f"Task: {task}"
    )
    reply = chat(orchestrator, prompt)
    try:
        subtasks = json.loads(reply[reply.index("["): reply.rindex("]") + 1])
    except ValueError:
        return [task]
    return [str(item) for item in subtasks][:MAX_SUBTASKS] or [task]


def run_on_workers(subtask, workers, start):
    """Try workers round-robin from `start`; move to the next one on failure."""
    errors = []
    for offset in range(len(workers)):
        worker = workers[(start + offset) % len(workers)]
        try:
            return worker["name"], chat(worker, subtask)
        except Exception as error:  # noqa: BLE001 - any failure means try the next worker
            # ponytail: only the error type goes into prompts; URLs/IPs stay off a cloud orchestrator
            errors.append(f"{worker['name']}: {type(error).__name__}")
    return "none", f"[FAILED on all workers: {'; '.join(errors)}]"


def fan_out(subtasks, workers):
    # ponytail: one thread per worker; per-worker concurrency limits if an NPU chokes on parallel requests
    with ThreadPoolExecutor(max_workers=len(workers)) as pool:
        futures = [pool.submit(run_on_workers, sub, workers, index) for index, sub in enumerate(subtasks)]
        return [future.result() for future in futures]


def merge(task, subtasks, results, orchestrator):
    pieces = "\n\n".join(
        f"## Subtask {index + 1}: {sub}\n(from {worker})\n{output}"
        for index, (sub, (worker, output)) in enumerate(zip(subtasks, results))
    )
    prompt = f"Combine these worker results into one final answer.\n\nOriginal task: {task}\n\n{pieces}"
    return chat(orchestrator, prompt)


def run(task, endpoints):
    orchestrator, workers = endpoints["orchestrator"], endpoints["workers"]
    subtasks = plan(task, orchestrator)
    results = fan_out(subtasks, workers)
    return merge(task, subtasks, results, orchestrator), subtasks, results


def ping(endpoints):
    """GET /models on every endpoint. Returns True if all are up."""
    all_up = True
    for endpoint in [endpoints["orchestrator"], *endpoints["workers"]]:
        url = endpoint["url"].rstrip("/") + "/models"
        try:
            OPENER.open(url, timeout=5).close()
            print(f"  UP    {endpoint['name']:<14} {url}")
        except Exception as error:  # noqa: BLE001
            all_up = False
            print(f"  DOWN  {endpoint['name']:<14} {url}  ({error})")
    return all_up


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("ping", "run"):
        sys.exit(__doc__)
    endpoints = load_endpoints()
    if sys.argv[1] == "ping":
        sys.exit(0 if ping(endpoints) else 1)
    task = " ".join(sys.argv[2:]) or sys.exit("run needs a task")
    final, subtasks, results = run(task, endpoints)
    for sub, (worker, _) in zip(subtasks, results):
        print(f"[{worker}] {sub}")
    print("\n" + final)


if __name__ == "__main__":
    main()
