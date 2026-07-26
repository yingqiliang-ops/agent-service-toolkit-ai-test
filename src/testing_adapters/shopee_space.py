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
    ui_config = _ui_config(platform_config)
    if ui_config:
        ui_state = "enabled" if ui_config.get("enabled") else "disabled"
        parts.append(f"ui_adapter={ui_state}")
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
    ui_config = _ui_config(platform_config)
    cases = [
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
    ]
    if ui_config.get("enabled"):
        cases.append(
            {
                "title": "Authenticated Shopee Space slow-query UI validation",
                "priority": "P0",
                "category": "real_platform_ui",
                "preconditions": [
                    "Playwright is installed",
                    "An authenticated storage_state JSON file is configured",
                    "Network access to Shopee Space is available",
                ],
                "steps": [
                    "Launch Chromium with the authenticated storage state",
                    "Open the configured RDS database detail page",
                    "Verify the URL, configured visible texts, and required selectors",
                ],
                "expected_result": "The authenticated slow-query page loads as expected",
                "assertions": [
                    f"Current URL contains {target.get('active_tab') or 'slow-query'}",
                    "Configured UI evidence is visible",
                ],
            }
        )
    else:
        cases.append(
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
                    "This case is generated as a handoff until authenticated UI "
                    "hooks are configured"
                ],
            }
        )
    return cases


def generate_shopee_space_pytest_script(platform_config: dict[str, Any]) -> str:
    target = parse_shopee_space_target(platform_config)
    allowed_status_codes = platform_config.get(
        "allowed_status_codes", DEFAULT_ALLOWED_STATUS_CODES
    )
    if not isinstance(allowed_status_codes, list):
        allowed_status_codes = DEFAULT_ALLOWED_STATUS_CODES
    require_authenticated = bool(platform_config.get("require_authenticated", False))
    fail_on_network_error = bool(platform_config.get("fail_on_network_error", False))
    ui_config = _ui_config(platform_config)
    target_literal = repr(target)
    status_literal = repr(allowed_status_codes)
    ui_literal = repr(ui_config)
    return f'''
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse


SHOPEE_SPACE_TARGET = {target_literal}
SHOPEE_ALLOWED_STATUS_CODES = {status_literal}
SHOPEE_REQUIRE_AUTHENTICATED = {require_authenticated!r}
SHOPEE_FAIL_ON_NETWORK_ERROR = {fail_on_network_error!r}
SHOPEE_UI_CONFIG = {ui_literal}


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


def test_authenticated_shopee_space_slow_query_ui():
    if not SHOPEE_UI_CONFIG.get("enabled"):
        pytest.skip("Shopee Space authenticated UI adapter is not enabled")
    storage_state_path = SHOPEE_UI_CONFIG.get("storage_state_path")
    if not storage_state_path:
        pytest.skip("No Playwright storage_state_path configured")
    storage_state_path = _resolve_existing_path(storage_state_path)
    if storage_state_path is None:
        pytest.skip("Playwright storage_state_path does not exist")

    playwright_api = pytest.importorskip("playwright.sync_api")
    timeout_ms = int(SHOPEE_UI_CONFIG.get("timeout_ms", 15000))
    screenshot_path = SHOPEE_UI_CONFIG.get("screenshot_path", "shopee_space_ui.png")
    click_texts = SHOPEE_UI_CONFIG.get("click_texts", [])
    wait_until_text_absent = SHOPEE_UI_CONFIG.get("wait_until_text_absent", ["Loading"])
    fail_on_console_errors = bool(SHOPEE_UI_CONFIG.get("fail_on_console_errors", False))
    expected_url_contains = SHOPEE_UI_CONFIG.get(
        "expected_url_contains",
        [SHOPEE_SPACE_TARGET["active_tab"], SHOPEE_SPACE_TARGET["database_id"]],
    )
    expected_texts = SHOPEE_UI_CONFIG.get("expected_texts", [])
    required_selectors = SHOPEE_UI_CONFIG.get("required_selectors", [])

    with playwright_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=bool(SHOPEE_UI_CONFIG.get("headless", True))
        )
        try:
            context = browser.new_context(storage_state=storage_state_path)
        except Exception as exc:
            browser.close()
            pytest.skip("Could not load Playwright storage_state_path: " + str(exc))
        page = context.new_page()
        console_errors = []
        request_failures = []
        bad_responses = []
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text[:500]) if msg.type == "error" else None,
        )
        page.on(
            "requestfailed",
            lambda request: request_failures.append(
                {{"url": request.url[:500], "failure": str(request.failure)}}
            ),
        )
        page.on(
            "response",
            lambda response: bad_responses.append(
                {{"status": response.status, "url": response.url[:500]}}
            )
            if response.status >= 400
            else None,
        )
        try:
            page.goto(
                SHOPEE_SPACE_TARGET["site_url"],
                wait_until="domcontentloaded",
                timeout=timeout_ms,
            )
            try:
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
            except Exception:
                pass
            current_url = page.url
            evidence = {{
                "title": page.title(),
                "url": current_url,
                "clicked_texts": [],
                "matched_url_fragments": [],
                "matched_texts": [],
                "matched_selectors": [],
                "loading_texts_cleared": [],
                "remaining_loading_texts": [],
                "console_errors": console_errors,
                "request_failures": request_failures,
                "bad_responses": bad_responses,
                "screenshot_path": screenshot_path,
            }}
            for loading_text in wait_until_text_absent:
                try:
                    page.wait_for_function(
                        "(text) => !document.body.innerText.includes(text)",
                        str(loading_text),
                        timeout=timeout_ms,
                    )
                    evidence["loading_texts_cleared"].append(str(loading_text))
                except Exception:
                    evidence["remaining_loading_texts"].append(str(loading_text))
            for text in click_texts:
                locator = page.get_by_text(str(text), exact=False)
                assert locator.count() > 0
                locator.first.click()
                evidence["clicked_texts"].append(str(text))
                try:
                    page.wait_for_load_state("networkidle", timeout=timeout_ms)
                except Exception:
                    pass
                current_url = page.url
            for fragment in expected_url_contains:
                assert str(fragment) in current_url
                evidence["matched_url_fragments"].append(str(fragment))
            for text in expected_texts:
                assert page.get_by_text(str(text), exact=False).count() > 0
                evidence["matched_texts"].append(str(text))
            for selector in required_selectors:
                assert page.locator(str(selector)).count() > 0
                evidence["matched_selectors"].append(str(selector))
            page.screenshot(path=screenshot_path, full_page=True)
            print("SHOPEE_UI_EVIDENCE=" + json.dumps(evidence, ensure_ascii=False))
            assert not evidence["remaining_loading_texts"], evidence
            if fail_on_console_errors:
                assert not console_errors, evidence
        finally:
            context.close()
            browser.close()


def _resolve_existing_path(path_value):
    path = Path(str(path_value)).expanduser()
    if path.is_absolute() and path.exists():
        return str(path)
    candidates = [Path.cwd() / path]
    candidates.extend(parent / path for parent in Path.cwd().parents)
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None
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


def _ui_config(platform_config: dict[str, Any]) -> dict[str, Any]:
    ui_config = platform_config.get("ui", {})
    return ui_config if isinstance(ui_config, dict) else {}
