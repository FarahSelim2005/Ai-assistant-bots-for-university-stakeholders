"""A university's own domain (e.g. chat.auc.edu.eg), added on its admin page (Website): which
names may be added, and whether a domain's DNS points to this server.

A domain points here when every address it resolves to (following CNAMEs) is one of the
server's: config.SERVER_PUBLIC_IPS and the addresses of <slug>.PLATFORM_DOMAIN and
PLATFORM_DOMAIN. Until then it is unverified (tenant_domains.verified): it opens no chat and
Caddy gets no certificate for it (tenants.by_host, tls_check).
"""
import ipaddress
import re
import socket

from app import config

LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def clean_host(text: str) -> str:
    """"https://Chat.AUC.edu.eg/" -> "chat.auc.edu.eg" (no scheme, path, port or final dot)."""
    host = text.strip().lower()
    host = re.sub(r"^[a-z]+://", "", host).split("/", 1)[0].split(":", 1)[0].rstrip(".")
    return host


def problem(host: str) -> str | None:
    """Why `host` cannot be added as a university's own domain, or None."""
    if not host or len(host) > 253 or "." not in host:
        return "Enter a domain like chat.youruniversity.edu."
    try:
        ipaddress.ip_address(host)
        return "Enter a domain name, not an IP address."
    except ValueError:
        pass
    if not all(LABEL.match(label) for label in host.split(".")) or host.split(".")[-1].isdigit():
        return "This is not a valid domain name."
    platform = config.PLATFORM_DOMAIN
    if host == platform or host.endswith(f".{platform}") or host == "localhost" or host.endswith(".localhost"):
        return f"Addresses under {platform} are made by the platform; add your own domain."
    return None


def addresses(host: str) -> set[str]:
    """The IP addresses `host` resolves to (CNAMEs followed); empty if it does not resolve."""
    try:
        return {info[4][0] for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)}
    except (socket.gaierror, UnicodeError, OSError):
        return set()


def server_addresses(slug: str) -> set[str]:
    """This server's addresses: SERVER_PUBLIC_IP, and those of the platform's own names."""
    found = set(config.SERVER_PUBLIC_IPS)
    if config.PLATFORM_DOMAIN != "localhost":
        found |= addresses(f"{slug}.{config.PLATFORM_DOMAIN}") | addresses(config.PLATFORM_DOMAIN)
    return found


def points_here(host: str, slug: str) -> tuple[bool, str]:
    """(whether the domain's DNS points to this server, a sentence for the admin)."""
    found = addresses(host)
    if not found:
        return False, f"{host} has no DNS record yet. Add the record below; it can take up to an hour to work."
    ours = server_addresses(slug)
    if not ours:
        return False, "The server's address is not set up (SERVER_PUBLIC_IP), so domains cannot be checked yet."
    others = sorted(found - ours)
    if others:
        return False, f"{host} points to {', '.join(others)}, not to this server. Change its DNS record as shown below."
    return True, f"{host} points to this server."
