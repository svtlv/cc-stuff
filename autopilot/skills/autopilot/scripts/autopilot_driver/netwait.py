"""A lost network: the error of a CLI that names it, and the check that the network is back.

A failed attempt whose CLI could not reach its API is no failure of the work (`failed_tool`). The
supervisor waits then, and starts the runner again when the check passes (supervisor/network.py).

The error must be the last thing that the CLI said: after it come only lines of the runner. A CLI
that got its network back goes on after the same error line, and its text follows there.

The check (`online`) opens one TCP connection and sends no data. It connects to the proxy for a
URL, else to the host of that URL. `api_url` gives the URL of a tool: its base URL, else its API.

The test-only variable `AUTOPILOT_NET_CHECK` gives a fixed result with no connection: `on` (the
check passes) or `off` (it fails).

This module imports nothing from the package.
"""
import contextlib
import os
import re
import socket
import threading
import urllib.parse
import urllib.request

# --- the error

LAST_LINES = 15  # the lines of a failed attempt that can name its network error
WRAPPED_LINES = 6  # the runner wraps a long line: the most lines of one error
CLAUDE_TEXT = (r"(?:Can['’]t reach the API server(?:\W{1,5}check your internet or DNS)?|"
               r'Unable to connect to API\. Check your internet connection|'
               r'Connection refused\W{1,5}a firewall or proxy may be blocking it)\.?')
ERRNO = r' \([A-Za-z]\w{2,40}\)'  # `(ENOTFOUND)`
CODEX_TEXT = 'stream disconnected before completion: error sending request'
# The whole text of an error, in the shape of a line of the CLI: its prefix, its code or its URL.
# A model that quotes the bare phrase does not write it in this way
SHAPES = {
    'claude': re.compile(rf'(?:ERROR: )?API Error: {CLAUDE_TEXT}(?:{ERRNO})?|{CLAUDE_TEXT}{ERRNO}'),
    'codex': re.compile(rf'(?:stderr: )?(?:ERROR: {CODEX_TEXT}(?: for url \(\S+\))?|'
                        rf'{CODEX_TEXT} for url \(\S+\))(?:: .{{1,200}})?'),
}
# a line of the runner after the error of its CLI
WARNING = '[WARN]'
RUNNER_LINE = re.compile(r"\[WARN\]|(?:error|ERROR|Failed|stderr): |run '.+' for more information")
# another problem of the connection: to wait is no help
OTHER_PROBLEM = re.compile(r'(?i)certificate|_cert|cert_|x509|self.signed|_signature|\bssl|\btls|'
                           r'\b407\b|proxy auth|proxy refused|credentials')


def failed_tool(lines):
    """The tool (`claude` or `codex`) that the last lines of a failed attempt say lost its
    network, or None. lines: the clean, non-empty lines."""
    lines = lines[-LAST_LINES:]
    for start in range(len(lines)):
        for end in range(start + 1, min(start + WRAPPED_LINES, len(lines)) + 1):
            if not all(map(RUNNER_LINE.match, lines[end:])):
                continue
            text = ' '.join(lines[start:end])
            tool = next((t for t, shape in SHAPES.items() if shape.fullmatch(text)), None)
            if tool:
                said = [line for line in lines[start:] if not line.startswith(WARNING)]
                return None if OTHER_PROBLEM.search(' '.join(said)) else tool
    return None


def error_text(tool):
    """The error of a run whose CLI lost its network: fixed text, with no line of the runner."""
    return f'the {tool} CLI cannot reach its API: the network is off or blocked'


# --- the check

CONNECT_S = 5  # for one address of the host
CHECK_S = 15   # for the whole check: the name lookup has no time limit of its own
# the variable with the base URL of a tool, and the URL of its API
API_URLS = {'claude': ('ANTHROPIC_BASE_URL', 'https://api.anthropic.com'),
            'codex': ('OPENAI_BASE_URL', 'https://api.openai.com')}
LOOPBACK = ('localhost', '127.0.0.1', '::1')


def api_url(tool):
    """The URL that the check of a run uses: the base URL of the tool, else its API."""
    name, standard = API_URLS[tool]
    base = os.environ.get(name)
    return base if base and address(base) else standard


def address(url):
    """(host, port) of a URL or of a `host:port` text; None when it names no host."""
    try:
        parts = urllib.parse.urlsplit(url if '://' in url else f'http://{url}')
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not host:
        return None
    standard = 443 if parts.scheme == 'https' else 1080 if parts.scheme.startswith('socks') else 80
    return host, port or standard


def target(url):
    """Where the check connects: (host, port) of the proxy for url, else of url itself."""
    own = address(url)
    if own is None or own[0] in LOOPBACK:
        return own
    proxies = urllib.request.getproxies()
    proxy = proxies.get(urllib.parse.urlsplit(url).scheme) or proxies.get('all')
    with contextlib.suppress(OSError, UnicodeError):
        if proxy and urllib.request.proxy_bypass(own[0]):
            proxy = None
    return (address(proxy) if proxy else None) or own


def connects(host, port):
    """True when a TCP connection to the host opens. It sends no data."""
    opened = []

    def connect():
        with contextlib.suppress(OSError, UnicodeError, OverflowError):
            socket.create_connection((host, port), CONNECT_S).close()
            opened.append(True)

    worker = threading.Thread(target=connect, daemon=True)
    worker.start()
    worker.join(CHECK_S)
    return bool(opened)


def online(url):
    """True when the network to url is on."""
    fixed = os.environ.get('AUTOPILOT_NET_CHECK')
    if fixed in ('on', 'off'):
        return fixed == 'on'
    where = target(url)
    return where is not None and connects(*where)
