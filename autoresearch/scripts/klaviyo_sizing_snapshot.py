#!/usr/bin/env python3
"""
Read-only sizing snapshot for Klaviyo.

Outputs:
- autoresearch/out/lists.csv
- autoresearch/out/segments.csv
"""

import csv
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen


BASE = "https://a.klaviyo.com"
DEFAULT_REVISION = "2026-04-15"


def _get_env_api_key() -> str:
    api_key = os.environ.get("KLAVIYO_PRIVATE_API_KEY") or os.environ.get("KLAVIYO_API_KEY")
    if not api_key:
        raise RuntimeError("Missing env var KLAVIYO_PRIVATE_API_KEY (or KLAVIYO_API_KEY).")
    return api_key


def _headers() -> Dict[str, str]:
    return {
        "Authorization": f"Klaviyo-API-Key {_get_env_api_key()}",
        "accept": "application/json",
        "revision": os.environ.get("KLAVIYO_REVISION") or DEFAULT_REVISION,
    }


def _normalize_params(params: Optional[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not params:
        return out
    for k, v in params.items():
        if isinstance(v, (list, tuple)):
            out[k] = ",".join(str(x) for x in v)
        else:
            out[k] = str(v)
    return out


def http_json(path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = urljoin(BASE, path)
    p = _normalize_params(params)
    if p:
        url += ("&" if "?" in url else "?") + urlencode(p)
    req = Request(url, headers=_headers(), method="GET")
    with urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def paged_get(path: str, params: Optional[Dict[str, Any]] = None, max_pages: int = 200) -> List[Dict[str, Any]]:
    """
    Cursor-based pagination.

    Note: Some Klaviyo endpoints (e.g., /api/lists) do not accept page[size] and may default
    to a fixed page size. Safest approach is to follow links.next until exhausted.
    """
    items: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    for _ in range(max_pages):
        p = dict(params or {})
        if cursor:
            p["page[cursor]"] = cursor
        payload = http_json(path, p)
        items.extend(payload.get("data") or [])
        nxt = (payload.get("links") or {}).get("next")
        if not nxt:
            break
        m = re.search(r"page\[cursor\]=([^&]+)", nxt)
        if not m:
            break
        cursor = m.group(1)
    return items


def safe_get(obj: Dict[str, Any], *keys: str) -> Any:
    cur: Any = obj
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def fmt_int(x: Any) -> Optional[int]:
    try:
        return int(x)
    except Exception:
        return None


def polite_sleep() -> None:
    # profile_count additional-fields endpoints are rate limited.
    time.sleep(1.05)


def ensure_out_dir() -> str:
    out_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "out")
    os.makedirs(out_dir, exist_ok=True)
    return out_dir


def write_csv(path: str, rows: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fieldnames})


def main() -> int:
    out_dir = ensure_out_dir()
    try:
        lists = paged_get("/api/lists", params={"fields[list]": ["name"]})
        list_rows: List[Dict[str, Any]] = []
        for l in lists:
            lid = l.get("id")
            name = safe_get(l, "attributes", "name")
            if not lid:
                continue
            detail = http_json(
                f"/api/lists/{lid}",
                params={"fields[list]": ["name"], "additional-fields[list]": ["profile_count"]},
            )
            pc = fmt_int(safe_get(detail, "data", "attributes", "profile_count"))
            list_rows.append({"id": lid, "name": name, "profile_count": pc})
            polite_sleep()
        list_rows.sort(key=lambda r: (r["profile_count"] is None, -(r["profile_count"] or 0)))

        segments = paged_get("/api/segments", params={"fields[segment]": ["name"]})
        seg_rows: List[Dict[str, Any]] = []
        for s in segments:
            sid = s.get("id")
            name = safe_get(s, "attributes", "name") or ""
            if not sid:
                continue
            detail = http_json(
                f"/api/segments/{sid}",
                params={"fields[segment]": ["name"], "additional-fields[segment]": ["profile_count"]},
            )
            pc = fmt_int(safe_get(detail, "data", "attributes", "profile_count"))
            seg_rows.append({"id": sid, "name": name, "profile_count": pc})
            polite_sleep()
        seg_rows.sort(key=lambda r: (r["profile_count"] is None, -(r["profile_count"] or 0)))

        lists_csv = os.path.join(out_dir, "lists.csv")
        seg_csv = os.path.join(out_dir, "segments.csv")
        write_csv(lists_csv, list_rows, ["id", "name", "profile_count"])
        write_csv(seg_csv, seg_rows, ["id", "name", "profile_count"])

        print("Wrote:")
        print(f"- {lists_csv}")
        print(f"- {seg_csv}")
        print("")
        print(f"Lists: {len(list_rows)} total; top 5 by size:")
        for r in list_rows[:5]:
            print(f"- {r['profile_count']}  {r['name']} (id={r['id']})")
        print("")
        print(f"Segments: {len(seg_rows)} total; top 5 by size:")
        for r in seg_rows[:5]:
            print(f"- {r['profile_count']}  {r['name']} (id={r['id']})")

        return 0
    except (HTTPError, URLError) as e:
        print(f"HTTP error: {e}")
        return 1
    except Exception as e:
        print(f"Error: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
