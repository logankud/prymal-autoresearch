#!/usr/bin/env python3
"""
Export Klaviyo email campaign performance metrics (Reporting API).

Outputs:
- autoresearch/out/campaign_values_last_12_months.csv

Notes:
- Uses Klaviyo attribution as reported by campaign-values-reports.
- Grouping by campaign_message_id is required.
"""

import csv
import json
import os
import re
from typing import Any, Dict, List, Optional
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


def get_json(path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = urljoin(BASE, path)
    p = _normalize_params(params)
    if p:
        url += ("&" if "?" in url else "?") + urlencode(p)
    req = Request(url, headers=_headers(), method="GET")
    with urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def post_json(path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    url = urljoin(BASE, path)
    headers = dict(_headers())
    headers["content-type"] = "application/json"
    req = Request(url, headers=headers, method="POST", data=json.dumps(payload).encode("utf-8"))
    with urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def paged_get(path: str, params: Optional[Dict[str, Any]] = None, max_pages: int = 200) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    for _ in range(max_pages):
        p = dict(params or {})
        if cursor:
            p["page[cursor]"] = cursor
        payload = get_json(path, p)
        items.extend(payload.get("data") or [])
        nxt = (payload.get("links") or {}).get("next")
        if not nxt:
            break
        m = re.search(r"page\[cursor\]=([^&]+)", nxt)
        if not m:
            break
        cursor = m.group(1)
    return items


def ensure_out_dir() -> str:
    out_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "out")
    os.makedirs(out_dir, exist_ok=True)
    return out_dir


def find_placed_order_metric_id() -> str:
    # Metrics are cursor-paginated; we scan until we find a name matching "Placed Order".
    metrics = paged_get("/api/metrics", params={"fields[metric]": "name"}, max_pages=50)
    for m in metrics:
        name = (m.get("attributes") or {}).get("name") or ""
        if re.search(r"placed\s+order", name, re.I):
            mid = m.get("id")
            if mid:
                return mid
    raise RuntimeError("Could not find a metric id matching /Placed Order/i.")


def load_recent_campaign_map() -> Dict[str, Dict[str, Any]]:
    # This is used to add campaign name + scheduled_at to report output.
    campaigns = paged_get(
        "/api/campaigns",
        params={
            "filter": "equals(messages.channel,'email')",
            "sort": "-updated_at",
            "fields[campaign]": ["name", "scheduled_at", "updated_at", "status"],
        },
        max_pages=50,
    )
    out: Dict[str, Dict[str, Any]] = {}
    for c in campaigns:
        cid = c.get("id")
        a = c.get("attributes") or {}
        if not cid:
            continue
        out[cid] = {
            "campaign_name": a.get("name"),
            "scheduled_at": a.get("scheduled_at"),
            "updated_at": a.get("updated_at"),
            "status": a.get("status"),
        }
    return out


def write_csv(path: str, rows: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fieldnames})


def main() -> int:
    out_dir = ensure_out_dir()
    try:
        placed_order_id = find_placed_order_metric_id()
        campaign_map = load_recent_campaign_map()

        payload = {
            "data": {
                "type": "campaign-values-report",
                "attributes": {
                    "timeframe": {"key": "last_12_months"},
                    "conversion_metric_id": placed_order_id,
                    "statistics": [
                        "recipients",
                        "open_rate",
                        "click_rate",
                        "unsubscribe_rate",
                        "spam_complaint_rate",
                        "conversions",
                        "conversion_value",
                        "revenue_per_recipient",
                    ],
                    "group_by": ["campaign_message_id", "campaign_id", "send_channel"],
                },
            }
        }

        rep = post_json("/api/campaign-values-reports/", payload)
        results = (((rep.get("data") or {}).get("attributes") or {}).get("results") or [])

        rows: List[Dict[str, Any]] = []
        for r in results:
            g = r.get("groupings") or {}
            if g.get("send_channel") != "email":
                continue
            s = r.get("statistics") or {}
            cid = g.get("campaign_id")
            meta = campaign_map.get(cid or "", {})
            rows.append(
                {
                    "campaign_id": cid,
                    "campaign_message_id": g.get("campaign_message_id"),
                    "scheduled_at": meta.get("scheduled_at"),
                    "campaign_name": meta.get("campaign_name"),
                    "status": meta.get("status"),
                    "recipients": s.get("recipients"),
                    "open_rate": s.get("open_rate"),
                    "click_rate": s.get("click_rate"),
                    "unsubscribe_rate": s.get("unsubscribe_rate"),
                    "spam_complaint_rate": s.get("spam_complaint_rate"),
                    "conversions": s.get("conversions"),
                    "conversion_value": s.get("conversion_value"),
                    "revenue_per_recipient": s.get("revenue_per_recipient"),
                }
            )

        out_csv = os.path.join(out_dir, "campaign_values_last_12_months.csv")
        write_csv(
            out_csv,
            rows,
            [
                "campaign_id",
                "campaign_message_id",
                "scheduled_at",
                "campaign_name",
                "status",
                "recipients",
                "open_rate",
                "click_rate",
                "unsubscribe_rate",
                "spam_complaint_rate",
                "conversions",
                "conversion_value",
                "revenue_per_recipient",
            ],
        )

        print("Wrote:")
        print(f"- {out_csv}")
        print("")
        print(f"Rows exported: {len(rows)} (email)")
        print(f"Placed Order metric id: {placed_order_id}")
        return 0
    except (HTTPError, URLError) as e:
        print(f"HTTP error: {e}")
        return 1
    except Exception as e:
        print(f"Error: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
