from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from llm import RemediationRecommendation


def write_incident_markdown(
    incidents_dir: str,
    app_name: str,
    detection_details: str,
    recommendation: RemediationRecommendation,
    proposed_change: str,
    rollback_command: str,
    pull_request_url: Optional[str] = None,
) -> str:
    output_dir = Path(incidents_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_app = app_name.replace("/", "-").replace(" ", "-")
    path = output_dir / f"{timestamp}-{safe_app}.md"

    pr_line = pull_request_url or "No PR created"

    content = f"""# Kubernetes Incident Report

- Timestamp (UTC): {timestamp}
- App: {app_name}
- Confidence: {recommendation.confidence}
- PR: {pr_line}

## Detection Details

{detection_details}

## Root Cause

{recommendation.root_cause}

## Proposed Change

{proposed_change}

## Rollback Command

```bash
{rollback_command}
```
"""

    path.write_text(content, encoding="utf-8")
    return str(path)
