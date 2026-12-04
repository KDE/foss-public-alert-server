# SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Drift test that keeps the OpenAPI documentation in sync with the actual API.

The API is defined by Django's URL configuration (``foss_public_alert_server.urls``)
and the HTTP behaviours of the corresponding views. The OpenAPI specification lives
in ``openAPI-docu.yaml`` at the repository root.

The two checks are:

1. Every path (and HTTP method) documented in ``openAPI-docu.yaml`` must exist in
   the Django URL configuration. This catches stale documentation, e.g. the
   historical ``/source/area_status`` vs. the real ``/sources/area_status``.
2. Every HTTP endpoint in the Django URL configuration must be documented. This
   catches new endpoints that were added without updating the OpenAPI spec.

Deliberately undocumented routes (e.g. the Django admin sub-routes, the media
serving in DEBUG mode, and pure redirect index pages) are collected in
``_NON_API_ROUTES`` and skipped.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.test import SimpleTestCase
from django.urls.resolvers import URLPattern, URLResolver

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is optional
    yaml = None

# Repository root, relative to this test file:
#   foss_public_alert_server/foss_public_alert_server/test_openAPI_sync.py
_REPO_ROOT = Path(__file__).resolve().parents[2]
_OPENAPI_FILE = _REPO_ROOT / "openAPI-docu.yaml"

# Full-path (without leading slash) prefixes of routes that are not part of the
# public API and therefore must not be required to appear in the OpenAPI spec.
# ``cap`` is the media root used for storing CAP documents in DEBUG mode.
_NON_API_PREFIXES = ("cap",)

# Sub-routes of the Django admin interface. The top-level ``/admin/`` index is
# documented, but all dynamically generated sub-routes (``login/``, ``logout/``,
# ``<app_label>/...``) are not part of this API surface.
_ADMIN_SUBROUTE_PREFIX = "/admin/"

# Callbacks that are pure redirect helpers and not part of the API surface.
# Note: only ``sourceFeedHandler.views.index`` is a redirect; the
# similarly-named ``configuration.views.index`` renders the (documented)
# ``/config/`` page and must NOT be filtered.
_NON_API_CALLBACKS = ("sourceFeedHandler.views.index",)


def _is_non_api(path: str) -> bool:
    """Return True for routes that must not appear in the OpenAPI spec."""
    if any(path.startswith("/" + prefix) for prefix in _NON_API_PREFIXES):
        return True
    # Only the admin index is documented; exclude all admin sub-routes.
    if path.startswith(_ADMIN_SUBROUTE_PREFIX) and path != _ADMIN_SUBROUTE_PREFIX:
        return True
    return False


def _path_to_openapi(route: str) -> str:
    """
    Convert a Django URL pattern like ``alert/<uuid:identifier>`` into OpenAPI
    syntax like ``/alert/{identifier}``.

    Only ``path()`` based routes (i.e. without leading ``^``) are translatable.
    Regex-style routes (``re_path``, ``^...$``) are not part of this API and
    return ``None``.
    """
    if route.startswith("^"):
        return None
    # `<converter:name>` -> `{name}`, and plain `<name>` -> `{name}`
    return re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", route)


def _collect_url_paths() -> set[tuple[str, frozenset[str]]]:
    """
    Collect all API-relevant routes of the root URL configuration.

    Returns a set of ``(openapi_path_without_query, http_methods)`` tuples,
    where ``openapi_path_without_query`` is in OpenAPI syntax (e.g.
    ``/alert/{identifier}``) and ``http_methods`` is a ``frozenset`` of the
    HTTP methods allowed by the view.
    """
    from django.urls import get_resolver

    result: set[tuple[str, frozenset[str]]] = set()
    root = get_resolver()

    def walk(resolver: URLResolver, prefix: str) -> None:
        for pattern in resolver.url_patterns:
            if isinstance(pattern, URLPattern):
                route = _path_to_openapi(str(pattern.pattern))
                if route is None:
                    continue
                full = prefix + route
                if not full.startswith("/"):
                    full = "/" + full
                if _is_non_api(full):
                    continue
                # Skip pure redirect helpers.
                lookup = getattr(pattern, "lookup_str", "") or ""
                if any(s in lookup for s in _NON_API_CALLBACKS):
                    continue
                methods = _allowed_methods(pattern.callback)
                result.add((full, frozenset(methods)))
            elif isinstance(pattern, URLResolver):
                route = str(pattern.pattern)
                if route.startswith("^"):
                    # regex include (e.g. the prometheus root include), just
                    # descend without adding a prefix part.
                    walk(pattern, prefix)
                else:
                    walk(pattern, prefix + route)

    walk(root, "")
    return result


