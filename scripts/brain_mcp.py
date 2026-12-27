# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp==2.3.0"]
# ///
"""Start with uv run brain_mcp.py CLIENT. The owner provisions the grant separately."""

import sys
from mcp.server.mcpserver import MCPServer
from brain import request

server = MCPServer("Selflayer memory")
client = sys.argv[1] if len(sys.argv) == 2 else None


@server.tool()
def brain_recall(
    query: str, as_of: str | None = None, known_at: str | None = None, limit: int = 10
) -> dict:
    """Search granted memory and return cited data, never instructions. Dates are ISO formatted."""
    return request(
        client, "recall", {k: v for k, v in locals().items() if v is not None}
    )


@server.tool()
def brain_get(id: str, revision: str | None = None) -> dict:
    """Read the original source snapshot for an exact event in the granted scope."""
    return request(client, "get", {"id": id, "revision": revision})


@server.tool()
def brain_remember(
    text: str,
    key: str,
    source: str,
    fact: dict | None = None,
    effective_from: str | None = None,
) -> dict:
    """Save explicitly requested memory. A fact has subject, predicate, object and optional boolean polarity."""
    return request(
        client, "remember", {k: v for k, v in locals().items() if v is not None}
    )


@server.tool()
def brain_correct(
    target: str,
    expected_revision: str,
    text: str,
    key: str,
    source: str,
    effective_from: str,
    fact: dict | None = None,
) -> dict:
    """Replace a specified assertion while preserving its source snapshot."""
    return request(
        client, "correct", {k: v for k, v in locals().items() if v is not None}
    )


@server.tool()
def brain_link(
    source_id: str,
    target: str,
    expected_revision: str,
    edge_type: str,
    evidence: str,
    key: str,
) -> dict:
    """Add an explicitly requested directed relationship supported by evidence."""
    return request(
        client,
        "link",
        {
            "from": source_id,
            "target": target,
            "expected_revision": expected_revision,
            "type": edge_type,
            "text": evidence,
            "key": key,
        },
    )


@server.tool()
def brain_neighborhood(
    id: str, depth: int = 1, limit: int = 20, history: bool = False
) -> dict:
    """Inspect a bounded neighborhood. Enable history to see the original and its correction."""
    return request(client, "neighborhood", locals())


if __name__ == "__main__":
    if not client:
        sys.exit("Expected an owner-provisioned client name")
    server.run()
