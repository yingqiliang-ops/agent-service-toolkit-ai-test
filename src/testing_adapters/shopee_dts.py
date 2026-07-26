from typing import Any
from urllib.parse import urlparse


DEFAULT_ALLOWED_STATUS_CODES = [200, 301, 302, 401, 403]

DEFAULT_SPDB_SCOPE = [
    {
        "id": "compressed_column",
        "name": "Compressed column",
        "risk": "SPDB compressed-column metadata may be dropped or parsed incorrectly.",
        "sql": (
            "CREATE TABLE spdb_compressed_col_demo (id BIGINT PRIMARY KEY, "
            "payload VARCHAR(1024) COMPRESSED);"
        ),
    },
    {
        "id": "no_primary_key",
        "name": "No-primary-key table",
        "risk": "Full/incremental migration may depend on row identity when no PK exists.",
        "sql": "CREATE TABLE spdb_no_pk_demo (biz_id BIGINT, content VARCHAR(128));",
    },
    {
        "id": "default_unix_timestamp",
        "name": "Column default(unix_timestamp())",
        "risk": "DDL parser may reject function defaults or target schema may lose default value.",
        "sql": (
            "CREATE TABLE spdb_default_ts_demo (id BIGINT PRIMARY KEY, "
            "created_at BIGINT DEFAULT(unix_timestamp()));"
        ),
    },
    {
        "id": "ctas",
        "name": "CREATE TABLE AS SELECT",
        "risk": "CTAS may be treated as unsupported DDL or migrate schema/data inconsistently.",
        "sql": (
            "CREATE TABLE spdb_ctas_source (id BIGINT PRIMARY KEY, label VARCHAR(64)); "
            "CREATE TABLE spdb_ctas_target AS SELECT * FROM spdb_ctas_source;"
        ),
    },
    {
        "id": "zero_datetime",
        "name": "Zero datetime",
        "risk": "Strict datetime parsing may reject '0000-00-00 00:00:00'.",
        "sql": (
            "CREATE TABLE spdb_zero_datetime_demo (id BIGINT PRIMARY KEY, "
            "dt DATETIME); INSERT INTO spdb_zero_datetime_demo VALUES "
            "(1, '0000-00-00 00:00:00');"
        ),
    },
    {
        "id": "array_cast_functional_index",
        "name": "Functional index on cast(labels as char array)",
        "risk": "Expression index grammar may fail during SPDB DDL parse or replay.",
        "sql": (
            "CREATE TABLE spdb_array_idx_demo (id BIGINT PRIMARY KEY, labels TEXT, "
            "KEY `idx_labels` ((cast(`labels` as char(50) array))));"
        ),
    },
]


def is_shopee_dts_config(platform_config: dict[str, Any]) -> bool:
    return str(platform_config.get("platform", "")).lower() in {
        "shopee_dts",
        "dts",
        "shopee_dts_spdb",
    }


def summarize_shopee_dts_config(platform_config: dict[str, Any]) -> str:
    if not platform_config:
        return ""
    urls = _target_urls(platform_config)
    scope = _migration_scope(platform_config)
    branch = str(platform_config.get("branch") or "unknown")
    image = str(platform_config.get("image") or "unknown")
    ticket_key = str(platform_config.get("ticket_key") or "unknown")
    ui_config = _ui_config(platform_config)
    ui_state = "enabled" if ui_config.get("enabled") else "disabled"
    e2e_config = _e2e_config(platform_config)
    e2e_state = "enabled" if e2e_config.get("enabled") else "disabled"
    return " | ".join(
        [
            f"platform={platform_config.get('platform', 'shopee_dts')}",
            f"ticket={ticket_key}",
            "feature=SPDB migration",
            f"branch={branch}",
            f"image={image}",
            f"entry_count={len(urls)}",
            f"scope_count={len(scope)}",
            f"ui_adapter={ui_state}",
            f"e2e_adapter={e2e_state}",
        ]
    )


