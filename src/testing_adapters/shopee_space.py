import json
import urllib.parse
from typing import Any


SHOPEE_SPACE_HOST = "space.test.shopee.io"
DEFAULT_ALLOWED_STATUS_CODES = [200, 301, 302, 401, 403]


def is_shopee_space_config(platform_config: dict[str, Any]) -> bool:
    return str(platform_config.get("platform", "")).lower() in {
        "shopee_space",
        "space",
        "dbaas_space",
    }


def summarize_shopee_space_config(platform_config: dict[str, Any]) -> str:
    if not platform_config:
        return ""
    target = parse_shopee_space_target(platform_config)
    parts = [
        f"platform={platform_config.get('platform', 'shopee_space')}",
        f"host={target['host']}",
        f"database_id={target.get('database_id') or 'unknown'}",
        f"env={target.get('env') or 'unknown'}",
        f"active_tab={target.get('active_tab') or 'unknown'}",
        f"name={target.get('name') or 'unknown'}",
    ]
    ticket_url = platform_config.get("ticket_url")
    if ticket_url:
        parts.append(f"ticket_url={ticket_url}")
    return " | ".join(parts)


def parse_shopee_space_target(platform_config: dict[str, Any]) -> dict[str, Any]:
    site_url = str(platform_config.get("site_url") or platform_config.get("target_url") or "")
    parsed = urllib.parse.urlparse(site_url)
    query = urllib.parse.parse_qs(parsed.query)
    database_id = _extract_database_id(parsed.path)
    expected = platform_config.get("expected", {})
    if not isinstance(expected, dict):
        expected = {}
    return {
        "site_url": site_url,
        "ticket_url": str(platform_config.get("ticket_url") or ""),
        "scheme": parsed.scheme,
        "host": parsed.netloc,
        "path": parsed.path,
        "query": {key: values[-1] for key, values in query.items() if values},
        "database_id": str(expected.get("database_id") or database_id or ""),
        "env": str(expected.get("env") or _query_value(query, "env")),
        "active_tab": str(expected.get("active_tab") or _query_value(query, "activeTab")),
        "tab": str(expected.get("tab") or _query_value(query, "tab")),
        "name": str(expected.get("name") or _query_value(query, "name")),
    }


def build_shopee_space_cases(platform_config: dict[str, Any]) -> list[dict[str, Any]]:
    target = parse_shopee_space_target(platform_config)
    return [
        {
            "title": "Shopee Space target URL matches the requested RDS environment",
            "priority": "P0",
            "category": "real_platform",
            "preconditions": ["A Shopee Space database detail URL is provided"],
            "steps": [
                "Parse the Shopee Space URL",
                "Verify host, database id, environment, and selected tab",
            ],
            "expected_result": "The URL points to the intended RDS live-test page",
            "assertions": [
                f"Host is {SHOPEE_SPACE_HOST}",
                f"Database id is {target.get('database_id') or 'configured'}",
                f"Environment is {target.get('env') or 'configured'}",
            ],
        },
        {
            "title": "Shopee Space page is reachable or protected by authentication",
            "priority": "P0",
            "category": "real_platform",
            "preconditions": ["Network access to Shopee test environment is available"],
            "steps": ["Send a safe GET request to the target page without following redirects"],
            "expected_result": "The page returns success, redirect, or an auth-required status",
            "assertions": ["Status code is in the configured allow-list"],
        },
        {
            "title": "Confluence release ticket is reachable or protected by authentication",
            "priority": "P1",
            "category": "real_platform",
            "preconditions": ["A Confluence release ticket URL is provided"],
            "steps": ["Send a safe GET request to the ticket URL without following redirects"],
            "expected_result": "The ticket returns success, redirect, or an auth-required status",
            "assertions": ["Status code is in the configured allow-list"],
        },
        {
            "title": "Authenticated RDS slow-query validation handoff",
            "priority": "P1",
            "category": "real_platform_handoff",
            "preconditions": [
                "An authenticated browser/session adapter is available",
                "The release ticket's exact business assertions are loaded",
            ],
            "steps": [
                "Open the Shopee Space RDS database detail page",
                "Switch to the configured slow-query tab",
                "Validate table visibility, filters, pagination, and data consistency",
            ],
            "expected_result": "The slow-query page satisfies the release ticket assertions",
            "assertions": [
                "This case is generated as a handoff until authenticated UI hooks are configured"
            ],
        },
    ]


