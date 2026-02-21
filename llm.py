from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

from openai import OpenAI


@dataclass
class RemediationRecommendation:
    root_cause: str
    suggested_fix_type: str
    target_resource: str
    patch_values: Dict[str, Any]
    confidence: int


class LLMValidationError(Exception):
    pass


class LLMAdvisor:
    def __init__(self, api_key: str, model: str = "gpt-4.1-mini") -> None:
        self.client = OpenAI(api_key=api_key)
        self.model = model

    def analyze(self, diagnostics_payload: Dict[str, Any]) -> RemediationRecommendation:
        system_prompt = (
            "You are a Kubernetes SRE assistant. "
            "Return ONLY strict JSON with exactly these keys: "
            "root_cause, suggested_fix_type, target_resource, patch_values, confidence. "
            "suggested_fix_type must be one of: resource_limit_increase, replica_scale. "
            "confidence must be an integer 0-100. "
            "Never include markdown fences or extra keys."
        )

        user_prompt = (
            "Analyze this pod failure context and propose one safe remediation. "
            "Prefer deployment-level fixes and avoid speculative changes.\n\n"
            + json.dumps(diagnostics_payload)
        )

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0,
        )

        raw_text = response.choices[0].message.content or "{}"
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise LLMValidationError(f"LLM did not return valid JSON: {exc}") from exc

        return self._validate(parsed)

    def _validate(self, payload: Dict[str, Any]) -> RemediationRecommendation:
        required = {
            "root_cause",
            "suggested_fix_type",
            "target_resource",
            "patch_values",
            "confidence",
        }

        missing = required - set(payload.keys())
        extra = set(payload.keys()) - required
        if missing:
            raise LLMValidationError(f"Missing required keys: {sorted(missing)}")
        if extra:
            raise LLMValidationError(f"Unexpected keys: {sorted(extra)}")

        fix_type = payload["suggested_fix_type"]
        if fix_type not in {"resource_limit_increase", "replica_scale"}:
            raise LLMValidationError(
                "suggested_fix_type must be resource_limit_increase or replica_scale"
            )

        confidence = payload["confidence"]
        if not isinstance(confidence, int) or not (0 <= confidence <= 100):
            raise LLMValidationError("confidence must be an integer between 0 and 100")

        patch_values = payload["patch_values"]
        if not isinstance(patch_values, dict):
            raise LLMValidationError("patch_values must be an object")

        return RemediationRecommendation(
            root_cause=str(payload["root_cause"]),
            suggested_fix_type=fix_type,
            target_resource=str(payload["target_resource"]),
            patch_values=patch_values,
            confidence=confidence,
        )
