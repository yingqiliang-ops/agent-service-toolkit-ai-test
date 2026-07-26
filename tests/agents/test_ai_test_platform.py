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
        runner_result=RunnerResult(executed=False, skipped_reason="dry run"),
        inputs=inputs,
    )

    assert paths["test_cases"].exists()
    assert "BUG-1" in paths["report"].read_text(encoding="utf-8")
