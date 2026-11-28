"""Bundled deterministic demo. Importing it registers the demo agent adapter."""

from agentrace.demo.sales_agent import (
    ADAPTER_NAME,
    CORRECTIVE_INSTRUCTION,
    SalesReportAgent,
    run_demo,
)

__all__ = ["ADAPTER_NAME", "CORRECTIVE_INSTRUCTION", "SalesReportAgent", "run_demo"]
