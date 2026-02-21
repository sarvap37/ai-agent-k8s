from __future__ import annotations

import argparse
import json
import os
from typing import Optional

from argocd_client import ArgoCDClient, ArgoCDError
from gitops import GitOpsManager, SafetyError
from incident_writer import write_incident_markdown
from kubernetes_client import KubernetesHealthInspector
from llm import LLMAdvisor, RemediationRecommendation


def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _build_detection_details(issue_summary: dict, diagnostics_payload: dict) -> str:
    return (
        f"Pod: {issue_summary['namespace']}/{issue_summary['pod_name']}\n"
        f"Reasons: {', '.join(issue_summary['reasons'])}\n"
        f"Restart Count: {issue_summary['restart_count']}\n\n"
        f"Pod Describe:\n{diagnostics_payload['pod_describe']}\n\n"
        f"Logs (last 50):\n{diagnostics_payload['logs_last_50']}\n\n"
        f"Events:\n{diagnostics_payload['events']}"
    )


def _dry_recommendation() -> RemediationRecommendation:
    return RemediationRecommendation(
        root_cause="No recommendation generated",
        suggested_fix_type="resource_limit_increase",
        target_resource="unknown",
        patch_values={},
        confidence=0,
    )


def run(
    dry_run: bool = False,
    namespace_override: Optional[str] = None,
    max_pods: Optional[int] = None,
    argocd_enabled: bool = False,
) -> None:
    namespace = namespace_override or os.getenv("K8S_NAMESPACE")
    confidence_threshold = int(os.getenv("CONFIDENCE_THRESHOLD", "70"))
    argocd_app_name = os.getenv("ARGOCD_APP_NAME")

    inspector = KubernetesHealthInspector()
    unhealthy = inspector.list_unhealthy_pods(namespace=namespace)

    # Deterministic prioritization: most restarts first, then stable lexical tie-break.
    unhealthy = sorted(
        unhealthy,
        key=lambda pod: (-pod.restart_count, pod.namespace, pod.pod_name),
    )

    if max_pods is not None:
        unhealthy = unhealthy[:max_pods]

    if not unhealthy:
        print("No unhealthy pods found.")
        return

    # Optional ArgoCD pre-flight check: app must be Synced and Healthy before remediation.
    if argocd_enabled and argocd_app_name:
        argocd_server = _required_env("ARGOCD_SERVER")
        argocd_auth_token = _required_env("ARGOCD_AUTH_TOKEN")
        argocd = ArgoCDClient(server_url=argocd_server, auth_token=argocd_auth_token)

        try:
            check = argocd.validate_app_ready_for_remediation(argocd_app_name)
            if not check["safe"]:
                print(f"ArgoCD pre-flight check failed: {check['reason']}")
                incidents_dir = os.getenv("INCIDENTS_DIR", "incidents")
                issue_sample = unhealthy[0]
                incident_path = write_incident_markdown(
                    incidents_dir=incidents_dir,
                    app_name=argocd_app_name,
                    detection_details=(
                        f"Unhealthy pods found but ArgoCD baseline is not Synced+Healthy.\n"
                        f"ArgoCD reason: {check['reason']}"
                    ),
                    recommendation=_dry_recommendation(),
                    proposed_change="Blocked: awaiting ArgoCD sync completion.",
                    rollback_command="No action taken.",
                    pull_request_url=None,
                )
                print(f"Incident file: {incident_path}")
                return
        except ArgoCDError as exc:
            print(f"ArgoCD error (continuing without validation): {exc}")

    # Safety rail: exactly one remediation candidate per run.
    issue = unhealthy[0]
    diagnostics = inspector.collect_diagnostics(issue)
    payload = KubernetesHealthInspector.diagnostics_to_prompt_payload(diagnostics)

    issue_summary = payload["pod_issue"]
    detection_details = _build_detection_details(issue_summary, payload)

    openai_api_key = _required_env("OPENAI_API_KEY")
    llm_model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    llm = LLMAdvisor(api_key=openai_api_key, model=llm_model)

    recommendation = llm.analyze(payload)
    print(f"LLM recommendation: {json.dumps(recommendation.__dict__, indent=2)}")

    incidents_dir = os.getenv("INCIDENTS_DIR", "incidents")

    if recommendation.confidence < confidence_threshold:
        incident_path = write_incident_markdown(
            incidents_dir=incidents_dir,
            app_name=issue_summary.get("owner_name") or issue_summary["pod_name"],
            detection_details=detection_details,
            recommendation=recommendation,
            proposed_change="No change created due to low confidence.",
            rollback_command="No rollback required.",
        )
        print(
            f"Confidence {recommendation.confidence} below threshold {confidence_threshold}. "
            f"Incident file: {incident_path}"
        )
        return

    if dry_run:
        incident_path = write_incident_markdown(
            incidents_dir=incidents_dir,
            app_name=recommendation.target_resource or issue_summary["pod_name"],
            detection_details=detection_details,
            recommendation=recommendation,
            proposed_change=(
                "Dry-run mode enabled. No branch, commit, push, or PR created. "
                f"Suggested fix: {recommendation.suggested_fix_type} with "
                f"patch_values={recommendation.patch_values}"
            ),
            rollback_command="No rollback required (dry-run).",
            pull_request_url=None,
        )
        print(f"Dry-run mode: incident file written: {incident_path}")
        return

    github_token = _required_env("GITHUB_TOKEN")
    github_repo = _required_env("GITHUB_REPO")
    gitops_repo_path = os.getenv("GITOPS_REPO_PATH", ".")
    github_base_branch = os.getenv("GITHUB_BASE_BRANCH", "main")

    gitops = GitOpsManager(
        repo_path=gitops_repo_path,
        github_token=github_token,
        github_repo=github_repo,
        base_branch=github_base_branch,
    )

    try:
        result = gitops.remediate_and_create_pr(
            target_resource=recommendation.target_resource,
            suggested_fix_type=recommendation.suggested_fix_type,
            patch_values=recommendation.patch_values,
            reason=recommendation.root_cause,
        )
        proposed_change = result.change_summary
        rollback_command = f"git revert {result.commit_sha}"
        pr_url: Optional[str] = result.pull_request_url
    except SafetyError as exc:
        proposed_change = f"Change blocked by safety rail: {exc}"
        rollback_command = "No rollback required."
        pr_url = None

    incident_path = write_incident_markdown(
        incidents_dir=incidents_dir,
        app_name=recommendation.target_resource or issue_summary["pod_name"],
        detection_details=detection_details,
        recommendation=recommendation,
        proposed_change=proposed_change,
        rollback_command=rollback_command,
        pull_request_url=pr_url,
    )

    print(f"Incident file written: {incident_path}")
    if pr_url:
        print(f"Pull request opened: {pr_url}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Safe AI-powered Kubernetes GitOps remediation agent"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Detect and analyze only; do not create git changes or PR",
    )
    parser.add_argument(
        "--namespace",
        dest="namespace",
        help="Optional namespace override for pod scanning",
    )
    parser.add_argument(
        "--max-pods",
        dest="max_pods",
        type=int,
        help=(
            "Maximum number of prioritized unhealthy pod candidates to consider "
            "before selecting one remediation target"
        ),
    )
    parser.add_argument(
        "--argocd",
        action="store_true",
        dest="argocd_enabled",
        help=(
            "Enable ArgoCD pre-flight validation (requires ARGOCD_SERVER, "
            "ARGOCD_AUTH_TOKEN, ARGOCD_APP_NAME env vars)"
        ),
    )
    args = parser.parse_args()
    if args.max_pods is not None and args.max_pods <= 0:
        raise ValueError("--max-pods must be greater than 0")

    run(
        dry_run=args.dry_run,
        namespace_override=args.namespace,
        max_pods=args.max_pods,
        argocd_enabled=args.argocd_enabled,
    )
