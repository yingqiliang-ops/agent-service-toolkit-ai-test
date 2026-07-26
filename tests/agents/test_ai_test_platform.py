import sys

import pytest

from ai_test_platform import (
    AITestPlatformError,
    RunnerResult,
    TestPlatformInputs as PlatformInputs,
    extract_python_code,
    find_regression_matches,
    generate_offline_pytest_script,
    generate_offline_review,
    generate_offline_test_cases,
    generate_mock_server_code,
    parse_junit_xml,
    platform_inputs_from_state,
    platform_inputs_to_state,
    run_pytest_if_allowed,
    summarize_openapi,
    summarize_real_platform,
    validate_script_against_safety,
    write_test_assets,
)


def test_summarize_openapi_extracts_operations():
    openapi = {
        "paths": {
            "/login": {
                "post": {
                    "summary": "Authenticate a user",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"required": ["username", "password"]}
                            }
                        }
                    },
                    "responses": {"200": {}, "401": {}, "423": {}},
                }
            }
        }
    }

    summary = summarize_openapi(openapi)

    assert "POST /login" in summary
    assert "required=username, password" in summary
    assert "responses=200, 401, 423" in summary


def test_find_regression_matches_prefers_overlapping_bugs():
    bugs = [
        {"id": "BUG-1", "title": "login lock accepts correct password"},
        {"id": "BUG-2", "title": "profile avatar upload fails"},
    ]

    matches = find_regression_matches("locked login should reject correct password", bugs)

    assert [bug["id"] for bug in matches] == ["BUG-1"]


def test_extract_python_code_strips_fence():
    output = "```python\nprint('ok')\n```"

    assert extract_python_code(output) == "print('ok')\n"


def test_generate_mock_server_code_registers_openapi_route():
    code = generate_mock_server_code(
        {
            "paths": {
                "/login": {
                    "post": {
                        "summary": "Authenticate a user",
                        "responses": {"200": {}, "401": {}},
                    }
                }
            }
        }
    )

    assert "FastAPI" in code
    assert '"/login"' in code
    assert '"POST"' in code
    assert '"status_code": 200' in code


def test_offline_generation_creates_contract_case_and_script():
    inputs = PlatformInputs(
        requirement="login lock",
        openapi={
            "paths": {
                "/login": {
                    "post": {
                        "summary": "Authenticate a user",
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "required": ["username", "password"],
                                        "properties": {
                                            "username": {"type": "string"},
                                            "password": {"type": "string"},
                                        }
                                    }
                                }
                            }
                        },
                        "responses": {"200": {}, "401": {}, "423": {}},
                    }
                }
            }
        },
        test_config={"base_url": "http://localhost:8000"},
        regression_matches=[{"id": "BUG-1", "title": "lock bypass"}],
        offline_mode=True,
    )

    cases = generate_offline_test_cases(inputs)
    review = generate_offline_review(cases, inputs)
    script = generate_offline_pytest_script(inputs)

    assert "POST /login" in cases[0]["title"]
    assert "rejects payload missing username" in cases[1]["title"]
    assert review["score"] == 90
    assert "test_openapi_contract_1" in script
    assert "test_openapi_required_field_1_1" in script
    assert "test_regression_guard_1" in script
    assert "client.post('/login'" in script
    assert "pytest.skip('BUG-1: lock bypass')" in script


def test_shopee_space_adapter_generates_real_platform_cases_and_script():
    platform_config = {
        "platform": "shopee_space",
        "ticket_url": "https://confluence.shopee.io/pages/viewpage.action?pageId=3181828038",
        "site_url": (
            "https://space.test.shopee.io/console/rdslivetest/livetest/"
            "database-details/5230937?current=1&pageSize=10&tab=logical&"
            "name=0724&env=live&activeTab=slow-query"
        ),
        "allowed_status_codes": [200, 301, 302, 401, 403],
        "expected": {
            "database_id": "5230937",
            "env": "live",
            "active_tab": "slow-query",
        },
        "ui": {
            "enabled": True,
            "storage_state_path": ".secrets/shopee_space_storage_state.json",
            "screenshot_path": "shopee_space_slow_query.png",
            "click_texts": ["Slow Query"],
            "wait_until_text_absent": ["Loading"],
        },
    }
    inputs = PlatformInputs(
        requirement="validate RDS slow query page",
        test_config={"safety": {"allow_methods": ["GET"], "block_paths": []}},
        platform_config=platform_config,
        platform_summary=summarize_real_platform(platform_config),
        offline_mode=True,
    )

    cases = generate_offline_test_cases(inputs)
    script = generate_offline_pytest_script(inputs)

    assert "database_id=5230937" in inputs.platform_summary
    assert "ui_adapter=enabled" in inputs.platform_summary
    assert any(case["category"] == "real_platform" for case in cases)
    assert any(case["category"] == "real_platform_ui" for case in cases)
    assert "test_shopee_space_url_shape" in script
    assert "test_authenticated_shopee_space_slow_query_ui" in script
    assert "playwright.sync_api" in script
    assert "SHOPEE_UI_EVIDENCE=" in script
    assert "page.screenshot" in script
    assert "click_texts" in script
    assert "remaining_loading_texts" in script
    assert "request_failures" in script
    validate_script_against_safety(script, inputs.test_config)


