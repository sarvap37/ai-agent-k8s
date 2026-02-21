from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests


@dataclass
class ArgoCDAppStatus:
    app_name: str
    sync_status: str
    health_status: str
    is_healthy: bool
    conditions: list


class ArgoCDError(Exception):
    pass


class ArgoCDClient:
    def __init__(self, server_url: str, auth_token: str) -> None:
        self.server_url = server_url.rstrip("/")
        self.auth_token = auth_token
        self.headers = {
            "Authorization": f"Bearer {auth_token}",
            "Content-Type": "application/json",
        }

    def get_app_status(self, app_name: str) -> ArgoCDAppStatus:
        """Fetch ArgoCD application status."""
        url = f"{self.server_url}/api/v1/applications/{app_name}"
        try:
            response = requests.get(url, headers=self.headers, timeout=10)
            if response.status_code == 401:
                raise ArgoCDError("Invalid ArgoCD auth token")
            if response.status_code == 404:
                raise ArgoCDError(f"ArgoCD app '{app_name}' not found")
            if response.status_code != 200:
                raise ArgoCDError(
                    f"Failed to fetch app status: {response.status_code} {response.text}"
                )
        except requests.RequestException as exc:
            raise ArgoCDError(f"Connection error to ArgoCD: {exc}") from exc

        data = response.json()
        status = data.get("status", {})

        sync_status = status.get("sync", {}).get("status", "Unknown")
        health_status = status.get("health", {}).get("status", "Unknown")
        conditions = status.get("conditions", [])

        is_healthy = (
            sync_status == "Synced" and health_status == "Healthy"
        )

        return ArgoCDAppStatus(
            app_name=app_name,
            sync_status=sync_status,
            health_status=health_status,
            is_healthy=is_healthy,
            conditions=conditions,
        )

    def validate_app_ready_for_remediation(self, app_name: str) -> Dict[str, Any]:
        """Check if app is in a safe state for remediation."""
        status = self.get_app_status(app_name)

        if status.sync_status != "Synced":
            return {
                "safe": False,
                "reason": f"App not synced (status={status.sync_status}); wait for ArgoCD sync to complete",
            }

        if status.health_status != "Healthy":
            return {
                "safe": False,
                "reason": f"App not healthy (status={status.health_status}); cannot remediate unhealthy baseline",
            }

        return {
            "safe": True,
            "reason": "App is synced and healthy; safe to proceed with remediation",
            "app_status": status,
        }
