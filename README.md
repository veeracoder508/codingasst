# AI Chatbot Project

This project provides terminal-based coding assistance with two main components: the agent and the MCP server.

## Programs

### Program: agent
Purpose: Terminal coding assistant for interacting with the system.
Run: `python agent.py`
Test: `python -m py_compile agent.py`
Needs: requests, rich (optional), OPENROUTER_API_KEY or NVIDIA_API_KEY, network
Where: user (Test command may run in sandbox)

### Program: mcp_server
Purpose: MCP server providing run_command and curl functionality.
Run: `python mcp_server.py .`
Test: `echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python mcp_server.py .`
Needs: Python for the test; Docker to run the tools
Where: sandbox (Test only)

### Sandbox Image (Optional)
Purpose: Adds curl inside the sandbox for testing local servers.
Run: `docker build -t agent-sandbox .`
Test: `docker run --rm agent-sandbox curl --version`
Needs: Docker, network
Where: user
Settings: Set `AGENT_IMAGE=agent-sandbox` for using the sandbox.

## How to Run

Start the MCP server with:
`python mcp_server.py .`

Then use `python agent.py` to interact with the system.

## Testing

To test the MCP server, run:
`echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python mcp_server.py .`

A passing test should output a JSON line listing run_command and curl.

## Requirements

- Python 3.12+
- Docker (for sandbox image)
- Network access for sandbox (if using Docker)

## Notes

- The sandbox image is optional and requires Docker to be installed.
- Ensure environment variables like OPENROUTER_API_KEY or NVIDIA_API_KEY are set if using the agent.