def test_shopee_dts_adapter_generates_spdb_cases_and_script():
    platform_config = {
        "platform": "shopee_dts",
        "ticket_key": "SAI-11542",
        "branch": "bugfix-support-spdb-issue",
        "image": (
            "harbor.shopeemobile.com/dts/dts-transfer:"
            "bugfix-support-spdb-issue-260507-35946db"
        ),
        "mrs": [
            "https://git.garena.com/shopee/platform/dts/-/merge_requests/553",
            "https://git.garena.com/shopee/platform/dts/-/merge_requests/724",
        ],
        "target_urls": {
            "qa": "https://space.test.shopee.io/console/rds/job_management/sg/test",
            "liveish": "https://space.shopee.io/dts/livetest/job_management/sg/live",
            "live": "https://space.shopee.io/console/rds/job_management/sg/live",
        },
        "migration_scope": [
            "compressed_column",
            "no_primary_key",
            "default_unix_timestamp",
            "ctas",
            "zero_datetime",
            "array_cast_functional_index",
        ],
        "ui": {
            "enabled": True,
            "storage_state_path": ".secrets/shopee_space_storage_state.json",
        },
        "e2e": {
            "enabled": True,
            "driver": "mysql",
            "consistency_mode": "row_count",
            "prepare_fixtures": False,
            "allow_database_writes": False,
        },
    }
    inputs = PlatformInputs(
        requirement="DTS supports SPDB migration",
        test_config={"safety": {"allow_methods": ["GET"], "block_paths": []}},
        platform_config=platform_config,
        platform_summary=summarize_real_platform(platform_config),
        offline_mode=True,
    )

    cases = generate_offline_test_cases(inputs)
    review = generate_offline_review(cases, inputs)
    script = generate_offline_pytest_script(inputs)

    assert "platform=shopee_dts" in inputs.platform_summary
    assert "ticket=SAI-11542" in inputs.platform_summary
    assert len(cases) >= 21
    assert any("Compressed column" in case["title"] for case in cases)
    assert any("CREATE TABLE AS SELECT" in case["title"] for case in cases)
    assert any("Zero datetime" in case["title"] for case in cases)
    assert any("Source-target row count" in case["title"] for case in cases)
    assert "DTS/SPDB" in review["coverage_summary"]
    assert "e2e_adapter=enabled" in inputs.platform_summary
    assert "test_shopee_dts_entry_urls_reachable_or_auth_protected" in script
    assert "test_shopee_dts_sql_fixtures_cover_ticket_syntax" in script
    assert "test_shopee_dts_source_target_consistency_or_handoff" in script
    assert "SHOPEE_DTS_UI_EVIDENCE=" in script
    assert "SHOPEE_DTS_E2E_EVIDENCE=" in script
    assert "default_unix_timestamp" in script
    assert "CREATE TABLE spdb_ctas_target AS SELECT" in script
    validate_script_against_safety(script, inputs.test_config)


def test_mock_server_code_rejects_missing_required_fields():
    code = generate_mock_server_code(
        {
            "paths": {
                "/login": {
                    "post": {
                        "summary": "Authenticate a user",
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"required": ["username", "password"]}
                                }
                            }
                        },
                        "responses": {"200": {}, "401": {}},
                    }
                }
            }
        }
    )

    assert '"required_fields": [' in code
    assert '"client_error_status_code": 401' in code
    assert "missing_required_fields" in code


def test_parse_junit_xml_returns_summary(tmp_path):
    junit_path = tmp_path / "runner_junit.xml"
    junit_path.write_text(
        '<testsuite tests="3" failures="1" errors="0" skipped="1" time="0.25" />',
        encoding="utf-8",
    )

    summary = parse_junit_xml(junit_path)

    assert summary == {
        "tests": 3,
        "failures": 1,
        "errors": 0,
        "skipped": 1,
        "time": 0.25,
        "passed": 1,
    }


def test_validate_script_against_safety_blocks_disallowed_path():
    with pytest.raises(AITestPlatformError, match="blocked path"):
        validate_script_against_safety(
            "client.post('/admin/users')",
            {"safety": {"allow_methods": ["POST"], "block_paths": ["/admin"]}},
        )


def test_validate_script_against_safety_blocks_disallowed_method():
    with pytest.raises(AITestPlatformError, match="disallowed HTTP methods"):
        validate_script_against_safety(
            "client.delete('/users/1')",
            {"safety": {"allow_methods": ["GET", "POST"], "block_paths": []}},
        )


