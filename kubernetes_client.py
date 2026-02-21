from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from kubernetes import client, config
from kubernetes.client import ApiException


@dataclass
class PodIssue:
    namespace: str
    pod_name: str
    reasons: List[str]
    restart_count: int
    owner_kind: Optional[str] = None
    owner_name: Optional[str] = None


@dataclass
class PodDiagnostics:
    issue: PodIssue
    pod_describe: str
    logs_last_50: str
    events: str


class KubernetesHealthInspector:
    def __init__(self) -> None:
        self._load_config()
        self.core = client.CoreV1Api()

    def _load_config(self) -> None:
        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()

    def list_unhealthy_pods(self, namespace: Optional[str] = None) -> List[PodIssue]:
        if namespace:
            pods = self.core.list_namespaced_pod(namespace=namespace).items
        else:
            pods = self.core.list_pod_for_all_namespaces().items

        unhealthy: List[PodIssue] = []
        for pod in pods:
            statuses = pod.status.container_statuses or []
            reasons: List[str] = []
            restart_total = sum(status.restart_count for status in statuses)

            for status in statuses:
                waiting_reason = (
                    status.state.waiting.reason
                    if status.state and status.state.waiting
                    else None
                )
                if waiting_reason == "CrashLoopBackOff":
                    reasons.append("CrashLoopBackOff")

                terminated_reason = (
                    status.last_state.terminated.reason
                    if status.last_state and status.last_state.terminated
                    else None
                )
                if terminated_reason == "OOMKilled":
                    reasons.append("OOMKilled")

            if restart_total > 5:
                reasons.append("HighRestartCount")

            if reasons:
                owner_kind = None
                owner_name = None
                if pod.metadata.owner_references:
                    owner = pod.metadata.owner_references[0]
                    owner_kind = owner.kind
                    owner_name = owner.name

                unhealthy.append(
                    PodIssue(
                        namespace=pod.metadata.namespace,
                        pod_name=pod.metadata.name,
                        reasons=sorted(set(reasons)),
                        restart_count=restart_total,
                        owner_kind=owner_kind,
                        owner_name=owner_name,
                    )
                )

        return unhealthy

    def collect_diagnostics(self, issue: PodIssue) -> PodDiagnostics:
        pod = self.core.read_namespaced_pod(name=issue.pod_name, namespace=issue.namespace)
        pod_describe = self._format_pod_describe(pod)
        logs_last_50 = self._get_logs(issue.namespace, issue.pod_name)
        events = self._get_events(issue.namespace, issue.pod_name)

        return PodDiagnostics(
            issue=issue,
            pod_describe=pod_describe,
            logs_last_50=logs_last_50,
            events=events,
        )

    def _get_logs(self, namespace: str, pod_name: str) -> str:
        try:
            return self.core.read_namespaced_pod_log(
                name=pod_name,
                namespace=namespace,
                tail_lines=50,
                timestamps=True,
            )
        except ApiException as exc:
            return f"Unable to fetch logs: {exc}"

    def _get_events(self, namespace: str, pod_name: str) -> str:
        field_selector = f"involvedObject.kind=Pod,involvedObject.name={pod_name}"
        try:
            event_list = self.core.list_namespaced_event(
                namespace=namespace,
                field_selector=field_selector,
            )
        except ApiException as exc:
            return f"Unable to fetch events: {exc}"

        lines: List[str] = []
        for event in event_list.items:
            event_time = event.last_timestamp or event.event_time or event.first_timestamp
            lines.append(
                f"[{event_time}] type={event.type} reason={event.reason} message={event.message}"
            )

        return "\n".join(lines) if lines else "No events found"

    def _format_pod_describe(self, pod: Any) -> str:
        lines: List[str] = [
            f"Name: {pod.metadata.name}",
            f"Namespace: {pod.metadata.namespace}",
            f"Node: {pod.spec.node_name}",
            f"Phase: {pod.status.phase}",
            f"PodIP: {pod.status.pod_ip}",
            f"StartTime: {pod.status.start_time}",
            f"Labels: {pod.metadata.labels}",
            f"Annotations: {pod.metadata.annotations}",
        ]

        for container in pod.spec.containers or []:
            lines.append(f"Container: {container.name}")
            lines.append(f"  Image: {container.image}")
            if container.resources and container.resources.limits:
                lines.append(f"  Limits: {container.resources.limits}")
            if container.resources and container.resources.requests:
                lines.append(f"  Requests: {container.resources.requests}")

        for status in pod.status.container_statuses or []:
            lines.append(f"Status[{status.name}] restart_count={status.restart_count}")
            if status.state and status.state.waiting:
                lines.append(f"  waiting_reason={status.state.waiting.reason}")
            if status.last_state and status.last_state.terminated:
                lines.append(f"  last_terminated_reason={status.last_state.terminated.reason}")

        return "\n".join(lines)

    @staticmethod
    def diagnostics_to_prompt_payload(diag: PodDiagnostics) -> Dict[str, Any]:
        return {
            "pod_issue": {
                "namespace": diag.issue.namespace,
                "pod_name": diag.issue.pod_name,
                "reasons": diag.issue.reasons,
                "restart_count": diag.issue.restart_count,
                "owner_kind": diag.issue.owner_kind,
                "owner_name": diag.issue.owner_name,
            },
            "pod_describe": diag.pod_describe,
            "logs_last_50": diag.logs_last_50,
            "events": diag.events,
        }
