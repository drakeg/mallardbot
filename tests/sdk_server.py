"""A server built with the official MCP SDK, for the interoperability test. Usage: python sdk_server.py PORT"""
import sys
from mcp.server import MCPServer
app = MCPServer("SDK server")

@app.tool()
def add(a: int, b: int) -> int:
    """Add two numbers"""
    return a + b

if __name__ == "__main__": app.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
