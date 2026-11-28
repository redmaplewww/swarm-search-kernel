"""Machine-readable JSON schema fragments for external adapters."""

from __future__ import annotations

from typing import Any, Mapping

from .models import GoalSpec, Observation, Option


SCHEMA_VERSION = "1.0"

GOAL_INPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["goal_id", "statement", "obligations", "root_component"],
    "properties": {
        "goal_id": {"type": "string", "minLength": 1},
        "statement": {"type": "string", "minLength": 1},
        "obligations": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
        "intent_vector": {"type": "object", "additionalProperties": {"type": "number"}},
        "constraints": {"type": "object"},
        "evidence_threshold": {"type": "number", "minimum": 0, "maximum": 1},
        "root_component": {"type": "string", "minLength": 1},
    },
}

OPTION_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["option_id", "component_id", "title"],
    "properties": {
        "option_id": {"type": "string", "minLength": 1},
        "component_id": {"type": "string", "minLength": 1},
        "title": {"type": "string", "minLength": 1},
        "vector": {"type": "object", "additionalProperties": {"type": "number"}},
        "actions": {"type": "array", "items": {"type": "string"}},
        "expected_gain": {"type": "number", "minimum": 0},
        "uncertainty": {"type": "number", "minimum": 0},
        "cost": {"type": "number", "exclusiveMinimum": 0},
        "risk": {"type": "number", "minimum": 0},
        "bridge_to": {"type": ["string", "null"]},
        "kind": {"type": "string"},
    },
}

OBSERVATION_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["success", "facts", "evidence_strength"],
    "properties": {
        "success": {"type": "boolean"},
        "facts": {"type": "array", "items": {"type": "string"}},
        "evidence_strength": {"type": "number", "minimum": 0, "maximum": 1},
        "notes": {"type": "string"},
        "new_options": {"type": "array", "items": OPTION_INPUT_SCHEMA},
        "connected_component": {"type": ["string", "null"]},
        "evidence_refs": {"type": "array", "items": {"type": "string"}},
        "discoveries": {"type": "array", "items": {"type": "object"}},
        "obligation_evidence": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"}}},
        "independent_group": {"type": ["string", "null"]},
    },
}

DISCOVERY_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["kind", "title"],
    "properties": {
        "proposal_id": {"type": "string", "minLength": 1},
        "kind": {
            "enum": [
                "new_domain",
                "split_domain",
                "new_obligation",
                "obligation_refinement",
                "new_constraint",
                "new_search_strategy",
                "new_strategy_grammar",
                "new_dimension",
                "new_operator",
                "new_candidate_provider",
                "new_evaluator",
                "new_validity_rule",
                "new_alias",
                "new_bridge",
                "new_option",
                "boundary_expansion",
            ]
        },
        "title": {"type": "string", "minLength": 1},
        "region_id": {"type": ["string", "null"]},
        "payload": {"type": "object"},
        "evidence_refs": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}

SEARCH_CURSOR_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["provider_id"],
    "properties": {
        "provider_id": {"type": "string", "minLength": 1},
        "mode": {"type": "string"},
        "offset": {"type": "integer", "minimum": 0},
        "token": {"type": ["string", "null"]},
        "query": {"type": ["string", "null"]},
        "metadata": {"type": "object"},
    },
}

EXPANSION_BATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "options": {"type": "array", "items": OPTION_INPUT_SCHEMA},
        "discoveries": {"type": "array", "items": DISCOVERY_INPUT_SCHEMA},
        "cursor": {"anyOf": [SEARCH_CURSOR_SCHEMA, {"type": "null"}]},
        "exhausted": {"type": "boolean"},
        "examined": {"type": "integer", "minimum": 0},
        "matched": {"type": "integer", "minimum": 0},
        "filtered": {"type": "integer", "minimum": 0},
        "duplicates": {"type": "integer", "minimum": 0},
        "truncated": {"type": "boolean"},
        "paused": {"type": "boolean"},
        "progress": {"type": "boolean"},
        "request_cost": {"type": "integer", "minimum": 0},
        "evidence_refs": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
}