def generate_shopee_space_pytest_script(platform_config: dict[str, Any]) -> str:
    target = parse_shopee_space_target(platform_config)
    allowed_status_codes = platform_config.get(
        "allowed_status_codes", DEFAULT_ALLOWED_STATUS_CODES
    )
    if not isinstance(allowed_status_codes, list):
        allowed_status_codes = DEFAULT_ALLOWED_STATUS_CODES
    require_authenticated = bool(platform_config.get("require_authenticated", False))
    fail_on_network_error = bool(platform_config.get("fail_on_network_error", False))
    target_json = json.dumps(target, ensure_ascii=False, indent=2)
    status_json = json.dumps(allowed_status_codes)
    return f'''
from urllib.parse import parse_qs, urlparse


SHOPEE_SPACE_TARGET = {target_json}
SHOPEE_ALLOWED_STATUS_CODES = {status_json}
SHOPEE_REQUIRE_AUTHENTICATED = {require_authenticated!r}
SHOPEE_FAIL_ON_NETWORK_ERROR = {fail_on_network_error!r}


def test_shopee_space_url_shape():
    parsed = urlparse(SHOPEE_SPACE_TARGET["site_url"])
    query = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert parsed.netloc == "{SHOPEE_SPACE_HOST}"
    assert "/database-details/" in parsed.path
    assert parsed.path.rstrip("/").split("/")[-1] == SHOPEE_SPACE_TARGET["database_id"]
    assert query["env"][-1] == SHOPEE_SPACE_TARGET["env"]
    assert query["activeTab"][-1] == SHOPEE_SPACE_TARGET["active_tab"]


def test_shopee_space_page_reachable_or_auth_protected():
    try:
        response = httpx.get(
            SHOPEE_SPACE_TARGET["site_url"],
            follow_redirects=False,
            timeout=REQUEST_TIMEOUT,
        )
    except httpx.RequestError as exc:
        if SHOPEE_FAIL_ON_NETWORK_ERROR:
            raise
        pytest.skip("Shopee Space network unavailable: " + str(exc))
    assert response.status_code in SHOPEE_ALLOWED_STATUS_CODES
    if SHOPEE_REQUIRE_AUTHENTICATED:
        assert response.status_code == 200


def test_confluence_ticket_reachable_or_auth_protected():
    if not SHOPEE_SPACE_TARGET["ticket_url"]:
        pytest.skip("No Confluence ticket URL was configured")
    try:
        response = httpx.get(
            SHOPEE_SPACE_TARGET["ticket_url"],
            follow_redirects=False,
            timeout=REQUEST_TIMEOUT,
        )
    except httpx.RequestError as exc:
        if SHOPEE_FAIL_ON_NETWORK_ERROR:
            raise
        pytest.skip("Confluence network unavailable: " + str(exc))
    assert response.status_code in SHOPEE_ALLOWED_STATUS_CODES


def test_authenticated_rds_slow_query_validation_handoff():
    pytest.skip(
        "Requires authenticated Shopee Space UI adapter and release-ticket assertions"
    )
'''.strip() + "\n"


def _query_value(query: dict[str, list[str]], key: str) -> str:
    values = query.get(key, [])
    return values[-1] if values else ""


def _extract_database_id(path: str) -> str:
    parts = [part for part in path.split("/") if part]
    if "database-details" not in parts:
        return ""
    index = parts.index("database-details")
    if index + 1 >= len(parts):
        return ""
    return parts[index + 1]
