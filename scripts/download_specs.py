# -*- coding: utf-8 -*-
"""
Utility: Download Intercom OpenAPI spec files from the pinned GitHub commit.
Verifies downloaded files against data/specs.lock.json.
"""
import httpx
import hashlib
import os
import sys
import json

SHA = "41d37651259dcf437d86f2a229a4a4ac8ed3018a"
versions = ["2.10", "2.11", "2.12", "2.13", "2.14", "2.15", "2.16", "2.17", "2.18"]

os.makedirs("data/specs_cache", exist_ok=True)

results = []
for ver in versions:
    url = f"https://raw.githubusercontent.com/intercom/Intercom-OpenAPI/{SHA}/descriptions/{ver}/api.intercom.io.yaml"
    print(f"Fetching {ver}...", file=sys.stderr)
    
    resp = httpx.get(url, headers={"User-Agent": "api-change-watcher-spike"}, timeout=90.0)
    if resp.status_code != 200:
        print(f"ERROR {ver}: {resp.status_code}", file=sys.stderr)
        results.append((ver, "ERROR", resp.status_code, "N/A"))
        continue
    
    content = resp.content
    out_path = f"data/specs_cache/{ver}.yaml"
    with open(out_path, "wb") as f:
        f.write(content)
    
    file_size = len(content)
    sha256 = hashlib.sha256(content).hexdigest()
    
    results.append((ver, file_size, sha256, SHA))

print("Version | Bytes    | SHA256                                                           | Pinned SHA")
print("--------|----------|------------------------------------------------------------------|------------------------------------------")
for r in results:
    if r[1] == "ERROR":
        print(f"{r[0]:7} | ERROR    | HTTP {r[2]:3}                                                       | {r[3]}")
    else:
        print(f"{r[0]:7} | {r[1]:8} | {r[2]} | {r[3]}")

# Verify against lock file
lock_path = "data/specs.lock.json"
if os.path.exists(lock_path):
    with open(lock_path, "r", encoding="utf-8") as f:
        lock = json.load(f)
    
    print("\nVerifying against specs.lock.json:", file=sys.stderr)
    for ver, file_size, sha256_actual, _ in results:
        if ver in lock.get("files", {}):
            sha256_expected = lock["files"][ver]["sha256"]
            if sha256_actual == sha256_expected:
                print(f"  {ver}: OK", file=sys.stderr)
            else:
                print(f"  {ver}: MISMATCH! Expected {sha256_expected}, got {sha256_actual}", file=sys.stderr)
                sys.exit(1)
else:
    print("\nWARNING: data/specs.lock.json not found, skipping verification", file=sys.stderr)