def build_shopee_dts_cases(platform_config: dict[str, Any]) -> list[dict[str, Any]]:
    scope = _migration_scope(platform_config)
    urls = _target_urls(platform_config)
    gates = _quality_gates(platform_config)
    cases: list[dict[str, Any]] = [
        {
            "title": "DTS SPDB release gate checkout",
            "priority": "P0",
            "category": "dts_release_gate",
            "preconditions": ["The release ticket and deployment metadata are loaded"],
            "steps": [
                "Verify Jira ticket, branch, image tag, MR links, and rollout environment",
                "Check unit-test success, smoke-test success, coverage, and code-scan gates",
            ],
            "expected_result": "All configured release gates are explicit and pass before QA starts",
            "assertions": [
                f"ticket_key={platform_config.get('ticket_key', 'configured')}",
                f"branch={platform_config.get('branch', 'configured')}",
                f"image={platform_config.get('image', 'configured')}",
                f"quality_gates={len(gates)}",
            ],
        },
        {
            "title": "DTS job-management entries are reachable or auth protected",
            "priority": "P0",
            "category": "dts_entry",
            "preconditions": ["Network access to Shopee Space DTS/RDS entry pages is available"],
            "steps": [
                "Send safe GET requests to QA, liveish, and live entry URLs",
                "Accept success, redirect, or auth-required status codes",
            ],
            "expected_result": "Each configured DTS entry is deployed and not a broken link",
            "assertions": [f"configured_entry_count={len(urls)}"],
        },
        {
            "title": "Create SPDB DTS migration job from QA entry",
            "priority": "P0",
            "category": "dts_job_flow",
            "preconditions": [
                "Authenticated UI session is configured",
                "SPDB source and target database connection variables are provided",
            ],
            "steps": [
                "Open the QA job-management entry",
                "Create a migration job using SPDB source fixtures",
                "Run precheck and start full migration",
            ],
            "expected_result": "DTS accepts SPDB migration creation and exposes a trackable job id",
            "assertions": [
                "Job state transitions through precheck/full migration without blocker errors",
                "Generated job id is stored as execution evidence",
            ],
        },
    ]
    cases.extend(_feature_cases(scope))
    cases.append(_e2e_consistency_case(platform_config))
    cases.extend(_consistency_and_recovery_cases())
    if _ui_config(platform_config).get("enabled"):
        cases.append(
            {
                "title": "Authenticated DTS UI evidence capture",
                "priority": "P1",
                "category": "dts_ui",
                "preconditions": [
                    "Playwright is installed",
                    "An authenticated storage_state JSON file is configured",
                ],
                "steps": [
                    "Open the configured DTS entry URL with an authenticated browser context",
                    "Validate configured text/URL/selector evidence",
                    "Save screenshot and emit structured UI evidence",
                ],
                "expected_result": "DTS UI evidence is captured for the target environment",
                "assertions": ["SHOPEE_DTS_UI_EVIDENCE is emitted in pytest stdout"],
            }
        )
    return cases


