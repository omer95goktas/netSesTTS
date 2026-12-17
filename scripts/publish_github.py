#!/usr/bin/env python3
"""
GitHub & NVDA Add-on Store automated publishing helper for Net Ses TTS.

Usage (ONLY run AFTER Sestek's written NVDA permission PDF has replaced SESTEK_PERMISSION.pdf
and you are ready to go public):

  $env:GITHUB_TOKEN = "<your-public_repo-token>"
  python scripts/publish_github.py --create-repo --upload-voices --release-addon --submit-store

You can also run individual stages selectively!
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import pathlib
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
VOICES_DIR = DIST_DIR / "voices"
STORE_DIR = ROOT / "store"

OWNER = "omer95goktas"
REPO = "netSesTTS"
VOICES_TAG = "voices-v1"
ADDON_TAG = "v1.0.0"
ADDON_FILE = "netSesTTS-1.0.0.nvda-addon"


def api_request(method: str, url: str, token: str, data=None, content_type="application/json"):
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "NetSesTTS-Publisher/1.0",
        "Accept": "application/vnd.github+json",
    }
    body = None
    if data is not None:
        if content_type == "application/json":
            body = json.dumps(data).encode("utf-8")
        else:
            body = data
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw.decode("utf-8")) if raw else {})
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API {method} {url} failed ({e.code}): {err_body}") from e


def ensure_repo(token: str) -> None:
    try:
        api_request("GET", f"https://api.github.com/repos/{OWNER}/{REPO}", token)
        print(f"Repository {OWNER}/{REPO} already exists.")
    except RuntimeError:
        api_request(
            "POST",
            "https://api.github.com/user/repos",
            token,
            data={
                "name": REPO,
                "description": "Net Ses TTS - Turkish speech synthesizer add-on for NVDA (classic Sestek voices via native x86/x64 NetOkur engine).",
                "private": False,
                "has_issues": True,
            },
        )
        print(f"Created public repository https://github.com/{OWNER}/{REPO}")


def ensure_release(token: str, tag: str, name: str, body: str) -> dict:
    try:
        _, rel = api_request("GET", f"https://api.github.com/repos/{OWNER}/{REPO}/releases/tags/{tag}", token)
        print(f"Found existing release {tag}.")
        return rel
    except RuntimeError:
        _, rel = api_request(
            "POST",
            f"https://api.github.com/repos/{OWNER}/{REPO}/releases",
            token,
            data={"tag_name": tag, "name": name, "body": body, "draft": False, "prerelease": False},
        )
        print(f"Created release {tag}.")
        return rel


def upload_asset(token: str, rel: dict, file_path: pathlib.Path, content_type: str = "application/octet-stream") -> None:
    # Delete existing asset with same name if present
    for asset in rel.get("assets", []):
        if asset["name"] == file_path.name:
            api_request("DELETE", asset["url"], token)
            print(f"Removed old asset {file_path.name}", flush=True)
            break

    upload_base = rel["upload_url"].split("{", 1)[0]
    url = f"{upload_base}?name={urllib.parse.quote(file_path.name)}"
    parsed = urllib.parse.urlparse(url)
    size = file_path.stat().st_size
    print(f"Uploading {file_path.name} ({size / (1024 * 1024):.1f} MB)...", flush=True)

    ctx = ssl.create_default_context()
    conn = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, context=ctx, timeout=600)
    try:
        path_q = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        conn.putrequest("POST", path_q)
        conn.putheader("Authorization", f"Bearer {token}")
        conn.putheader("User-Agent", "NetSesTTS-Publisher/1.0")
        conn.putheader("Accept", "application/vnd.github+json")
        conn.putheader("Content-Type", content_type)
        conn.putheader("Content-Length", str(size))
        conn.endheaders()

        sent = 0
        t0 = time.time()
        last_log = t0
        with open(file_path, "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                conn.send(chunk)
                sent += len(chunk)
                now = time.time()
                if now - last_log >= 15.0 or sent == size:
                    mb_s = (sent / (1024 * 1024)) / max(now - t0, 0.1)
                    pct = (sent * 100.0 / size) if size else 100.0
                    print(f"  {file_path.name}: {pct:.1f}% ({sent / (1024**2):.1f}/{size / (1024**2):.1f} MB, {mb_s:.2f} MB/s)", flush=True)
                    last_log = now

        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status not in (200, 201):
            raise RuntimeError(f"Upload failed for {file_path.name} ({resp.status}): {body[:500]}")
        print(f"Uploaded {file_path.name} successfully.", flush=True)
    finally:
        conn.close()


def submit_to_nvda_store(token: str) -> str:
    """
    Open the official NVDA Add-on Store registration issue on nvaccess/addon-datastore
    using GitHub GraphQL createIssue with issueTemplate='Add-on registration', which
    automatically applies the 'autoSubmissionFromIssue' label and triggers NV Access's bot.
    """
    download_url = f"https://github.com/{OWNER}/{REPO}/releases/download/{ADDON_TAG}/{ADDON_FILE}"
    source_url = f"https://github.com/{OWNER}/{REPO}"
    issue_body = (
        f"### Download URL\n\n{download_url}\n\n"
        f"### Source URL\n\n{source_url}\n\n"
        f"### Publisher\n\nÖmer Göktaş\n\n"
        f"### Channel\n\nstable\n\n"
        f"### License Name\n\nGPL v2\n\n"
        f"### License URL\n\nhttps://github.com/{OWNER}/{REPO}/blob/main/SESTEK_LICENSE_NOTICE.md\n"
    )
    mutation = """
    mutation($input: CreateIssueInput!) {
      createIssue(input: $input) {
        issue {
          number
          url
          labels(first: 10) { nodes { name } }
        }
      }
    }
    """
    _, res = api_request(
        "POST",
        "https://api.github.com/graphql",
        token,
        data={
            "query": mutation,
            "variables": {
                "input": {
                    "repositoryId": "R_kgDODeB9Ug",
                    "title": f"[Submit add-on]: Net Ses TTS {ADDON_TAG.lstrip('v')}",
                    "body": issue_body,
                    "issueTemplate": "Add-on registration",
                }
            },
        },
    )
    issue = res.get("data", {}).get("createIssue", {}).get("issue", {})
    url = issue.get("url", "")
    print(f"Submitted NVDA Add-on Store registration issue: {url}")
    return url


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish Net Ses TTS to GitHub and NVDA Add-on Store.")
    parser.add_argument("--create-repo", action="store_true", help="Create public GitHub repo if missing.")
    parser.add_argument("--upload-voices", action="store_true", help="Create voices-v1 release and upload voice ZIPs + voices.json.")
    parser.add_argument("--release-addon", action="store_true", help="Create v1.0.0 release and upload .nvda-addon.")
    parser.add_argument("--submit-store", action="store_true", help="Open official registration issue on nvaccess/addon-datastore.")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("ERROR: Set GITHUB_TOKEN environment variable first.", file=sys.stderr)
        return 1

    if args.create_repo:
        ensure_repo(token)

    if args.upload_voices:
        rel = ensure_release(
            token,
            VOICES_TAG,
            "Net Ses TTS Voice Packs (v1)",
            "On-demand downloadable Turkish voice packs for Net Ses TTS NVDA add-on (SHA-256 verified).",
        )
        for fname in [
            "voices.json",
            "gul16k.zip",
            "klasik_gul.zip",
            "gul_plus.zip",
            "gul_premium.zip",
            "levent16k.zip",
            "levent_plus.zip",
            "levent_klasik.zip",
            "sinan25.zip",
            "ersin16k.zip",
        ]:
            p = VOICES_DIR / fname
            if p.is_file():
                ct = "application/json" if fname.endswith(".json") else "application/zip"
                upload_asset(token, rel, p, content_type=ct)

    if args.release_addon:
        addon_path = DIST_DIR / ADDON_FILE
        if not addon_path.is_file():
            raise FileNotFoundError(f"Run python build.py first: {addon_path}")
        rel = ensure_release(
            token,
            ADDON_TAG,
            "Net Ses TTS 1.0.0",
            "Initial stable release of Net Ses TTS for NVDA 2024.1 - 2026.3+ (32-bit and 64-bit).",
        )
        upload_asset(token, rel, addon_path, content_type="application/octet-stream")

    if args.submit_store:
        submit_to_nvda_store(token)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
