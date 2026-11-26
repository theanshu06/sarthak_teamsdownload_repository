#!/usr/bin/env python3
"""
Download Microsoft Teams meeting recordings from OneDrive to your local machine.

Teams saves meeting recordings to the organizer's OneDrive, in the
"Recordings" folder. This script signs you in with your Microsoft 365
account (device-code sign-in: you open a link and type a short code), then
uses the Microsoft Graph API to download the recording.

Requirements:
    pip install msal requests

Examples:
    # List recordings in your OneDrive "Recordings" folder
    python download_teams_recording.py --list

    # Download every recording whose name contains "Weekly Sync"
    python download_teams_recording.py --name "Weekly Sync" --out ./recordings

    # Download the newest recording
    python download_teams_recording.py --latest

    # Download from a sharing link (e.g. copied from Teams chat or OneDrive)
    python download_teams_recording.py --url "https://contoso-my.sharepoint.com/:v:/g/personal/..."

    # Download everything in the Recordings folder
    python download_teams_recording.py --all
"""

import argparse
import base64
import os
import re
import sys
import time
from pathlib import Path

try:
    import msal
    import requests
except ImportError:
    sys.exit("Missing packages. Install them with:  pip install msal requests")

GRAPH = "https://graph.microsoft.com/v1.0"

# Public client ID of Microsoft's own "Microsoft Graph Command Line Tools" app.
# Works in most tenants without registering anything. If your organization blocks
# it, register your own app in Entra ID (Azure AD) as a public client with the
# delegated permission Files.Read.All and pass its ID via --client-id.
DEFAULT_CLIENT_ID = "14d82eec-204b-4c2f-b7e8-296a70dab67e"
SCOPES = ["Files.Read"]  # user-consentable; "Files.Read.All" needs admin consent in many tenants

VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".m4a", ".mp3")
CACHE_FILE = Path.home() / ".teams_recording_token_cache.json"


# --------------------------------------------------------------------------- #
# Authentication
# --------------------------------------------------------------------------- #
def get_token(client_id: str, tenant: str, scopes=None) -> str:
    scopes = scopes or SCOPES
    cache = msal.SerializableTokenCache()
    if CACHE_FILE.exists():
        cache.deserialize(CACHE_FILE.read_text())

    app = msal.PublicClientApplication(
        client_id,
        authority=f"https://login.microsoftonline.com/{tenant}",
        token_cache=cache,
    )

    result = None
    accounts = app.get_accounts()
    if accounts:
        result = app.acquire_token_silent(scopes, account=accounts[0])

    if not result:
        flow = app.initiate_device_flow(scopes=scopes)
        if "user_code" not in flow:
            sys.exit(f"Could not start sign-in: {flow.get('error_description', flow)}")
        print("\n" + flow["message"] + "\n")  # tells you the URL and code
        result = app.acquire_token_by_device_flow(flow)

    if "access_token" not in result:
        sys.exit(f"Sign-in failed: {result.get('error_description', result)}")

    if cache.has_state_changed:
        CACHE_FILE.write_text(cache.serialize())
        try:
            os.chmod(CACHE_FILE, 0o600)
        except OSError:
            pass

    return result["access_token"]


# --------------------------------------------------------------------------- #
# Graph helpers
# --------------------------------------------------------------------------- #
class Graph:
    def __init__(self, token: str):
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token}"

    def get(self, url: str, **kw) -> dict:
        if not url.startswith("http"):
            url = GRAPH + url
        for attempt in range(5):
            r = self.s.get(url, timeout=60, **kw)
            if r.status_code in (429, 503, 504):  # throttled / busy
                wait = int(r.headers.get("Retry-After", 2 ** attempt))
                time.sleep(wait)
                continue
            if r.status_code >= 400:
                raise GraphError(r)
            return r.json()
        raise GraphError(r)

    def list_folder(self, folder: str) -> list:
        url = f"/me/drive/root:/{requests.utils.quote(folder)}:/children?$top=200"
        items = []
        while url:
            data = self.get(url)
            items.extend(data.get("value", []))
            url = data.get("@odata.nextLink")
        return items

    def item_from_share_url(self, share_url: str) -> dict:
        encoded = base64.urlsafe_b64encode(share_url.strip().encode()).decode().rstrip("=")
        return self.get(f"/shares/u!{encoded}/driveItem")

    def refresh_item(self, item: dict) -> dict:
        """Re-fetch an item so it carries a fresh pre-authenticated download URL."""
        drive_id = item.get("parentReference", {}).get("driveId")
        if drive_id:
            return self.get(f"/drives/{drive_id}/items/{item['id']}")
        return self.get(f"/me/drive/items/{item['id']}")


class GraphError(Exception):
    def __init__(self, resp):
        try:
            msg = resp.json().get("error", {}).get("message", resp.text)
        except ValueError:
            msg = resp.text
        super().__init__(f"HTTP {resp.status_code}: {msg}")
        self.status = resp.status_code


