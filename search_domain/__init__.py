"""Public API for the long-horizon search-domain engine."""

from .adapters import vectorize_goal
from .engine import SearchEngine
from .interfaces import BridgeGenerator, CandidateGenerator, EventSink, Executor, Verifier
from .ledger import SearchLedger
from .models import (
    CandidateBatch,
    DomainComponent,
    GoalSpec,
    Observation,
    Option,
    OptionStatus,
    SearchReport,
    SearchConfig,
    VerificationResult,
)
from .scheduler import ProgressiveScheduler
from .schema import (
    DISCOVERY_INPUT_SCHEMA,
    EXPANSION_BATCH_SCHEMA,
    OBSERVATION_OUTPUT_SCHEMA,
    SEARCH_CURSOR_SCHEMA,
    SWARM_REPORT_SCHEMA,
    parse_goal,
    parse_observation,
    parse_option,
)
from .swarm import (
    AgentState,
    DiscoveryProposal,
    DomainRegion,
    ExpansionBatch,
    ExpansionStats,
    SearchCursor,
    SwarmCoordinator,
    SwarmReport,
    SwarmSearchEngine,
)
from .verifier import EvidenceVerifier

__all__ = [
    "BridgeGenerator", "CandidateBatch", "CandidateGenerator", "DomainComponent", "EvidenceVerifier",
    "EventSink", "Executor", "GoalSpec", "Observation", "Option", "OptionStatus", "ProgressiveScheduler",
    "SearchConfig", "SearchEngine", "SearchLedger", "SearchReport", "VerificationResult", "Verifier", "parse_goal",
    "parse_observation", "parse_option", "vectorize_goal", "AgentState", "DiscoveryProposal", "DomainRegion",
    "SwarmCoordinator", "SwarmReport", "SwarmSearchEngine", "DISCOVERY_INPUT_SCHEMA",
    "OBSERVATION_OUTPUT_SCHEMA", "SWARM_REPORT_SCHEMA", "SearchCursor", "ExpansionBatch", "ExpansionStats",
    "SEARCH_CURSOR_SCHEMA", "EXPANSION_BATCH_SCHEMA",
]
