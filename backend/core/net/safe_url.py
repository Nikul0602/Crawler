"""SSRF-safe URL and address validation helpers."""

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "0.0.0.0",
    "metadata.google.internal",
}


def _literal_address(value: str):
    value = value.strip().strip("[]")
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        # Reject common integer-encoded IPv4 literals such as 0x7f000001.
        try:
            base = 16 if value.lower().startswith("0x") else 10
            integer = int(value, base)
            if 0 <= integer <= 2**32 - 1:
                return ipaddress.IPv4Address(integer)
        except ValueError:
            pass
    return None


def is_blocked_address(value: str) -> bool:
    address = _literal_address(value)
    if address is None:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return not address.is_global


def resolve_public_addresses(host: str, port: int | None = None) -> set[str]:
    literal = _literal_address(host)
    if literal is not None:
        addresses = {str(literal)}
    else:
        try:
            addresses = {
                result[4][0]
                for result in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            }
        except socket.gaierror as exc:
            raise ValueError(f"Hostname cannot be resolved: {host}") from exc
    if not addresses or any(is_blocked_address(address) for address in addresses):
        raise ValueError("Hostname resolves to a private or reserved address")
    return addresses


def validate_public_url(url: str) -> str:
    value = (url or "").strip()
    parsed = urlparse(value)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError("Only http and https URLs are allowed")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not allowed")
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or host in BLOCKED_HOSTS or is_blocked_address(host):
        raise ValueError("Private, loopback, link-local, or metadata hosts are blocked")
    resolve_public_addresses(host, parsed.port)
    return value


def redirect_url(current_url: str, location: str) -> str:
    """Resolve a redirect and validate its destination before the next hop."""
    return validate_public_url(urljoin(current_url, location))
