"""Разовая проверка канала: тот же боевой промпт на 1 / 4 / 8 ячейках голдсета."""
import csv
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

from google.genai import types

from LLM_posts.LLM_requests import BatchSummary, client, serialize

sys.stdout.reconfigure(encoding="utf-8")

cells = defaultdict(list)
with open("experiments/goldset_manual.tsv", encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f, delimiter="\t"):
        cells[row["ячейка"]].append({"post_id": int(row["post_id"]), "text": row["текст"]})
groups = [{"cell_id": i, "posts": p} for i, (k, p) in enumerate(cells.items(), 1)]
prompt = Path("LLM_posts/prompt.txt").read_text(encoding="utf-8")
cfg = types.GenerateContentConfig(
    system_instruction=prompt, temperature=0, response_mime_type="application/json",
    response_schema=BatchSummary, thinking_config=types.ThinkingConfig(thinking_budget=0))

for n in (1, 4, 8):
    part = groups[:n]
    posts = sum(len(g["posts"]) for g in part)
    t = time.time()
    try:
        r = client.models.generate_content(
            model="models/gemini-3.1-flash-lite", contents=serialize(part), config=cfg)
        got = len(json.loads(r.text)["cells"])
        out = r.usage_metadata.candidates_token_count
        print(f"ячеек {n} ({posts} постов): OK {round(time.time() - t, 1)}s, вернулось {got}, out={out}", flush=True)
    except Exception as error:
        print(f"ячеек {n} ({posts} постов): FAIL {round(time.time() - t, 1)}s "
              f"{type(error).__name__} {str(error)[:150]}", flush=True)
    time.sleep(13)
