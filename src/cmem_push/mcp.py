"""One tool call to an MCP server over stdio, in the order the protocol asks for.

The client sends initialize and waits for the answer. Only then does it send notifications/initialized
and the call, and it keeps the server's input open until the call is answered: to a server, closed input
means the client has gone, and one built on the official SDK then drops the call. A server that refuses
the handshake is never sent the call.
"""
import json

from . import proc

HELLO = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "cmem-push", "version": "1"}}}


def call(command: list, tool: str, arguments: dict, timeout) -> proc.Result:
    """Start the server, call one tool once and stop the server. Read the result with answer()."""
    asked = []

    def reply(out: str) -> str | None:
        hello = answer(out, 1)
        if hello is None:
            return ""
        if "result" not in hello or answer(out, 2) is not None:  # refused, or answered: nothing more to say
            return None
        if asked:
            return ""
        asked.append(tool)
        return _lines({"jsonrpc": "2.0", "method": "notifications/initialized"},
                      {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})

    return proc.run(command, input=_lines(HELLO), reply=reply, timeout=timeout)


def answer(out: str, ident: int) -> dict | None:
    """The server's answer to request ident (1 the handshake, 2 the call), or None when it gave none.
    A message with a method is a request of the server's own, which may carry the same number."""
    for line in out.split("\n"):
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):  # not JSON, or nested too deep to read
            continue
        if isinstance(message, dict) and message.get("id") == ident and "method" not in message:
            return message
    return None


def _lines(*messages) -> str:
    return "".join(json.dumps(message) + "\n" for message in messages)
