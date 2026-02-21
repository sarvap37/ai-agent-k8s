from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests
import yaml
from git import Repo


class SafetyError(Exception):
    pass


@dataclass
class GitOpsResult:
    branch_name: str
    commit_sha: str
    pull_request_url: str
    changed_file: str
    change_summary: str


class GitOpsManager:
    MAX_MEMORY_MI = 2048

    def __init__(
        self,
        repo_path: str,
        github_token: str,
        github_repo: str,
        base_branch: str = "main",
    ) -> None:
        self.repo_root = Path(repo_path).resolve()
        self.repo = Repo(self.repo_root)
        self.github_token = github_token
        self.github_repo = github_repo
        self.base_branch = base_branch

    def remediate_and_create_pr(
        self,
        target_resource: str,
        suggested_fix_type: str,
        patch_values: Dict[str, Any],
        reason: str,
    ) -> GitOpsResult:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        branch_name = f"remediation/{target_resource}-{timestamp}".replace("_", "-")
        self._create_branch(branch_name)

        changed_file, summary = self._apply_manifest_change(
            target_resource=target_resource,
            suggested_fix_type=suggested_fix_type,
            patch_values=patch_values,
        )

        self.repo.git.add(changed_file)
        commit = self.repo.index.commit(
            f"fix({target_resource}): automated remediation\n\nCause: {reason}"
        )

        remote = self.repo.remote(name="origin")
        remote.push(refspec=f"{branch_name}:{branch_name}")

        pr_url = self._open_pr(branch_name, target_resource, summary, reason)

        return GitOpsResult(
            branch_name=branch_name,
            commit_sha=commit.hexsha,
            pull_request_url=pr_url,
            changed_file=changed_file,
            change_summary=summary,
        )

    def _create_branch(self, branch_name: str) -> None:
        self.repo.git.checkout(self.base_branch)
        self.repo.git.pull("origin", self.base_branch)
        self.repo.git.checkout("-b", branch_name)

    def _apply_manifest_change(
        self,
        target_resource: str,
        suggested_fix_type: str,
        patch_values: Dict[str, Any],
    ) -> Tuple[str, str]:
        manifest_path, docs, target_doc_index = self._find_target_deployment_manifest(target_resource)
        target_doc = docs[target_doc_index]

        if target_doc.get("kind") == "CustomResourceDefinition":
            raise SafetyError("Refusing to edit CRDs")

        if suggested_fix_type == "resource_limit_increase":
            memory_limit = str(patch_values.get("memory_limit", "")).strip()
            if not memory_limit:
                raise SafetyError("memory_limit is required for resource_limit_increase")
            self._validate_memory_limit(memory_limit)
            summary = self._increase_memory_limit(target_doc, memory_limit)

        elif suggested_fix_type == "replica_scale":
            summary = self._increase_replicas(target_doc)

        else:
            raise SafetyError("Unsupported fix type")

        with manifest_path.open("w", encoding="utf-8") as f:
            yaml.safe_dump_all(docs, f, sort_keys=False)

        return str(manifest_path.relative_to(self.repo_root)), summary

    def _find_target_deployment_manifest(
        self,
        target_resource: str,
    ) -> Tuple[Path, List[Dict[str, Any]], int]:
        candidates = list(self.repo_root.rglob("*.yaml")) + list(self.repo_root.rglob("*.yml"))

        for path in candidates:
            if ".git" in path.parts:
                continue
            try:
                docs = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
            except Exception:
                continue

            for idx, doc in enumerate(docs):
                if not isinstance(doc, dict):
                    continue
                if doc.get("kind") != "Deployment":
                    continue
                metadata = doc.get("metadata") or {}
                if metadata.get("name") == target_resource:
                    return path, docs, idx

        raise SafetyError(f"Could not find Deployment manifest for '{target_resource}'")

    def _validate_memory_limit(self, memory_limit: str) -> None:
        if not memory_limit.endswith("Mi"):
            raise SafetyError("Only Mi memory limits are accepted")

        try:
            value_mi = int(memory_limit[:-2])
        except ValueError as exc:
            raise SafetyError("Invalid memory_limit format") from exc

        if value_mi <= 0:
            raise SafetyError("memory_limit must be positive")

        # Safety rail: never exceed 2Gi for automated changes.
        if value_mi > self.MAX_MEMORY_MI:
            raise SafetyError("memory_limit exceeds allowed 2Gi cap")

    def _increase_memory_limit(self, deployment_doc: Dict[str, Any], memory_limit: str) -> str:
        spec = deployment_doc.setdefault("spec", {})
        template = spec.setdefault("template", {})
        pod_spec = template.setdefault("spec", {})
        containers = pod_spec.get("containers") or []

        if not containers:
            raise SafetyError("Deployment has no containers to patch")

        container = containers[0]
        resources = container.setdefault("resources", {})
        limits = resources.setdefault("limits", {})

        old_memory = limits.get("memory", "<unset>")
        limits["memory"] = memory_limit

        return (
            f"Updated deployment '{deployment_doc.get('metadata', {}).get('name')}' "
            f"container '{container.get('name')}' memory limit: {old_memory} -> {memory_limit}"
        )

    def _increase_replicas(self, deployment_doc: Dict[str, Any]) -> str:
        spec = deployment_doc.setdefault("spec", {})
        current = int(spec.get("replicas", 1))

        # Safety rail: automated logic can scale up by only +1 and never to zero.
        new_value = max(1, current + 1)
        spec["replicas"] = new_value

        return (
            f"Scaled deployment '{deployment_doc.get('metadata', {}).get('name')}' "
            f"replicas: {current} -> {new_value}"
        )

    def _open_pr(
        self,
        branch_name: str,
        target_resource: str,
        summary: str,
        reason: str,
    ) -> str:
        url = f"https://api.github.com/repos/{self.github_repo}/pulls"
        headers = {
            "Authorization": f"Bearer {self.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        body = {
            "title": f"Automated remediation for {target_resource}",
            "head": branch_name,
            "base": self.base_branch,
            "body": (
                "Automated GitOps remediation proposal.\n\n"
                f"Reason: {reason}\n"
                f"Change: {summary}\n\n"
                "Safety checks applied:\n"
                "- No direct cluster mutation\n"
                "- No resource deletion\n"
                "- No CRD edits\n"
                "- One remediation per run\n"
            ),
            "draft": False,
        }

        response = requests.post(url, headers=headers, json=body, timeout=30)
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Failed to open PR: {response.status_code} {response.text}")

        data = response.json()
        return data["html_url"]
