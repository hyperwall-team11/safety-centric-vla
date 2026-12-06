from __future__ import annotations

import logging
from os import getenv

from .action_planner import ActionPlanner, ActionProviderError, RuleBasedActionPlanner, VlaActionPlanner
from .models import ProposalGenerationRequest, Robot, TaskOrder, Zone
from .openai_action_provider import OpenAIResponsesActionProvider


ACTION_PLANNER_ENV = "BACKEND_ACTION_PLANNER"


class OpenAIPlannerWithFallback(VlaActionPlanner):
    """Use the rule-based planner when the presentation loses access to the LLM."""

    def plan(self, task: TaskOrder, robot: Robot, request: ProposalGenerationRequest, *,
             destination_zone: Zone | None = None):
        try:
            return super().plan(task, robot, request, destination_zone=destination_zone)
        except ActionProviderError:
            logging.getLogger("uvicorn.error").warning("OpenAI 행동 제안 호출 실패: 규칙 기반 제안을 사용합니다.")
            return RuleBasedActionPlanner().plan(task, robot, request, destination_zone=destination_zone)


def action_planner_from_environment() -> ActionPlanner:
    provider = getenv(ACTION_PLANNER_ENV, "rule-based").strip().lower()
    if provider in {"rule", "rule-based"}:
        return RuleBasedActionPlanner()
    if provider == "openai":
        return VlaActionPlanner(OpenAIResponsesActionProvider.from_environment())
    if provider == "openai-with-fallback":
        return OpenAIPlannerWithFallback(OpenAIResponsesActionProvider.from_environment())
    raise RuntimeError(
        f"{ACTION_PLANNER_ENV}는 rule-based, openai 또는 openai-with-fallback이어야 합니다: {provider}"
    )
