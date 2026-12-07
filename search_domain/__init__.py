"""Public API for the long-horizon search-domain engine."""

from .adapters import vectorize_goal, vectorize_text
from .engine import SearchEngine
from .budget import BudgetMeter, BudgetPolicy
from .evidence import CanonicalSource, EvidenceLedger, ObservationRecord, SourceHit, canonicalize_reference
from .grammar import (
    CapabilityRegistry,
    CapabilityDescriptor,
    DimensionSpec,
    GrammarRegistry,
    OperatorSpec,
    StrategyGrammar,
    proposal_fingerprint,
)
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
    ExpansionProvider,
    SearchCursor,
    SwarmCoordinator,
    SwarmReport,
    SwarmSearchEngine,
)
from .verifier import EvidenceVerifier
from .web_provider import WebEvidenceExecutor, WebSearchProvider, web_search_provider_factory
from .host_provider import HostSearchProvider, HostSearchMailbox
from .interfaces import HostSearchPending
from .bootstrap import (
    ProviderDefinition,
    ProviderRegistry,
    RuntimePolicy,
    SearchBootstrapper,
    SearchInitializationError,
    SearchPlan,
    SearchRequest,
    SearchSession,
    initialize_search,
)

__all__ = [
    "BridgeGenerator", "CandidateBatch", "CandidateGenerator", "DomainComponent", "EvidenceVerifier",
    "EventSink", "Executor", "GoalSpec", "Observation", "Option", "OptionStatus", "ProgressiveScheduler",
    "SearchConfig", "SearchEngine", "SearchLedger", "SearchReport", "VerificationResult", "Verifier", "parse_goal",
    "parse_observation", "parse_option", "vectorize_goal", "vectorize_text", "AgentState", "DiscoveryProposal", "DomainRegion",
    "SwarmCoordinator", "SwarmReport", "SwarmSearchEngine", "ExpansionProvider", "DISCOVERY_INPUT_SCHEMA",
    "OBSERVATION_OUTPUT_SCHEMA", "SWARM_REPORT_SCHEMA", "SearchCursor", "ExpansionBatch", "ExpansionStats",
    "SEARCH_CURSOR_SCHEMA", "EXPANSION_BATCH_SCHEMA",
    "CapabilityRegistry", "DimensionSpec", "GrammarRegistry", "OperatorSpec",
    "CapabilityDescriptor",
    "StrategyGrammar", "proposal_fingerprint",
    "ProviderDefinition", "ProviderRegistry", "RuntimePolicy", "SearchBootstrapper",
    "SearchInitializationError", "SearchPlan", "SearchRequest", "SearchSession",
    "initialize_search",
    "WebEvidenceExecutor", "WebSearchProvider", "web_search_provider_factory",
    "CanonicalSource", "SourceHit", "ObservationRecord", "EvidenceLedger", "canonicalize_reference",
    "BudgetPolicy", "BudgetMeter",
    "HostSearchProvider", "HostSearchMailbox", "HostSearchPending",
]