def test_validate_script_against_safety_ignores_non_http_get_attribute():
    validate_script_against_safety(
        "def test_ok():\n    assert response.headers.get('content-type') == 'application/json'\n",
        {"safety": {"allow_methods": ["POST"], "block_paths": []}},
    )


def test_validate_script_against_safety_blocks_dangerous_import():
    with pytest.raises(AITestPlatformError, match="Disallowed import"):
        validate_script_against_safety(
            "import os\n\ndef test_bad():\n    assert True\n",
            {"safety": {"allow_methods": ["GET", "POST"], "block_paths": []}},
        )


def test_validate_script_against_safety_blocks_dangerous_call():
    with pytest.raises(AITestPlatformError, match="Disallowed call"):
        validate_script_against_safety(
            "def test_bad():\n    eval('1 + 1')\n",
            {"safety": {"allow_methods": ["GET", "POST"], "block_paths": []}},
        )


def test_validate_script_against_safety_rejects_invalid_python():
    with pytest.raises(AITestPlatformError, match="not valid Python"):
        validate_script_against_safety(
            "def test_bad(:\n    assert True\n",
            {"safety": {"allow_methods": ["GET", "POST"], "block_paths": []}},
        )


def test_run_pytest_skips_when_dry_run(tmp_path):
    script_path = tmp_path / "generated_test.py"
    script_path.write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    result = run_pytest_if_allowed(
        script_path,
        {"safety": {"dry_run": True}},
        execute_tests=True,
    )

    assert result.executed is False
    assert "dry_run" in result.skipped_reason


def test_run_pytest_executes_when_allowed(tmp_path):
    script_path = tmp_path / "generated_test.py"
    script_path.write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    result = run_pytest_if_allowed(
        script_path,
        {"safety": {"dry_run": False}, "timeouts": {"pytest_seconds": 30}},
        execute_tests=True,
    )

    assert result.executed is True
    assert result.exit_code == 0
    assert sys.executable


def test_platform_inputs_state_round_trip(tmp_path):
    inputs = PlatformInputs(requirement="login lock", output_dir=tmp_path, execute_tests=True)

    restored = platform_inputs_from_state(platform_inputs_to_state(inputs))

    assert restored.requirement == "login lock"
    assert restored.output_dir == tmp_path
    assert restored.execute_tests is True


def test_write_test_assets_creates_report(tmp_path):
    inputs = PlatformInputs(
        requirement="login lock",
        openapi_summary="POST /login",
        output_dir=tmp_path,
        regression_matches=[{"id": "BUG-1", "title": "login lock bypass"}],
    )

    paths = write_test_assets(
        output_dir=tmp_path,
        test_cases=[{"priority": "P0", "title": "lock account", "category": "negative"}],
        review_result={"score": 90, "coverage_summary": "good"},
        pytest_script="def test_ok():\n    assert True\n",
        runner_result=RunnerResult(
            executed=False,
            skipped_reason="dry run",
            stdout='SHOPEE_UI_EVIDENCE={"remaining_loading_texts":["Loading"]}',
        ),
        inputs=inputs,
    )

    assert paths["test_cases"].exists()
    report = paths["report"].read_text(encoding="utf-8")
    assert "BUG-1" in report
    assert "remaining_loading_texts" in report


def test_write_test_assets_can_create_chinese_report(tmp_path):
    inputs = PlatformInputs(
        requirement="DTS 支持 SPDB 迁移功能提测",
        output_dir=tmp_path,
        test_config={
            "report": {"language": "zh-CN"},
            "variables": {
                "spdb_source_dsn": "",
                "target_dsn": "",
                "migration_job_id": "",
            },
        },
        platform_summary="platform=shopee_dts | ticket=SAI-11542",
    )

    paths = write_test_assets(
        output_dir=tmp_path,
        test_cases=[
            {
                "priority": "P0",
                "title": "DTS SPDB release gate checkout",
                "category": "dts_release_gate",
                "expected_result": "All gates pass",
                "assertions": ["ticket_key=SAI-11542"],
            }
        ],
        review_result={"score": 85, "coverage_summary": "Generated DTS/SPDB cases"},
        pytest_script="def test_ok():\n    assert True\n",
        runner_result=RunnerResult(
            executed=True,
            skipped_reason="",
            exit_code=0,
            junit_summary={
                "tests": 1,
                "failures": 0,
                "errors": 0,
                "skipped": 0,
                "passed": 1,
            },
        ),
        inputs=inputs,
    )

    report = paths["report"].read_text(encoding="utf-8")
    assert "# AI 测试 Agent 报告" in report
    assert "测试范围与执行边界" in report
    assert "DTS SPDB 提测准入检查" in report
    assert "未直接执行：真实 DTS 任务创建" in report