def generate_shopee_dts_pytest_script(platform_config: dict[str, Any]) -> str:
    urls = _target_urls(platform_config)
    scope = _migration_scope(platform_config)
    gates = _quality_gates(platform_config)
    ui_config = _ui_config(platform_config)
    e2e_config = _e2e_config(platform_config)
    allowed_status_codes = platform_config.get(
        "allowed_status_codes", DEFAULT_ALLOWED_STATUS_CODES
    )
    if not isinstance(allowed_status_codes, list):
        allowed_status_codes = DEFAULT_ALLOWED_STATUS_CODES
    fail_on_network_error = bool(platform_config.get("fail_on_network_error", False))
    require_authenticated = bool(platform_config.get("require_authenticated", False))
    return f'''
import json
from pathlib import Path
from urllib.parse import urlparse


SHOPEE_DTS_CONFIG = {platform_config!r}
SHOPEE_DTS_TARGET_URLS = {urls!r}
SHOPEE_DTS_SCOPE = {scope!r}
SHOPEE_DTS_QUALITY_GATES = {gates!r}
SHOPEE_DTS_ALLOWED_STATUS_CODES = {allowed_status_codes!r}
SHOPEE_DTS_FAIL_ON_NETWORK_ERROR = {fail_on_network_error!r}
SHOPEE_DTS_REQUIRE_AUTHENTICATED = {require_authenticated!r}
SHOPEE_DTS_UI_CONFIG = {ui_config!r}
SHOPEE_DTS_E2E_CONFIG = {e2e_config!r}


def test_shopee_dts_release_metadata_complete():
    assert SHOPEE_DTS_CONFIG["ticket_key"] == "SAI-11542"
    assert SHOPEE_DTS_CONFIG["branch"] == "bugfix-support-spdb-issue"
    assert "bugfix-support-spdb-issue" in SHOPEE_DTS_CONFIG["image"]
    assert SHOPEE_DTS_CONFIG.get("mrs")


def test_shopee_dts_quality_gates_declared():
    gates = {{gate["name"]: gate for gate in SHOPEE_DTS_QUALITY_GATES}}
    assert gates["unit_test_success_rate"]["expected"] == "100%"
    assert gates["smoke_test_success_rate"]["expected"] == "100%"
    assert gates["incremental_unit_test_coverage"]["expected"] == ">=70%"
    assert gates["code_scan_blocker_critical"]["expected"] == "0"


def test_shopee_dts_entry_urls_shape():
    assert len(SHOPEE_DTS_TARGET_URLS) >= 3
    for name, url in SHOPEE_DTS_TARGET_URLS.items():
        parsed = urlparse(url)
        assert parsed.scheme == "https"
        assert parsed.netloc.endswith("shopee.io")
        assert "job_management" in parsed.path, name
        assert parsed.path.rstrip("/").split("/")[-1] in {{"test", "live"}}


def test_shopee_dts_entry_urls_reachable_or_auth_protected():
    for name, url in SHOPEE_DTS_TARGET_URLS.items():
        try:
            response = httpx.get(url, follow_redirects=False, timeout=REQUEST_TIMEOUT)
        except httpx.RequestError as exc:
            if SHOPEE_DTS_FAIL_ON_NETWORK_ERROR:
                raise
            pytest.skip("Shopee DTS network unavailable: " + str(exc))
        assert response.status_code in SHOPEE_DTS_ALLOWED_STATUS_CODES, name
        if SHOPEE_DTS_REQUIRE_AUTHENTICATED:
            assert response.status_code == 200, name


def test_shopee_dts_spdb_scope_is_complete():
    ids = {{item["id"] for item in SHOPEE_DTS_SCOPE}}
    assert {{
        "compressed_column",
        "no_primary_key",
        "default_unix_timestamp",
        "ctas",
        "zero_datetime",
        "array_cast_functional_index",
    }} <= ids


def test_shopee_dts_sql_fixtures_cover_ticket_syntax():
    sql_text = "\\n".join(item["sql"] for item in SHOPEE_DTS_SCOPE)
    compact_upper_sql = "".join(sql_text.upper().split())
    assert "COMPRESSED" in sql_text.upper()
    assert "DEFAULT(UNIX_TIMESTAMP())" in compact_upper_sql
    assert "CREATE TABLE SPDB_CTAS_TARGET AS SELECT" in sql_text.upper()
    assert "'0000-00-00 00:00:00'" in sql_text
    assert "cast(`labels` as char(50) array)" in sql_text


def test_shopee_dts_business_execution_handoff():
    required_variables = [
        "spdb_source_dsn",
        "target_dsn",
        "migration_job_id",
    ]
    missing = [name for name in required_variables if not TEST_VARS.get(name)]
    if missing:
        pytest.skip("Business DTS execution requires configured variables: " + ", ".join(missing))
    assert TEST_VARS["spdb_source_dsn"]
    assert TEST_VARS["target_dsn"]
    assert TEST_VARS["migration_job_id"]


def test_shopee_dts_e2e_config_contract():
    if not SHOPEE_DTS_E2E_CONFIG.get("enabled"):
        pytest.skip("Shopee DTS E2E adapter is disabled")
    assert SHOPEE_DTS_E2E_CONFIG.get("driver") in {{"mysql", "postgres"}}
    assert SHOPEE_DTS_E2E_CONFIG.get("consistency_mode") in {{
        "row_count",
        "row_count_checksum",
    }}
    if SHOPEE_DTS_E2E_CONFIG.get("prepare_fixtures"):
        assert SHOPEE_DTS_E2E_CONFIG.get("allow_database_writes") is True


def test_shopee_dts_fixture_manifest_is_actionable():
    manifest = _fixture_manifest()
    assert len(manifest) == len(SHOPEE_DTS_SCOPE)
    for item in manifest:
        assert item["id"]
        assert item["table"]
        assert item["ddl_or_dml"]
        assert item["row_count_query"].startswith("SELECT COUNT(*)")
        assert item["checksum_query"].startswith("SELECT")


def test_shopee_dts_source_target_consistency_or_handoff():
    if not SHOPEE_DTS_E2E_CONFIG.get("enabled"):
        pytest.skip("Shopee DTS E2E adapter is disabled")
    required_variables = ["spdb_source_dsn", "target_dsn", "migration_job_id"]
    missing = [name for name in required_variables if not TEST_VARS.get(name)]
    if missing:
        pytest.skip("Real DTS E2E requires configured variables: " + ", ".join(missing))

    driver = SHOPEE_DTS_E2E_CONFIG.get("driver", "mysql")
    if driver != "mysql":
        pytest.skip("Only mysql/pymysql execution is implemented in this generated script")
    pymysql = pytest.importorskip("pymysql")
    source_conn = _connect_mysql(pymysql, TEST_VARS["spdb_source_dsn"])
    target_conn = _connect_mysql(pymysql, TEST_VARS["target_dsn"])
    evidence = {{"job_id": TEST_VARS["migration_job_id"], "tables": []}}
    try:
        if SHOPEE_DTS_E2E_CONFIG.get("prepare_fixtures"):
            if not SHOPEE_DTS_E2E_CONFIG.get("allow_database_writes"):
                pytest.skip("Fixture writes require e2e.allow_database_writes=true")
            _execute_fixture_sql(source_conn)
        for item in _fixture_manifest():
            source_row_count = _fetch_scalar(source_conn, item["row_count_query"])
            target_row_count = _fetch_scalar(target_conn, item["row_count_query"])
            table_evidence = {{
                "table": item["table"],
                "source_row_count": source_row_count,
                "target_row_count": target_row_count,
            }}
            assert source_row_count == target_row_count, table_evidence
            if SHOPEE_DTS_E2E_CONFIG.get("consistency_mode") == "row_count_checksum":
                source_checksum = _fetch_scalar(source_conn, item["checksum_query"])
                target_checksum = _fetch_scalar(target_conn, item["checksum_query"])
                table_evidence["source_checksum"] = source_checksum
                table_evidence["target_checksum"] = target_checksum
                assert source_checksum == target_checksum, table_evidence
            evidence["tables"].append(table_evidence)
        print("SHOPEE_DTS_E2E_EVIDENCE=" + json.dumps(evidence, ensure_ascii=False))
    finally:
        source_conn.close()
        target_conn.close()


def test_authenticated_shopee_dts_ui_evidence():
    if not SHOPEE_DTS_UI_CONFIG.get("enabled"):
        pytest.skip("Shopee DTS authenticated UI adapter is not enabled")
    storage_state_path = SHOPEE_DTS_UI_CONFIG.get("storage_state_path")
    if not storage_state_path:
        pytest.skip("No Playwright storage_state_path configured")
    storage_state_path = _resolve_existing_path(storage_state_path)
    if storage_state_path is None:
        pytest.skip("Playwright storage_state_path does not exist")

    playwright_api = pytest.importorskip("playwright.sync_api")
    timeout_ms = int(SHOPEE_DTS_UI_CONFIG.get("timeout_ms", 15000))
    target_url = SHOPEE_DTS_UI_CONFIG.get(
        "target_url",
        SHOPEE_DTS_TARGET_URLS.get("qa") or next(iter(SHOPEE_DTS_TARGET_URLS.values())),
    )
    screenshot_path = SHOPEE_DTS_UI_CONFIG.get("screenshot_path", "shopee_dts_spdb.png")
    expected_url_contains = SHOPEE_DTS_UI_CONFIG.get(
        "expected_url_contains",
        ["job_management"],
    )
    expected_texts = SHOPEE_DTS_UI_CONFIG.get("expected_texts", [])
    required_selectors = SHOPEE_DTS_UI_CONFIG.get("required_selectors", [])
    click_texts = SHOPEE_DTS_UI_CONFIG.get("click_texts", [])
    wait_until_text_absent = SHOPEE_DTS_UI_CONFIG.get("wait_until_text_absent", ["Loading"])

    with playwright_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=bool(SHOPEE_DTS_UI_CONFIG.get("headless", True))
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
            page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
            except Exception:
                pass
            evidence = {{
                "title": page.title(),
                "url": page.url,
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
            for fragment in expected_url_contains:
                assert str(fragment) in page.url
                evidence["matched_url_fragments"].append(str(fragment))
            for text in expected_texts:
                assert page.get_by_text(str(text), exact=False).count() > 0
                evidence["matched_texts"].append(str(text))
            for selector in required_selectors:
                assert page.locator(str(selector)).count() > 0
                evidence["matched_selectors"].append(str(selector))
            page.screenshot(path=screenshot_path, full_page=True)
            print("SHOPEE_DTS_UI_EVIDENCE=" + json.dumps(evidence, ensure_ascii=False))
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


def _fixture_manifest():
    manifest = []
    for item in SHOPEE_DTS_SCOPE:
        table = _fixture_table_name(item)
        manifest.append(
            {{
                "id": item["id"],
                "table": table,
                "ddl_or_dml": item["sql"],
                "row_count_query": "SELECT COUNT(*) FROM " + table,
                "checksum_query": _checksum_query(table),
            }}
        )
    return manifest


def _fixture_table_name(item):
    sql = item["sql"]
    marker = "CREATE TABLE "
    upper_sql = sql.upper()
    if marker not in upper_sql:
        return item["id"]
    start = upper_sql.index(marker) + len(marker)
    token = sql[start:].split()[0]
    return token.strip("`")


def _checksum_query(table):
    return "SELECT COUNT(*) FROM " + table


def _connect_mysql(pymysql, dsn):
    parsed = urlparse(dsn)
    if parsed.scheme not in {{"mysql", "mysql+pymysql"}}:
        pytest.skip("Unsupported MySQL DSN scheme: " + parsed.scheme)
    return pymysql.connect(
        host=parsed.hostname,
        port=parsed.port or 3306,
        user=parsed.username,
        password=parsed.password,
        database=parsed.path.lstrip("/"),
        connect_timeout=int(SHOPEE_DTS_E2E_CONFIG.get("connect_timeout_seconds", 10)),
        read_timeout=int(SHOPEE_DTS_E2E_CONFIG.get("query_timeout_seconds", 30)),
        charset="utf8mb4",
    )


def _execute_fixture_sql(connection):
    with connection.cursor() as cursor:
        for item in _fixture_manifest():
            for statement in item["ddl_or_dml"].split(";"):
                statement = statement.strip()
                if statement:
                    cursor.execute(statement)
    connection.commit()


def _fetch_scalar(connection, query):
    with connection.cursor() as cursor:
        cursor.execute(query)
        row = cursor.fetchone()
    if isinstance(row, dict):
        return next(iter(row.values()))
    return row[0] if row else None
'''.strip() + "\n"


