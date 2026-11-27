# multimodel-starter

A minimal two-machine, multi-model setup: one big model **plans and merges**, a handful of smaller models **do the work in parallel**. Pure Python stdlib, ~130 lines, no frameworks.

```mermaid
flowchart TD
    U[You: a task] --> R[router.py<br/>runs on the desktop]
    R -- "1. plan" --> O[Desktop GPU<br/>Orchestrator model<br/>e.g. Qwen3-32B / Kimi]
    O -- JSON subtasks --> R
    R -- "2. fan out (parallel)" --> W1[Laptop GPU<br/>Worker: 7-14B model]
    R -- "2. fan out (parallel)" --> W2[Laptop NPU<br/>Worker: 1-4B model]
    W1 --> R
    W2 --> R
    R -- "3. merge" --> O
    O --> F[Final answer]
```

## The one idea that makes this easy

**Every model is just an OpenAI-compatible HTTP endpoint** (`/v1/chat/completions`). The router doesn't know or care what hardware is behind a URL. Swap models, chips, or even a cloud API by editing one config file.

## Recommended layout

| Machine | Role | Run this | Model size |
|---|---|---|---|
| Desktop GPU | **Orchestrator** (plan + merge) | Ollama or llama.cpp `llama-server` | Biggest that fits in VRAM (e.g. 32B at Q4 on 24GB) |
| Laptop GPU | **Worker** | Ollama / llama.cpp (CUDA or Vulkan) | 7-14B |
| Laptop NPU | **Worker(s)** | Your chip vendor's NPU server (below) | 1-4B, NPU-compiled |
| router.py | Traffic cop | Desktop, plain Python | n/a |

**Why the laptop GPU is a worker, not a second orchestrator:** two "brains" means two places to debug and twice the latency before any work happens. A plain Python router splits jobs fine. Promote the laptop to a sub-orchestrator later *only* if the desktop measurably becomes the bottleneck.

### NPU software: pick the one for your chip

Ollama and most llama.cpp builds **do not use the NPU**. You need the vendor stack:

| Laptop chip | NPU server | Default base URL for `endpoints.json` |
|---|---|---|
| AMD Ryzen AI | [Lemonade Server](https://lemonade-server.ai) | `http://LAPTOP_IP:8000/api/v1` |
| Intel Core Ultra | [OpenVINO Model Server](https://docs.openvino.ai/2025/model-server/ovms_what_is_openvino_model_server.html) | `http://LAPTOP_IP:8000/v3` |
| Snapdragon X | [Foundry Local](https://learn.microsoft.com/en-us/azure/ai-foundry/foundry-local/) | port shown by `foundry service status` (+ `/v1`) |

NPUs only run models **compiled for them**. Pick from your vendor's model list (Phi-4-mini, Qwen 2.5/3 small, Llama 3.2 3B, etc.) instead of grabbing any GGUF.

## About Kimi (and other big models)

The router works with any model. But size matters for *where* it runs:

- **Kimi K2 / K2-Thinking is ~1 trillion parameters** (MoE, ~32B active). Even heavily quantized (1-2 bit) it needs roughly **250GB+ of RAM/VRAM**. That won't fit on a normal desktop GPU.
- Realistic options for the orchestrator slot:
  1. **Kimi via Moonshot's API** (OpenAI-compatible). Set `"url": "https://api.moonshot.ai/v1"`, `"api_key_env": "KIMI_API_KEY"`, and the model name from Moonshot's docs. Cloud brain, local workers.
  2. **A smaller Kimi locally** (e.g. Kimi-Linear-48B-A3B, Kimi-VL-A3B, Kimi-Dev-72B) if your desktop has the VRAM.
  3. **Qwen3-32B, Llama, Gemma, etc.** locally.
- Rule of thumb for local at Q4: **~0.6 GB of VRAM per billion params**, plus a few GB for context.

## Setup (day one)

**1. On each machine, start a model server bound to the network (not just localhost):**

```bash
# Ollama (desktop + laptop GPU)
OLLAMA_HOST=0.0.0.0 ollama serve        # Windows: set OLLAMA_HOST=0.0.0.0 as a system env var, restart Ollama
ollama pull qwen3:32b                   # desktop;  laptop: ollama pull qwen3:8b

# or llama.cpp
llama-server -m model.gguf --host 0.0.0.0 --port 8080 -ngl 99
```

Then start the NPU server per your vendor's docs (table above).

**2. Give the laptop a static LAN IP** (router DHCP reservation) so the URLs don't change.

**3. Open the ports on the laptop firewall.** Windows PowerShell (admin):

```powershell
New-NetFirewallRule -DisplayName "LLM servers" -Direction Inbound -Protocol TCP -LocalPort 11434,8000,8080 -Action Allow
```

**4. On the desktop, configure endpoints.** Copy `endpoints.example.json` to `endpoints.json` and set the IPs and model names. (`endpoints.json` is git-ignored.)

**5. Check everything is reachable, then run:**

```bash
python3 router.py ping
python3 router.py run "Summarize the pros and cons of solar panels for a Florida homeowner"
```

**6. Self-check the router logic anytime** (no models needed):

```bash
python3 test_router.py
```

## Gotchas worth knowing up front

- **Laptop GPU and NPU share the same RAM bandwidth.** Running both at once doesn't double throughput. Measure before assuming.
- **The network is not the bottleneck.** LAN adds milliseconds. The real limit is how good the small models are at their subtasks.
- **Give workers narrow jobs:** extract, classify, summarize one chunk, tag. Small models fail at open-ended reasoning.
- **Thinking models** wrap output in `<think>...</think>`. The router strips that automatically.
- **Pick a use case before tuning.** A great first one: summarize a folder of documents in parallel. It exercises the whole loop.

## What's intentionally NOT here

No LangGraph/CrewAI, no message queue, no Docker, no second orchestrator. Add them when this simple version measurably falls short, not before.

## License

MIT
