"""Agent adapter protocol: makes an agent's resumable execution state explicit.

AgenTrace never snapshots arbitrary Python process memory. An agent that wants
to be resumable from a checkpoint exposes its state as a JSON-serializable dict
and knows how to continue from that state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Protocol, runtime_checkable

if TYPE_CHECKING:
    from agentrace.sdk.tracer import AgenTrace


@runtime_checkable
class AgentAdapter(Protocol):
    def save_state(self) -> dict[str, Any]:
        """Return the agent's serializable execution state (called at checkpoints)."""
        ...

    def restore_state(self, state: dict[str, Any]) -> None:
        """Replace the agent's execution state with a previously saved one."""
        ...

    def resume(self, instruction: str | None = None) -> Any:
        """Continue execution from the restored state.

        Restoration happens at a *before-tool-call* boundary. Implementations must
        let ``instruction`` influence the next action: i.e. they must re-plan the
        pending step rather than blindly replaying the originally requested call.
        """
        ...


# A factory builds a fresh adapter whose tools are instrumented by ``trace``
# (and therefore operate on ``trace.workspace``).
AdapterFactory = Callable[["AgenTrace"], AgentAdapter]