# --------------------------------------------------------------------------- #
# Download
# --------------------------------------------------------------------------- #
def safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "recording.mp4"


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def download_item(graph: Graph, item: dict, out_dir: Path, overwrite: bool) -> None:
    item = graph.refresh_item(item)
    name = safe_name(item["name"])
    total = item.get("size", 0)
    dest = out_dir / name
    part = dest.with_suffix(dest.suffix + ".part")

    if dest.exists() and not overwrite and dest.stat().st_size == total:
        print(f"✓ Already downloaded: {dest}")
        return

    url = item.get("@microsoft.graph.downloadUrl")
    if not url:
        raise RuntimeError(
            f"No download link for '{item['name']}'. Downloads of this recording may be "
            "blocked by your organization's policy (common for recordings you don't own). "
            "Ask the meeting organizer to download it or to change the file's permissions."
        )

    # Resume a partial download if one exists
    start = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={start}-"} if start else {}

    print(f"↓ {item['name']}  ({human(total)})")
    with requests.get(url, headers=headers, stream=True, timeout=120) as r:
        if start and r.status_code != 206:  # server ignored Range; start over
            start = 0
        r.raise_for_status()
        mode = "ab" if start else "wb"
        done = start
        t0 = time.time()
        with open(part, mode) as f:
            for chunk in r.iter_content(chunk_size=4 * 1024 * 1024):
                f.write(chunk)
                done += len(chunk)
                speed = (done - start) / max(time.time() - t0, 0.001)
                pct = f"{done / total * 100:5.1f}%" if total else ""
                print(f"\r  {pct}  {human(done)} / {human(total)}  {human(speed)}/s   ",
                      end="", flush=True)
    print()

    if total and part.stat().st_size != total:
        raise RuntimeError("Download incomplete; run the script again to resume.")
    part.replace(dest)
    print(f"✓ Saved to {dest.resolve()}")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    p = argparse.ArgumentParser(description="Download Teams meeting recordings from OneDrive.")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true", help="List recordings and exit")
    g.add_argument("--url", help="Sharing link to the recording")
    g.add_argument("--name", help="Download recordings whose name contains this text")
    g.add_argument("--latest", action="store_true", help="Download the most recent recording")
    g.add_argument("--all", action="store_true", help="Download every recording in the folder")
    p.add_argument("--folder", default="Recordings",
                   help='OneDrive folder to look in (default: "Recordings")')
    p.add_argument("--out", default=".", help="Local folder to save into (default: current)")
    p.add_argument("--overwrite", action="store_true", help="Re-download files that already exist")
    p.add_argument("--client-id", default=DEFAULT_CLIENT_ID, help="Entra ID app (client) ID")
    p.add_argument("--tenant", default="organizations",
                   help="Tenant ID or domain (default: organizations)")
    p.add_argument("--scope", action="append",
                   help="Graph scope to request (repeatable). Default: Files.Read")
    p.add_argument("--logout", action="store_true", help="Delete the cached sign-in first")
    args = p.parse_args()

    if args.logout and CACHE_FILE.exists():
        CACHE_FILE.unlink()

    graph = Graph(get_token(args.client_id, args.tenant, args.scope))
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        if args.url:
            targets = [graph.item_from_share_url(args.url)]
        else:
            items = [i for i in graph.list_folder(args.folder)
                     if "file" in i and i["name"].lower().endswith(VIDEO_EXTS)]
            items.sort(key=lambda i: i.get("lastModifiedDateTime", ""), reverse=True)
            if not items:
                sys.exit(f'No recordings found in OneDrive folder "{args.folder}".')

            if args.list:
                print(f'\nRecordings in "{args.folder}" (newest first):\n')
                for i in items:
                    when = i.get("lastModifiedDateTime", "")[:16].replace("T", " ")
                    print(f"  {when}  {human(i.get('size', 0)):>10}  {i['name']}")
                return
            if args.latest:
                targets = items[:1]
            elif args.name:
                targets = [i for i in items if args.name.lower() in i["name"].lower()]
                if not targets:
                    sys.exit(f'No recording name contains "{args.name}". Try --list.')
            else:
                targets = items
    except GraphError as e:
        if e.status == 404:
            sys.exit(f"Not found: {e}\nCheck the folder name or link.")
        if e.status in (401, 403):
            sys.exit(f"Access denied: {e}\nYou may not have permission to this file, "
                     "or your org requires admin consent for this app (see --client-id).")
        raise

    failures = 0
    for item in targets:
        try:
            download_item(graph, item, out_dir, args.overwrite)
        except (GraphError, RuntimeError, requests.RequestException) as e:
            failures += 1
            print(f"\n✗ {item.get('name')}: {e}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Run again to resume the partial download.")
