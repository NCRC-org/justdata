"""What search engines and AI crawlers may see (robots.txt, sitemap.xml, X-Robots-Tag).

Production exposes the homepage and, once the flow is on, /request-access. Every
other deploy (staging, testing, local) is closed to crawlers entirely. The rules
are one `User-agent: *` group, so they bind AI crawlers the same as search engines.

The exception is the bots that draw a preview card when someone posts a link. They may
read shared reports (/s/), which stay out of search through their own noindex header.
"""
import logging
import os
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from flask import Flask, Response, abort, request

from justdata.main.access_request import config as access_request

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://justdata.org"
_warned_base = False

# Paths the homepage needs to render. Everything else under /static stays disallowed.
ASSET_PREFIXES = ("/static/css/", "/static/js/", "/static/img/", "/static/vendor/")

# Served without a robots header: static files and the crawl files themselves.
_ASSET_ROOTS = ("/static/", "/shared/", "/favicon.ico")
_CRAWL_FILES = ("/robots.txt", "/sitemap.xml")


# Bots that fetch a page only because a person posted its link.
PREVIEW_BOTS = ("Twitterbot", "LinkedInBot", "facebookexternalhit", "Slackbot", "Slackbot-LinkExpanding")


def _preview_rules() -> list:
    lines = [f"User-agent: {bot}" for bot in PREVIEW_BOTS]
    lines += ["Allow: /s/", "Allow: /static/img/"]
    if is_production():
        lines += [f"Allow: {p}$" for p in public_paths()]
    return lines + ["Disallow: /", ""]


def _sitemap_base() -> str:
    """The configured public address if it is an https origin with no path, else the default."""
    base = access_request.public_base_url()
    try:
        parts = urlsplit(base)
        ok = (
            parts.scheme == "https"
            and parts.hostname
            and parts.path in ("", "/")
            and not (parts.query or parts.fragment or parts.username or parts.password)
            and not any(c in base for c in " <>&\"'")
        )
    except ValueError:
        ok = False
    if ok:
        return base
    global _warned_base
    if not _warned_base:
        _warned_base = True
        logger.warning("PUBLIC_BASE_URL is not an https origin without a path; using %s", DEFAULT_BASE_URL)
    return DEFAULT_BASE_URL


def is_production() -> bool:
    return os.getenv("JUSTDATA_ENV") == "production"


def public_paths() -> tuple:
    """The page paths a crawler may index in production."""
    paths = ["/"]
    if access_request.enabled():
        paths.append(access_request.REQUEST_PATH)
    return tuple(paths)


def robots_text() -> str:
    if not is_production():
        return "\n".join(_preview_rules() + ["User-agent: *", "Disallow: /"]) + "\n"
    lines = _preview_rules() + ["User-agent: *", "Allow: /$"]
    lines += [f"Allow: {p}" for p in ASSET_PREFIXES]
    lines.append("Allow: /favicon.ico")
    if access_request.enabled():
        lines.append(f"Allow: {access_request.REQUEST_PATH}$")
    lines.append("Disallow: /")
    lines.append("")
    lines.append(f"Sitemap: {_sitemap_base()}/sitemap.xml")
    return "\n".join(lines) + "\n"


def sitemap_xml() -> str:
    base = _sitemap_base()
    urls = "".join(
        f"  <url><loc>{escape(base + p)}</loc></url>\n" for p in public_paths()
    )
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n")


def register_crawl_rules(app: Flask) -> None:
    @app.route("/robots.txt")
    def robots_txt():
        return Response(robots_text(), mimetype="text/plain")

    @app.route("/sitemap.xml")
    def sitemap():
        if not is_production():
            abort(404)
        return Response(sitemap_xml(), mimetype="application/xml")

    @app.after_request
    def robots_header(resp):
        path = request.path
        if is_production():
            if path.startswith(_ASSET_ROOTS) or path in _CRAWL_FILES:
                return resp
            # Only a real page is indexable; a 401 on "/" (gate closed) is not.
            if path in public_paths() and resp.status_code == 200:
                return resp
        # A route that already set its own header (share links send "noindex") keeps it.
        resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
        return resp
