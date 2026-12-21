"""The agent's read-only lookups as an MCP server, so other agents (Claude Desktop,
Claude Code, any MCP client) can use them.

    python mcp_server.py          # stdio; see the README for the Claude Desktop config

Only reads are exposed: purchase orders, goods receipts, a vendor's history, and AP
policy passages. Nothing here can extract, post, approve, or create a review task, and
tests/test_agentic.py checks that the tool list stays that way.
"""

from dotenv import load_dotenv

load_dotenv()

from mcp.server import MCPServer

from agents import investigation

READ_ONLY_TOOLS = (
    investigation.get_po_details,
    investigation.get_grn_details,
    investigation.lookup_vendor_history,
    investigation.search_policy,
)

mcp = MCPServer("invoice-agent-lookups")
for fn in READ_ONLY_TOOLS:
    mcp.tool()(fn)


if __name__ == "__main__":
    mcp.run()
