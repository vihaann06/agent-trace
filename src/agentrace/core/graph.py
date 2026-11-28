"""Dependency graph construction and bounded slicing (NetworkX).

The graph is derived from persisted rows on demand: nodes are events and
artifact versions, edges are the persisted typed edges. MVP 0 rebuilds the
graph per query, which is O(size of the related runs); cache it if needed.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Iterable, Literal

import networkx as nx

from agentrace.models import DEFAULT_SLICE_EDGES, CONTEXT_EDGES, ARTIFACT_EDGES, EdgeType, Edge
from agentrace.core.errors import InvalidRequestError
from agentrace.storage.database import Database

Direction = Literal["upstream", "downstream"]

EDGE_PRESETS: dict[str, frozenset[EdgeType]] = {
    "default": DEFAULT_SLICE_EDGES,
    "artifact": ARTIFACT_EDGES,
    "with_context": DEFAULT_SLICE_EDGES | CONTEXT_EDGES,
    "all": frozenset(EdgeType),
}


def node_kind(node_id: str) -> str:
    if node_id.startswith("evt_"):
        return "event"
    if node_id.startswith("art_"):
        return "artifact"
    raise InvalidRequestError(f"not a graph node id: {node_id!r}")


def parse_edge_types(spec: str | Iterable[str | EdgeType] | None) -> frozenset[EdgeType]:
    """Accept None, a preset name, a comma-separated string, or an iterable of names."""
    if spec is None or spec == "":
        return DEFAULT_SLICE_EDGES
    if isinstance(spec, str):
        if spec in EDGE_PRESETS:
            return EDGE_PRESETS[spec]
        spec = [s.strip() for s in spec.split(",") if s.strip()]
    result = set()
    for item in spec:
        if isinstance(item, EdgeType):
            result.add(item)
            continue
        if item in EDGE_PRESETS:
            result |= EDGE_PRESETS[item]
            continue
        try:
            result.add(EdgeType(item.upper()))
        except ValueError as exc:
            valid = ", ".join([e.value for e in EdgeType] + list(EDGE_PRESETS))
            raise InvalidRequestError(f"unknown edge type {item!r}; valid: {valid}") from exc
    return frozenset(result)


def build_graph(db: Database, run_ids: Iterable[str]) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    ids = list(run_ids)
    for run_id in ids:
        for ev in db.list_events(run_id):
            g.add_node(ev.event_id, kind="event", run_id=run_id, record=ev)
        for av in db.list_artifact_versions(run_id=run_id):
            g.add_node(av.artifact_version_id, kind="artifact", run_id=run_id, record=av)
    for edge in db.list_edges(ids):
        # Only connect nodes we know about (cross-run edges to runs outside `ids` are dropped).
        if edge.source_node_id in g and edge.target_node_id in g:
            g.add_edge(edge.source_node_id, edge.target_node_id, key=edge.edge_id, record=edge)
    return g


@dataclass
class SliceResult:
    root_id: str
    direction: Direction
    depths: dict[str, int] = field(default_factory=dict)  # node -> hop distance from root
    edges: list[Edge] = field(default_factory=list)
    truncated: bool = False


def dependency_slice(
    g: nx.MultiDiGraph,
    root_id: str,
    direction: Direction,
    edge_types: frozenset[EdgeType],
    depth: int | None = None,
    max_nodes: int = 200,
) -> SliceResult:
    """Breadth-first traversal along allowed edge types.

    ``upstream`` follows edges backwards (what the root depends on); ``downstream``
    follows them forwards (what depends on the root). The root itself is included
    at depth 0. ``truncated`` is set when ``max_nodes`` cut the traversal short.
    """
    result = SliceResult(root_id=root_id, direction=direction, depths={root_id: 0})
    seen_edges: set[str] = set()
    queue: deque[str] = deque([root_id])
    while queue:
        node = queue.popleft()
        d = result.depths[node]
        if depth is not None and d >= depth:
            continue
        incident = (
            g.in_edges(node, keys=True, data="record")
            if direction == "upstream"
            else g.out_edges(node, keys=True, data="record")
        )
        for src, dst, key, edge in sorted(incident, key=lambda t: (t[3].created_at, t[2])):
            if edge.edge_type not in edge_types:
                continue
            nxt = src if direction == "upstream" else dst
            if nxt not in result.depths:
                if len(result.depths) >= max_nodes:
                    result.truncated = True
                    continue
                result.depths[nxt] = d + 1
                queue.append(nxt)
            if key not in seen_edges:
                seen_edges.add(key)
                result.edges.append(edge)
    return result