SWARM_REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "goal_id",
        "stop_reason",
        "rounds",
        "steps",
        "goal_version",
        "domain_version",
        "agents",
        "proposals",
    ],
    "properties": {
        "goal_id": {"type": "string"},
        "stop_reason": {
            "enum": ["all_obligations_verified", "frontier_exhausted", "frontier_exhausted_under_current_grammar",
                     "plateau_under_current_grammar", "budget_exhausted", "execution_budget_exhausted",
                     "review_budget_exhausted", "request_budget_exhausted", "expansion_routes_paused",
                     "expansion_routes_exhausted", "expansion_budget_exhausted", "pending_proposals",
                     "unconnected_regions", "external_termination", "host_search_pending"]
        },
        "rounds": {"type": "integer", "minimum": 0},
        "steps": {"type": "integer", "minimum": 0},
        "goal_version": {"type": "integer", "minimum": 1},
        "domain_version": {"type": "integer", "minimum": 1},
        "agents": {"type": "object"},
        "proposals": {"type": "object"},
        "committed_proposals": {"type": "array", "items": {"type": "string"}},
        "pending_proposals": {"type": "array", "items": {"type": "string"}},
        "discovered_components": {"type": "array", "items": {"type": "string"}},
        "discovered_obligations": {"type": "array", "items": {"type": "string"}},
        "pheromone_nodes": {"type": "integer", "minimum": 0},
        "visited_nodes": {"type": "integer", "minimum": 0},
        "expansion_stats": {"type": "object", "additionalProperties": {"type": "object"}},
        "evidence_stats": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0}},
        "fairness": {"type": "object"},
        "relative_completeness": {"type": "object"},
        "budget": {"type": "object"},
    },
}

REPORT_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["goal_id", "stop_reason", "steps", "coverage", "reachable_components", "unconnected_components"],
    "properties": {
        "goal_id": {"type": "string"},
        "goal_vector": {"type": "object", "additionalProperties": {"type": "number"}},
        "stop_reason": {"enum": ["all_obligations_verified", "frontier_exhausted", "frontier_exhausted_under_current_grammar",
                                    "plateau_under_current_grammar", "budget_exhausted", "execution_budget_exhausted",
                                    "review_budget_exhausted", "request_budget_exhausted", "expansion_routes_paused",
                                    "expansion_routes_exhausted", "expansion_budget_exhausted", "pending_proposals",
                                    "unconnected_regions", "external_termination"]},
        "steps": {"type": "integer", "minimum": 0},
        "obligations": {"type": "object"},
        "coverage": {"type": "number", "minimum": 0, "maximum": 1},
        "reachable_components": {"type": "array", "items": {"type": "string"}},
        "unconnected_components": {"type": "array", "items": {"type": "string"}},
        "frontier_remaining": {"type": "integer", "minimum": 0},
        "verified_options": {"type": "integer", "minimum": 0},
        "blocked_options": {"type": "integer", "minimum": 0},
    },
}


def validate_required_keys(payload: Mapping[str, Any], schema: Mapping[str, Any]) -> None:
    missing = [key for key in schema.get("required", []) if key not in payload]
    if missing:
        raise ValueError(f"missing required fields: {', '.join(missing)}")


def parse_goal(payload: Mapping[str, Any]) -> GoalSpec:
    validate_required_keys(payload, GOAL_INPUT_SCHEMA)
    return GoalSpec.from_dict(payload)


def parse_option(payload: Mapping[str, Any]) -> Option:
    validate_required_keys(payload, OPTION_INPUT_SCHEMA)
    return Option(**dict(payload))


def parse_observation(payload: Mapping[str, Any]) -> Observation:
    validate_required_keys(payload, OBSERVATION_OUTPUT_SCHEMA)
    value = dict(payload)
    if type(value.get("success")) is not bool:
        raise TypeError("success must be a boolean")
    value["new_options"] = [parse_option(item) for item in value.get("new_options", [])]
    return Observation(**value)
