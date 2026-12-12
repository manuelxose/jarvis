"""Time-to-first-token, total time and answers of each candidate model, with the JARVIS persona.

    python scripts/llm_bench.py [--runs 2] [--only deepseek-flash,qwen-cpu] > docs/bench/llm-YYYY-MM-DD.json

Answers go to stderr for a human to judge; the JSON on stdout holds timings and answers.
Reads DEEPSEEK_API_KEY from the environment and never prints it.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from jarvis.identity import PERSONA  # noqa: E402

PROMPTS = {
    "charla": "Hola Jarvis, ¿qué tal va todo?",
    "razonamiento": "Tengo tres reuniones seguidas de 45 minutos y la primera empieza a las 9:30. ¿A qué hora termino?",
    "ingenio": "Estoy pensando en reescribir todo el backend en Rust este fin de semana. ¿Qué opinas?",
    "contexto": "Mi proyecto se llama Krypt y es un bot de trading. ¿Qué riesgo técnico vigilarías primero?",
}
DEEPSEEK = "https://api.deepseek.com"
OLLAMA = "http://127.0.0.1:11434"
CANDIDATES = {
    "deepseek-flash": (DEEPSEEK, "deepseek-flash", {"thinking": {"type": "disabled"}}),
    "deepseek-v4-pro": (DEEPSEEK, "deepseek-v4-pro", {}),
    "qwen2.5-3b-cpu": (OLLAMA, "qwen2.5:3b-instruct", {"options": {"num_gpu": 0}}),
    "qwen2.5-3b-gpu": (OLLAMA, "qwen2.5:3b-instruct", {"options": {"num_gpu": 99}}),
    "qwen3.5-2b-gpu": (OLLAMA, "qwen3.5:2b", {"think": False, "options": {"num_gpu": 99}}),
    "qwen3.5-4b-gpu": (OLLAMA, "qwen3.5:4b", {"think": False, "options": {"num_gpu": 99}}),
    "qwen3.5-4b-cpu": (OLLAMA, "qwen3.5:4b", {"think": False, "options": {"num_gpu": 0}}),
    "gemma3-4b-gpu": (OLLAMA, "gemma3:4b", {"options": {"num_gpu": 99}}),
}


def run(base: str, model: str, extra: dict, prompt: str) -> dict:
    messages = [{"role": "system", "content": PERSONA}, {"role": "user", "content": prompt}]
    if base == OLLAMA:
        url, body, headers = f"{base}/api/chat", {"model": model, "messages": messages, "stream": True, "keep_alive": "20s",  # short: never squat on the voice model's VRAM
                                                 **{k: v for k, v in extra.items() if k != "options"},
                                                 "options": {"num_ctx": 2048, "num_predict": 150, **extra.get("options", {})}}, {}
    else:
        url, body = f"{base}/chat/completions", {"model": model, "messages": messages, "stream": True, "max_tokens": 400, **extra}
        headers = {"Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}"}
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    started, first, text = time.perf_counter(), None, []
    with urllib.request.urlopen(request, timeout=120) as response:
        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                line = line[5:].strip()
            if not line or line == "[DONE]":
                continue
            obj = json.loads(line)
            token = (obj.get("message") or {}).get("content") if base == OLLAMA else ((obj.get("choices") or [{}])[0].get("delta") or {}).get("content")
            if token:
                first = first or time.perf_counter()
                text.append(token)
    end = time.perf_counter()
    return {"ttft_ms": round(((first or end) - started) * 1000), "total_ms": round((end - started) * 1000), "answer": "".join(text).strip()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    chosen = [name for name in CANDIDATES if not args.only or name in args.only.split(",")]
    report = {"date": time.strftime("%Y-%m-%d"), "runs": args.runs, "candidates": {}}
    for name in chosen:
        base, model, extra = CANDIDATES[name]
        results = {}
        try:
            run(base, model, extra, "Hola")  # warm-up: loads a local model, opens the TLS connection
            for key, prompt in PROMPTS.items():
                samples = [run(base, model, extra, prompt) for _ in range(args.runs)]
                results[key] = {"ttft_ms": [s["ttft_ms"] for s in samples], "total_ms": [s["total_ms"] for s in samples], "answer": samples[-1]["answer"]}
                print(f"[{name}] {key}: {samples[-1]['answer']}", file=sys.stderr)
        except Exception as error:  # noqa: BLE001 - one failing candidate must not hide the others
            results["error"] = f"{type(error).__name__}: {str(error)[:160]}"
        ttfts = [t for r in results.values() if isinstance(r, dict) for t in r["ttft_ms"]]
        report["candidates"][name] = {"model": model, "ttft_p50_ms": statistics.median(ttfts) if ttfts else None, "results": results}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
