#!/usr/bin/env python3
"""Run the AI Test Agent platform path without starting the FastAPI service."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ai_test_platform import (  # noqa: E402
    RunnerResult,
    generate_mock_server_code,
    generate_offline_pytest_script,
    generate_offline_review,
    generate_offline_test_cases,
    load_platform_inputs,
    run_pytest_if_allowed,
    validate_script_against_safety,
    write_test_assets,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate AI Test Agent artifacts and optionally execute pytest locally."
    )
    parser.add_argument(
        "--requirements-path",
        default="examples/ai-test-agent/requirements.md",
        help="Markdown requirement file.",
    )
    parser.add_argument(
        "--openapi-path",
        default=None,
        help="OpenAPI JSON/YAML file.",
    )
    parser.add_argument(
        "--test-config-path",
        default="examples/ai-test-agent/test_config.json",
        help="Test config JSON/YAML file.",
    )
    parser.add_argument(
        "--historical-bugs-path",
        default=None,
        help="Historical bugs JSON/YAML file.",
    )
    parser.add_argument(
        "--platform-config-path",
        default="",
        help="Optional real-platform adapter config JSON/YAML file.",
    )
    parser.add_argument(
        "--output-dir",
        default=".agent_runs/offline-demo",
        help="Directory where generated artifacts are written.",
    )
    parser.add_argument(
        "--execute-tests",
        action="store_true",
        help="Allow pytest execution. Still blocked when safety.dry_run is true.",
    )
    parser.add_argument(
        "--use-mock-server",
        action="store_true",
        help="Start the generated FastAPI mock server while pytest runs.",
    )
    parser.add_argument(
        "--no-dry-run",
        action="store_true",
        help="Override test_config.safety.dry_run to false for local demo execution.",
    )
    return parser.parse_args()


def build_pytest_prefix(test_config: dict[str, Any]) -> str:
    base_url = test_config.get("base_url", "http://localhost:8000")
    timeout = test_config.get("timeouts", {}).get("request_seconds", 10)
    variables = test_config.get("variables", {})
    return "\n".join(
        [
            "import httpx",
            "import pytest",
            "",
            f"BASE_URL = {base_url!r}",
            f"REQUEST_TIMEOUT = {timeout!r}",
            f"TEST_VARS = {variables!r}",
        ]
    )


def main() -> int:
    args = parse_args()
    openapi_path = args.openapi_path
    if openapi_path is None:
        openapi_path = "" if args.platform_config_path else "examples/ai-test-agent/openapi.json"
    historical_bugs_path = args.historical_bugs_path
    if historical_bugs_path is None:
        historical_bugs_path = (
            "" if args.platform_config_path else "examples/ai-test-agent/historical_bugs.json"
        )
    configurable = {
        "requirements_path": args.requirements_path,
        "openapi_path": openapi_path,
        "test_config_path": args.test_config_path,
        "historical_bugs_path": historical_bugs_path,
        "platform_config_path": args.platform_config_path,
        "output_dir": args.output_dir,
        "execute_tests": args.execute_tests,
        "use_mock_server": args.use_mock_server,
        "offline_mode": True,
    }
    inputs = load_platform_inputs(configurable, fallback_requirement="")
    if args.no_dry_run:
        safety = inputs.test_config.setdefault("safety", {})
        if isinstance(safety, dict):
            safety["dry_run"] = False

    test_cases = generate_offline_test_cases(inputs)
    review_result = generate_offline_review(test_cases, inputs)
    pytest_script = (
        build_pytest_prefix(inputs.test_config)
        + "\n\n"
        + generate_offline_pytest_script(inputs)
    )
    validate_script_against_safety(pytest_script, inputs.test_config)

    output_dir = inputs.output_dir or REPO_ROOT / ".agent_runs" / "offline-demo"
    output_dir.mkdir(parents=True, exist_ok=True)
    script_path = output_dir / "generated_test.py"
    mock_server_path = output_dir / "mock_server.py"
    script_path.write_text(pytest_script, encoding="utf-8")
    if inputs.openapi:
        mock_server_path.write_text(generate_mock_server_code(inputs.openapi), encoding="utf-8")

    runner_result: RunnerResult = run_pytest_if_allowed(
        script_path,
        inputs.test_config,
        execute_tests=inputs.execute_tests,
        mock_server_path=mock_server_path if inputs.openapi else None,
        use_mock_server=inputs.use_mock_server,
    )
    asset_paths = write_test_assets(
        output_dir=output_dir,
        test_cases=test_cases,
        review_result=review_result,
        pytest_script=pytest_script,
        runner_result=runner_result,
        inputs=inputs,
    )

    summary = {
        "output_dir": str(output_dir),
        "executed": runner_result.executed,
        "exit_code": runner_result.exit_code,
        "junit_summary": runner_result.junit_summary,
        "report": str(asset_paths["report"]),
        "pytest_script": str(asset_paths["pytest_script"]),
    }
    if "mock_server" in asset_paths:
        summary["mock_server"] = str(asset_paths["mock_server"])
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return int(runner_result.exit_code or 0)


if __name__ == "__main__":
    raise SystemExit(main())
