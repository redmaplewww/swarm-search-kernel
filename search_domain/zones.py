"""Single-source zone algebra for the open-space traversal graph.

Every module imports the zone sets from here; no duplicate constant may exist in
``traversal.py``, ``workflow.py`` or ``traversal_boundary.py``.
"""

QUARANTINE_ZONES = frozenset({"speculative_horizon"})
SEALED_ZONES = frozenset({"unmatched_horizon", "falsified_horizon"})
FENCED_ZONES = QUARANTINE_ZONES | SEALED_ZONES
HARVEST_ZONES = frozenset({"core", "bridged_domain"})
ALL_ZONES = HARVEST_ZONES | FENCED_ZONES
# Non-tree edges never participate in shortest-graph depths.  A cross-zone hit
# is recorded when a query/source reuse would otherwise capture a node from the
# opposite zone class.
NON_TREE_EDGE_KINDS = frozenset({"verified_lateral_bridge", "cross_zone_hit"})
