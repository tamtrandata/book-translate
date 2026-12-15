"""Ask the DeepSeek API to accept each candidate model id with a 1-token request; write status per id to a file."""
import json
import os
import sys

import httpx

out = {}
for model in sys.argv[2:]:
    r = httpx.post("https://api.deepseek.com/chat/completions",
                   headers={"Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}"},
                   json={"model": model, "messages": [{"role": "user", "content": "ok"}], "max_tokens": 1}, timeout=60)
    out[model] = [r.status_code, r.text[:120] if r.status_code != 200 else "accepted"]
open(sys.argv[1], "w").write(json.dumps(out, ensure_ascii=False, indent=1))
