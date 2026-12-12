"""MCP HTTP listener. The tool registry arrives in a later step."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def main() -> None:
    """Listen on port 8001 until the process is stopped."""
    server = ThreadingHTTPServer(("0.0.0.0", 8001), BaseHTTPRequestHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
