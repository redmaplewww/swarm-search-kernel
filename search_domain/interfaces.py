"""Typed extension points. Implement these interfaces to connect real tools."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Protocol, Sequence

from .models import CandidateBatch, DomainComponent, GoalSpec, Observation, Option, VerificationResult


class HostSearchPending(RuntimeError):
    """Yield to the host AI without spending an external-request attempt."""

    def __init__(self, request: Mapping[str, Any]) -> None:
        self.request = dict(request)
        super().__init__(f"host search required: {self.request['request_id']}")


class CandidateGenerator(Protocol):
    def __call__(self, component: DomainComponent, start: int, count: int) -> CandidateBatch: ...


class Executor(Protocol):
    def __call__(self, option: Option, goal: GoalSpec) -> Observation: ...


class BridgeGenerator(Protocol):
    def __call__(self, left: DomainComponent, right: DomainComponent, goal: GoalSpec) -> Sequence[Option]: ...


class Verifier(Protocol):
    def verify(self, goal: GoalSpec, observation: Observation) -> VerificationResult: ...


class EventSink(Protocol):
    def __call__(self, event: Mapping[str, Any]) -> None: ...


CandidateGeneratorFn = Callable[[DomainComponent, int, int], CandidateBatch]
ExecutorFn = Callable[[Option, GoalSpec], Observation]