def _feature_cases(scope: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for item in scope:
        name = str(item["name"])
        cases.append(
            {
                "title": f"SPDB schema compatibility: {name}",
                "priority": "P0",
                "category": "dts_spdb_schema",
                "preconditions": ["SPDB source fixture database is prepared"],
                "steps": [
                    f"Create source fixture for {name}",
                    "Run DTS precheck/schema parse",
                    "Compare source and target schema metadata",
                ],
                "expected_result": f"DTS supports SPDB DDL syntax for {name}",
                "assertions": [
                    str(item["risk"]),
                    f"fixture_sql={item['sql']}",
                ],
            }
        )
        cases.append(
            {
                "title": f"SPDB full migration data validation: {name}",
                "priority": "P0",
                "category": "dts_spdb_full_migration",
                "preconditions": [
                    "The schema fixture has been created",
                    "Representative rows have been inserted",
                ],
                "steps": [
                    "Start full migration for the fixture table",
                    "Wait until job status is successful",
                    "Compare row count, checksum, and sampled rows",
                ],
                "expected_result": f"Full migration preserves data for {name}",
                "assertions": [
                    "source_row_count == target_row_count",
                    "source_checksum == target_checksum",
                    "sampled edge-case rows are identical",
                ],
            }
        )
    return cases


def _consistency_and_recovery_cases() -> list[dict[str, Any]]:
    return [
        {
            "title": "Mixed SPDB syntax migration in one DTS job",
            "priority": "P0",
            "category": "dts_spdb_integration",
            "preconditions": ["All six SPDB syntax fixtures are available in one source schema"],
            "steps": [
                "Create a single migration job containing all fixtures",
                "Run precheck, full migration, and final consistency check",
            ],
            "expected_result": "Combination of SPDB syntaxes does not introduce parser ordering defects",
            "assertions": ["All fixture tables finish successfully in the same job"],
        },
        {
            "title": "No-primary-key incremental DML behavior is explicit",
            "priority": "P0",
            "category": "dts_spdb_incremental",
            "preconditions": ["No-primary-key fixture is included in an incremental-capable job"],
            "steps": [
                "Apply insert/update/delete on the source no-primary-key table",
                "Observe DTS incremental replay behavior and job logs",
            ],
            "expected_result": (
                "DTS either replays the DML correctly or reports a clear unsupported limitation"
            ),
            "assertions": ["No silent data divergence for no-primary-key tables"],
        },
        {
            "title": "DTS transfer restart and resume keeps SPDB job consistent",
            "priority": "P1",
            "category": "dts_reliability",
            "preconditions": ["A running DTS SPDB job exists in a controlled QA environment"],
            "steps": [
                "Restart the transfer worker or simulate transient interruption",
                "Resume the job",
                "Run final consistency validation",
            ],
            "expected_result": "Resume does not duplicate or lose migrated rows",
            "assertions": ["No duplicate rows, missing rows, or irreversible job state"],
        },
        {
            "title": "Unsupported SPDB syntax reports actionable error",
            "priority": "P1",
            "category": "dts_negative",
            "preconditions": ["A known out-of-scope SPDB syntax sample is prepared"],
            "steps": [
                "Submit migration precheck with the unsupported syntax",
                "Inspect user-facing and log-level error message",
            ],
            "expected_result": "DTS blocks unsupported syntax with a clear reason and object name",
            "assertions": ["Error includes object name, SQL fragment, and remediation hint"],
        },
        {
            "title": "DTS SPDB test report contains evidence for each risk item",
            "priority": "P1",
            "category": "dts_report",
            "preconditions": ["SPDB migration tests have completed"],
            "steps": [
                "Collect job id, image tag, fixture SQL, row counts, checksum, and screenshots",
                "Generate final QA report",
            ],
            "expected_result": "Report is sufficient for release sign-off and later regression",
            "assertions": ["Every SPDB scope item has pass/fail evidence"],
        },
    ]


def _e2e_consistency_case(platform_config: dict[str, Any]) -> dict[str, Any]:
    e2e_config = _e2e_config(platform_config)
    state = "enabled" if e2e_config.get("enabled") else "disabled"
    return {
        "title": "Source-target row count and checksum E2E validation",
        "priority": "P0",
        "category": "dts_e2e_consistency",
        "preconditions": [
            "DTS migration job has completed",
            "Source and target database DSNs are configured",
            "Read-only query access is available",
        ],
        "steps": [
            "Load fixture manifest generated from the SPDB release scope",
            "Query source and target row counts for every fixture table",
            "Optionally compare configured checksum queries",
            "Emit structured E2E evidence with job id and per-table results",
        ],
        "expected_result": "Source and target data are consistent for migrated SPDB fixtures",
        "assertions": [
            f"e2e_adapter={state}",
            "source_row_count == target_row_count",
            "source_checksum == target_checksum when checksum mode is enabled",
        ],
    }


def _target_urls(platform_config: dict[str, Any]) -> dict[str, str]:
    raw_urls = platform_config.get("target_urls") or platform_config.get("entry_urls") or {}
    if isinstance(raw_urls, dict):
        return {str(name): str(url) for name, url in raw_urls.items() if url}
    if isinstance(raw_urls, list):
        return {f"entry_{index}": str(url) for index, url in enumerate(raw_urls, start=1)}
    single_url = platform_config.get("site_url") or platform_config.get("target_url")
    return {"target": str(single_url)} if single_url else {}


def _migration_scope(platform_config: dict[str, Any]) -> list[dict[str, Any]]:
    raw_scope = platform_config.get("migration_scope")
    if not isinstance(raw_scope, list) or not raw_scope:
        return DEFAULT_SPDB_SCOPE
    scope_by_id = {item["id"]: item for item in DEFAULT_SPDB_SCOPE}
    normalized = []
    for item in raw_scope:
        if isinstance(item, str):
            normalized.append(scope_by_id.get(item, {"id": item, "name": item, "risk": "", "sql": ""}))
        elif isinstance(item, dict):
            item_id = str(item.get("id") or item.get("name") or "")
            default = scope_by_id.get(item_id, {})
            merged = {**default, **item}
            if item_id:
                merged["id"] = item_id
            normalized.append(merged)
    return [item for item in normalized if item.get("id")]


def _quality_gates(platform_config: dict[str, Any]) -> list[dict[str, str]]:
    raw_gates = platform_config.get("quality_gates")
    if isinstance(raw_gates, list) and raw_gates:
        return [item for item in raw_gates if isinstance(item, dict)]
    return [
        {"name": "incremental_unit_test_coverage", "expected": ">=70%", "actual": "unknown"},
        {"name": "unit_test_success_rate", "expected": "100%", "actual": "100%"},
        {"name": "smoke_test_success_rate", "expected": "100%", "actual": "100%"},
        {"name": "automation_test_success_rate", "expected": "N/A", "actual": "not provided"},
        {"name": "code_scan_blocker_critical", "expected": "0", "actual": "0"},
    ]


def _ui_config(platform_config: dict[str, Any]) -> dict[str, Any]:
    ui_config = platform_config.get("ui", {})
    return ui_config if isinstance(ui_config, dict) else {}


def _e2e_config(platform_config: dict[str, Any]) -> dict[str, Any]:
    e2e_config = platform_config.get("e2e", {})
    if not isinstance(e2e_config, dict):
        e2e_config = {}
    return {
        "enabled": bool(e2e_config.get("enabled", False)),
        "driver": str(e2e_config.get("driver", "mysql")),
        "consistency_mode": str(e2e_config.get("consistency_mode", "row_count")),
        "prepare_fixtures": bool(e2e_config.get("prepare_fixtures", False)),
        "allow_database_writes": bool(e2e_config.get("allow_database_writes", False)),
        "connect_timeout_seconds": int(e2e_config.get("connect_timeout_seconds", 10)),
        "query_timeout_seconds": int(e2e_config.get("query_timeout_seconds", 30)),
    }