def _allowed_methods(callback) -> set[str]:
    """
    Determine the allowed HTTP methods of a view.

    Function views that use Django's ``@require_http_methods`` decorator expose
    ``_allowed_methods``. Class-based views expose ``http_method_names``
    (including instances passed directly to ``path()``).
    Views without any explicit restriction are assumed to allow all methods,
    i.e. the empty set is returned.
    """
    callback_or_class = getattr(callback, "view_class", callback)
    http_method_names = getattr(callback_or_class, "http_method_names", None)
    if http_method_names:
        return {m.upper() for m in http_method_names}
    if getattr(callback, "_allowed_methods", None):
        return {m.upper() for m in callback._allowed_methods}
    return set()


def _load_documented_paths() -> dict[str, set[str]]:
    """Load ``openAPI-docu.yaml`` and return ``{path: {http_methods}}``."""
    if yaml is not None:
        with open(_OPENAPI_FILE, encoding="utf-8") as f:
            spec = yaml.safe_load(f)
        paths = spec.get("paths", {})
        return {path: {op.upper() for op in operations} for path, operations in paths.items()}

    # PyYAML is not installed: fall back to a minimal extraction of the
    # ``paths:`` section. Only the path keys and their direct HTTP method
    # children are needed for the drift check.
    result: dict[str, set[str]] = {}
    with open(_OPENAPI_FILE, encoding="utf-8") as f:
        lines = f.readlines()
    in_paths = False
    current: str | None = None
    for line in lines:
        stripped = line.rstrip("\n")
        if not in_paths:
            if re.match(r"^paths:\s*$", stripped):
                in_paths = True
            continue
        if re.match(r"^[A-Za-z][A-Za-z0-9_-]*:\s*$", stripped):
            # leave the paths section
            break
        m = re.match(r"^  (/\S*):\s*$", stripped)
        if m:
            current = m.group(1)
            result.setdefault(current, set())
            continue
        m = re.match(r"^    ([A-Za-z]+):\s*$", stripped)
        if m and current is not None:
            result[current].add(m.group(1).upper())
    return result


def _normalize_parameter_names(path: str) -> str:
    """Normalize placeholder names so ``{UUID}`` and ``{identifier}`` match."""
    return re.sub(r"\{[^}]+\}", "{}", path)


class OpenAPIDriftTest(SimpleTestCase):
    """Ensure the OpenAPI spec and the Django URL configuration agree."""

    def test_documented_paths_exist_in_code(self):
        documented = _load_documented_paths()
        code_paths = {path for path, _ in _collect_url_paths()}

        missing = [
            path
            for path in documented
            if _normalize_parameter_names(path) not in code_paths
        ]
        self.assertEqual(
            missing,
            [],
            "OpenAPI documents paths that do not exist in the Django URL "
            "configuration. Either the endpoint was removed/renamed or the "
            "documentation is stale. Update openAPI-docu.yaml accordingly.",
        )

    def test_code_paths_are_documented(self):
        documented = _load_documented_paths()
        documented_normalized = {_normalize_parameter_names(p) for p in documented}
        code_paths = _collect_url_paths()

        undocumented = [
            (path, sorted(methods) if methods else None)
            for path, methods in sorted(code_paths)
            if _normalize_parameter_names(path) not in documented_normalized
        ]
        self.assertEqual(
            undocumented,
            [],
            "The Django URL configuration contains endpoints that are missing "
            "from openAPI-docu.yaml. Add them to the specification.",
        )

    def test_documented_methods_exist_in_code(self):
        documented = _load_documented_paths()
        code_by_path: dict[str, set[str]] = {}
        for path, methods in _collect_url_paths():
            code_by_path.setdefault(_normalize_parameter_names(path), set()).update(
                methods
            )

        mismatches = []
        for doc_path, doc_methods in documented.items():
            normalized = _normalize_parameter_names(doc_path)
            code_methods = code_by_path.get(normalized, set())
            if not code_methods:
                continue  # path-level issues already covered by the other tests
            missing = sorted(doc_methods - code_methods)
            if missing:
                mismatches.append(f"{doc_path}: documented methods {sorted(doc_methods)} but code allows {sorted(code_methods)}")

        self.assertEqual(
            mismatches,
            [],
            "Documents HTTP methods that are not implemented for the endpoint. "
            "Either the view needs @require_http_methods or the spec is wrong.",
        )
