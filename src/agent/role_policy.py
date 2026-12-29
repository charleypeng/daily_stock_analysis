"""Optional per-run limits for the existing multi-agent stages."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import threading
from typing import Optional

from src.agent.protocols import AgentContext

_DISCOVERY_DATA = {
    "technical": {"realtime_quote", "daily_history", "trend_result", "chip_distribution"},
    "intel": {"news_context", "fundamental_context"},
}
_DISCOVERY_META = {
    "stock_scope", "stock_canonical_id", "stock_asset_type", "report_language",
    "response_mode", "task_type", "market_phase_context", "market_structure_context",
}


@dataclass(frozen=True)
class RoleRule:
    model: Optional[str] = None
    tools: Optional[tuple[str, ...]] = None
    memory: bool = False


@dataclass(frozen=True)
class RolePolicy:
    max_calls: int = 0
    roles: dict[str, RoleRule] = field(default_factory=dict)


def parse_role_policy(config) -> Optional[RolePolicy]:
    """Allow narrowing a role, never adding a new role, model, or tool."""
    raw = getattr(config, "agent_role_policy", "")
    if not isinstance(raw, str) or not raw.strip():
        return None

    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("Duplicate role configuration")
        return dict(pairs)

    try:
        obj = json.loads(raw, object_pairs_hook=unique) if len(raw) <= 8192 else None
    except (ValueError, RecursionError):
        raise ValueError("Invalid AGENT_ROLE_POLICY JSON") from None
    if not isinstance(obj, dict):
        raise ValueError("AGENT_ROLE_POLICY must be a JSON object")
    maximum = obj.pop("max_calls", None)
    if type(maximum) is not int or not 2 <= maximum <= 100:
        raise ValueError("AGENT_ROLE_POLICY requires max_calls between 2 and 100")
    from src.agent.agents.decision_agent import DecisionAgent
    from src.agent.agents.intel_agent import IntelAgent
    from src.agent.agents.risk_agent import RiskAgent
    from src.agent.agents.technical_agent import TechnicalAgent
    from src.agent.litellm_route_resolution import resolve_agent_litellm_route

    agents = {cls.agent_name: cls for cls in (TechnicalAgent, IntelAgent, RiskAgent, DecisionAgent)}
    if obj.keys() - agents.keys():
        raise ValueError("Unknown agent role")
    allowed_models = resolve_agent_litellm_route(config).models_to_try
    rules = {}
    for name, cls in agents.items():
        options = obj.get(name, {})
        if not isinstance(options, dict) or options.keys() - {"model", "tools", "memory"}:
            raise ValueError("Unknown role setting")
        model = options.get("model")
        if "model" in options and (not isinstance(model, str) or model not in allowed_models):
            raise ValueError("Role model must be a configured Agent route")
        memory = options.get("memory", name in {"risk", "decision"})
        if type(memory) is not bool or (memory and name in _DISCOVERY_DATA):
            raise ValueError("Only risk and decision roles may use memory")
        tools = options.get("tools", cls.tool_names)
        if not isinstance(tools, list) or not all(isinstance(t, str) and t in cls.tool_names for t in tools):
            raise ValueError("Role tools must be a subset of the built-in role tools")
        rules[name] = RoleRule(model, tuple(dict.fromkeys(tools)), memory)
    return RolePolicy(maximum, rules)


class CallBudget:
    """Share one counter across parallel stages and reserve the final decision."""

    def __init__(self, maximum: int):
        self._remaining = maximum
        self._technical_started = False
        self._lock = threading.Lock()

    def take(self, role: str) -> bool:
        with self._lock:
            reserve = int(role != "decision") + int(role != "technical" and not self._technical_started)
            if self._remaining <= reserve:
                return False
            self._remaining -= 1
            if role == "technical":
                self._technical_started = True
            return True


def role_context(ctx: AgentContext, role: str, rule: RoleRule) -> AgentContext:
    """Limit only the prompt view. Stage outputs still merge through the orchestrator."""
    if role in _DISCOVERY_DATA:
        return replace(
            ctx,
            data={k: v for k, v in ctx.data.items() if k in _DISCOVERY_DATA[role]},
            meta={k: v for k, v in ctx.meta.items() if k in _DISCOVERY_META},
            opinions=[], risk_flags=[],
        )
    if rule.memory:
        return ctx
    return replace(
        ctx,
        data={k: v for k, v in ctx.data.items() if k != "portfolio_context"},
        meta={k: v for k, v in ctx.meta.items() if k not in {
            "analysis_memory_section", "conversation_history", "analysis_context_pack_summary",
        }},
    )
