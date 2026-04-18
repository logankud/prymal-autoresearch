# Autoresearch MVP (Klaviyo-first)

This folder contains a minimal "autoresearch" harness for Prymal marketing:

- Pull audience sizes (lists + segments) so we can size experiments.
- Pull campaign performance metrics so we can pick the right optimization metric and cadence.
- Store results locally in `autoresearch/out/` (gitignored).

## Setup

Set your Klaviyo private API key in an env var:

```bash
export KLAVIYO_PRIVATE_API_KEY="..."
```

Optional (Klaviyo API revision header; default is fine):

```bash
export KLAVIYO_REVISION="2026-04-15"
```

## Run

Sizing snapshot (lists/segments + counts):

```bash
python3 autoresearch/scripts/klaviyo_sizing_snapshot.py
```

Campaign performance export (email, last 12 months):

```bash
python3 autoresearch/scripts/klaviyo_campaign_export.py
```

