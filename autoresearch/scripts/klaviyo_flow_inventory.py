#!/usr/bin/env python3
"""Inventory Klaviyo flows (read-only).

What it does:
- Lists flows and their status/trigger.
- For each flow, fetches flow-actions and identifies send-email steps.
- For each email step, pulls subject/preview/from/template_id.
- Optionally fetches template html/text (some templates error on newer revisions; we use a stable revision).

Outputs (gitignored):
- autoresearch/out/flows_inventory.json
- autoresearch/out/flows_inventory.md

Notes:
- This script avoids printing full HTML to stdout.
- Requires KLAVIYO_PRIVATE_API_KEY in env.
"""

import json
import os
import re
import time
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen


BASE = "https://a.klaviyo.com"
# Some older templates 500 on newer revisions. This revision successfully returns html/text for
# at least one known legacy template in this account.
CORE_REVISION = os.environ.get("KLAVIYO_REVISION") or "2026-04-15"
TEMPLATE_REVISION = os.environ.get("KLAVIYO_TEMPLATE_REVISION") or "2024-10-15"


def api_key() -> str:
    k = os.environ.get("KLAVIYO_PRIVATE_API_KEY") or os.environ.get("KLAVIYO_API_KEY")
    if not k:
        raise RuntimeError("Missing env var KLAVIYO_PRIVATE_API_KEY (or KLAVIYO_API_KEY).")
    return k


def headers_for(revision: str) -> Dict[str, str]:
    return {
        "Authorization": f"Klaviyo-API-Key {api_key()}",
        "accept": "application/json",
        "revision": revision,
    }


# Default headers for most endpoints (flows/actions/etc).
def headers() -> Dict[str, str]:
    return headers_for(CORE_REVISION)


