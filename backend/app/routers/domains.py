"""A university's own domains, on its admin page (Website), without the platform owner.

GET    /admin/domains                {target, server_ip, domains: [{host, verified, custom, primary,
                                      added_at, verified_at}]}
POST   /admin/domains                {host}: add it, unverified (409 if any university has it)
POST   /admin/domains/{host}/check   look up its DNS; verified only if it points to this server
DELETE /admin/domains/{host}         remove a domain the university added

An unverified domain is not used: it opens no chat and Caddy gets no certificate for it
(tenants.by_host, tls_check). The app's role, giu_app, for the admin's own university: row-level
security (migration 015) lets it see and change only that university's rows, add only
unverified domains of its own, and remove only those. Whether another university uses a
domain comes from domain_in_use(), which answers only true or false. University admins only.
"""
import logging

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import config, domains, tenants
from app.auth import tenant_admin
from app.db import get_connection

router = APIRouter(prefix="/admin/domains", dependencies=[Depends(tenant_admin)])
log = logging.getLogger("uvicorn.error")


class DomainIn(BaseModel):
    host: str = Field(min_length=1, max_length=300)


def listed(tenant: tenants.Tenant) -> dict:
    with get_connection(tenant.id) as conn:
        rows = conn.execute("SELECT host, verified, custom, is_primary, added_at, verified_at FROM tenant_domains "
                            "WHERE tenant_id = %s ORDER BY custom, is_primary DESC, host", (tenant.id,)).fetchall()
    return {"target": f"{tenant.slug}.{config.PLATFORM_DOMAIN}", "server_ip": ", ".join(config.SERVER_PUBLIC_IPS) or None,
            "domains": [{"host": host, "verified": verified, "custom": custom, "primary": primary,
                         "added_at": added.isoformat() if added else None,
                         "verified_at": checked.isoformat() if checked else None}
                        for host, verified, custom, primary, added, checked in rows]}


@router.get("")
def list_domains():
    return listed(tenants.current())


@router.post("")
def add_domain(body: DomainIn):
    tenant = tenants.current()
    host = domains.clean_host(body.host)
    if reason := domains.problem(host):
        raise HTTPException(400, reason)
    with get_connection(tenant.id) as conn:
        count = conn.execute("SELECT count(*) FROM tenant_domains WHERE tenant_id = %s AND custom", (tenant.id,)).fetchone()[0]
        if count >= config.MAX_CUSTOM_DOMAINS:
            raise HTTPException(400, f"A university can add up to {config.MAX_CUSTOM_DOMAINS} domains.")
        # Another university's rows are invisible here: ask the narrow function
        if conn.execute("SELECT domain_in_use(%s)", (host,)).fetchone()[0]:
            raise HTTPException(409, f"{host} is already used by a university.")
        try:  # (two admins adding it at the same moment: the primary key still refuses one)
            with conn.transaction():
                conn.execute("INSERT INTO tenant_domains (host, tenant_id, is_primary, verified, custom) "
                             "VALUES (%s, %s, false, false, true)", (host, tenant.id))
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, f"{host} is already used by a university.")
    log.info("Admin: %s added the domain %s (not verified yet)", tenant.slug, host)
    return listed(tenant)


def own_custom(conn, tenant: tenants.Tenant, host: str) -> None:
    """404 unless `host` is a domain this university added."""
    row = conn.execute("SELECT 1 FROM tenant_domains WHERE host = %s AND tenant_id = %s AND custom",
                       (domains.clean_host(host), tenant.id)).fetchone()
    if row is None:
        raise HTTPException(404, "Your university has not added this domain.")


@router.post("/{host}/check")
async def check_domain(host: str):
    tenant = tenants.current()
    host = domains.clean_host(host)
    with get_connection(tenant.id) as conn:
        own_custom(conn, tenant, host)
    verified, message = await run_in_threadpool(domains.points_here, host, tenant.slug)
    with get_connection(tenant.id) as conn:
        conn.execute("UPDATE tenant_domains SET verified = %s, verified_at = CASE WHEN %s THEN now() END "
                     "WHERE host = %s AND tenant_id = %s AND custom", (verified, verified, host, tenant.id))
    tenants._by_host.pop(host, None)  # works at once, not after the cache's minute
    log.info("Admin: %s checked the domain %s: %s", tenant.slug, host, message)
    return {**listed(tenant), "verified": verified, "message": message}


@router.delete("/{host}")
def remove_domain(host: str):
    tenant = tenants.current()
    host = domains.clean_host(host)
    with get_connection(tenant.id) as conn:
        own_custom(conn, tenant, host)
        conn.execute("DELETE FROM tenant_domains WHERE host = %s AND tenant_id = %s AND custom", (host, tenant.id))
    tenants._by_host.pop(host, None)
    log.info("Admin: %s removed the domain %s", tenant.slug, host)
    return listed(tenant)
