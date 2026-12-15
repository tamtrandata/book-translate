"""List the model ids the DeepSeek API accepts for this key; writes ids only (never the key) to the file given."""
import json
import os
import sys

import httpx

r = httpx.get("https://api.deepseek.com/models", headers={"Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}"}, timeout=30)
ids = [m["id"] for m in r.json().get("data", [])] if r.status_code == 200 else []
open(sys.argv[1], "w").write(json.dumps({"status": r.status_code, "ids": ids}))