def normalize_params(params: Optional[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not params:
        return out
    for k, v in params.items():
        if isinstance(v, (list, tuple)):
            out[k] = ",".join(str(x) for x in v)
        else:
            out[k] = str(v)
    return out


def http_json(method: str, path_or_url: str, params: Optional[Dict[str, Any]] = None, payload: Any = None, revision_override: Optional[str] = None) -> Dict[str, Any]:
    if path_or_url.startswith("http"):
        url = path_or_url
    else:
        url = urljoin(BASE, path_or_url)

    p = normalize_params(params)
    if p:
        url += ("&" if "?" in url else "?") + urlencode(p)

    data = None
    req_headers = dict(headers_for(revision_override or CORE_REVISION))
    if payload is not None:
        req_headers["content-type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = Request(url, headers=req_headers, method=method, data=data)

    last: Optional[Exception] = None
    for i in range(6):
        try:
            with urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except URLError as e:
            last = e
            time.sleep(0.6 * (i + 1))
        except HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8")
            except Exception:
                pass
            raise RuntimeError(f"HTTPError {e.code} {e.reason} for {url}: {body[:800]}")

    raise RuntimeError(f"URLError after retries for {url}: {last}")


def paged_get(path: str, params: Optional[Dict[str, Any]] = None, max_pages: int = 200) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    for _ in range(max_pages):
        p = dict(params or {})
        if cursor:
            p["page[cursor]"] = cursor
        payload = http_json("GET", path, params=p)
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


def get_template(template_id: str) -> Dict[str, Any]:
    return http_json("GET", f"/api/templates/{template_id}", revision_override=TEMPLATE_REVISION)


def main() -> int:
    out_dir = ensure_out_dir()

    flows = paged_get("/api/flows", params={"fields[flow]": ["name", "status", "trigger_type", "archived", "created", "updated"]})

    flow_rows: List[Dict[str, Any]] = []
    for f in flows:
        fid = f.get("id")
        a = f.get("attributes") or {}
        if not fid:
            continue
        flow_rows.append(
            {
                "id": fid,
                "name": a.get("name"),
                "status": a.get("status"),
                "trigger_type": a.get("trigger_type"),
                "archived": a.get("archived"),
                "created": a.get("created"),
                "updated": a.get("updated"),
            }
        )

    inventory: Dict[str, Any] = {
        "core_revision": CORE_REVISION,
        "template_revision": TEMPLATE_REVISION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "flows": [],
    }

    for fr in flow_rows:
        fid = fr["id"]
        actions = paged_get(f"/api/flows/{fid}/flow-actions")

        email_steps: List[Dict[str, Any]] = []
        for act in actions:
            act_id = act.get("id")
            defn = (act.get("attributes") or {}).get("definition") or {}
            if defn.get("type") != "send-email":
                continue

            msg = ((defn.get("data") or {}).get("message") or {})
            step: Dict[str, Any] = {
                "flow_action_id": act_id,
                "message_id": msg.get("id"),
                "message_name": msg.get("name"),
                "status": ((defn.get("data") or {}).get("status")),
                "from_email": msg.get("from_email"),
                "from_label": msg.get("from_label"),
                "subject_line": msg.get("subject_line"),
                "preview_text": msg.get("preview_text"),
                "template_id": msg.get("template_id"),
                "smart_sending_enabled": msg.get("smart_sending_enabled"),
                "transactional": msg.get("transactional"),
            }

            tid = msg.get("template_id")
            if tid:
                try:
                    t = get_template(tid)
                    ta = (t.get("data") or {}).get("attributes") or {}
                    html = ta.get("html") or ""
                    text = ta.get("text") or ""
                    step["template"] = {
                        "template_name": ta.get("name"),
                        "editor_type": ta.get("editor_type"),
                        "updated": ta.get("updated"),
                        "html_len": len(html),
                        "text_len": len(text),
                        "text_snippet": (text[:280].replace("\n", " ") + ("..." if len(text) > 280 else "")) if text else "",
                    }
                except Exception as e:
                    # Template fetch failures shouldn't block inventory.
                    step["template_error"] = str(e)[:400]

            email_steps.append(step)

        inventory["flows"].append({**fr, "email_steps": email_steps, "email_steps_count": len(email_steps)})

    # Write outputs
    json_path = os.path.join(out_dir, "flows_inventory.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(inventory, f, indent=2)

    # Small markdown summary for quick scanning
    md_path = os.path.join(out_dir, "flows_inventory.md")
    flows_sorted = sorted(inventory["flows"], key=lambda x: (x.get("status") != "live", -int(x.get("email_steps_count") or 0), x.get("name") or ""))
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(f"# Klaviyo Flows Inventory\n\n")
        f.write(f"Generated: {inventory['generated_at']}\n")
        f.write(f"Core revision: {inventory['core_revision']}\n")
        f.write(f"Template revision: {inventory['template_revision']}\n\n")
        for flow in flows_sorted:
            f.write(f"## {flow.get('name')}\n")
            f.write(f"- id: {flow.get('id')}\n")
            f.write(f"- status: {flow.get('status')}\n")
            f.write(f"- trigger_type: {flow.get('trigger_type')}\n")
            f.write(f"- email_steps: {flow.get('email_steps_count')}\n")
            for step in flow.get("email_steps") or []:
                f.write(f"- step: {step.get('message_name')} | {step.get('status')} | subject: {step.get('subject_line')}\n")
            f.write("\n")

    # Print a small terminal summary
    live = [f for f in inventory["flows"] if f.get("status") == "live" and not f.get("archived")]
    print(f"Flows total: {len(inventory['flows'])} (live={len(live)})")
    top = sorted(live, key=lambda x: -(x.get("email_steps_count") or 0))[:10]
    print("Top live flows by email steps:")
    for flow in top:
        print(f"- {flow.get('email_steps_count'):>2} steps | {flow.get('name')} (id={flow.get('id')}, trigger={flow.get('trigger_type')})")

    print("\nWrote:")
    print(f"- {json_path}")
    print(f"- {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
