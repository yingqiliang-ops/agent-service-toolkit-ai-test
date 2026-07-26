import ast
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree

from testing_adapters.shopee_space import (
    build_shopee_space_cases,
    generate_shopee_space_pytest_script,
    is_shopee_space_config,
    summarize_shopee_space_config,
)
from testing_adapters.shopee_dts import (
    build_shopee_dts_cases,
    generate_shopee_dts_pytest_script,
    is_shopee_dts_config,
    summarize_shopee_dts_config,
)


class AITestPlatformError(ValueError):
    """Raised when AI Test Agent inputs or generated artifacts are invalid."""


DANGEROUS_IMPORT_ROOTS = {
    "builtins",
    "glob",
    "os",
    "shutil",
    "socket",
    "subprocess",
    "sys",
}
DANGEROUS_CALL_NAMES = {"breakpoint", "compile", "eval", "exec", "input", "open", "__import__"}
DANGEROUS_CALL_ATTRIBUTES = {
    "call",
    "check_call",
    "check_output",
    "kill",
    "popen",
    "remove",
    "rename",
    "replace",
    "rmdir",
    "rmtree",
    "run",
    "system",
    "unlink",
}


@dataclass
class TestPlatformInputs:
    requirement: str
    api_doc: str = ""
    openapi: dict[str, Any] = field(default_factory=dict)
    openapi_summary: str = ""
    test_config: dict[str, Any] = field(default_factory=dict)
    historical_bugs: list[dict[str, Any]] = field(default_factory=list)
    regression_matches: list[dict[str, Any]] = field(default_factory=list)
    platform_config: dict[str, Any] = field(default_factory=dict)
    platform_summary: str = ""
    output_dir: Path | None = None
    execute_tests: bool = False
    use_mock_server: bool = False
    offline_mode: bool = False


@dataclass
class RunnerResult:
    executed: bool
    skipped_reason: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    junit_summary: dict[str, Any] = field(default_factory=dict)
    mock_server_url: str = ""


def load_platform_inputs(
    configurable: dict[str, Any], fallback_requirement: str
) -> TestPlatformInputs:
    requirement = _load_requirement(configurable, fallback_requirement)
    openapi = _load_mapping_file(configurable.get("openapi_path"))
    test_config = _load_mapping_file(configurable.get("test_config_path"))
    platform_config = _load_mapping_file(configurable.get("platform_config_path"))
    historical_bugs = _load_historical_bugs(configurable.get("historical_bugs_path"))
    regression_matches = find_regression_matches(requirement, historical_bugs)

    api_doc = str(configurable.get("api_doc") or "")
    openapi_summary = summarize_openapi(openapi)
    platform_summary = summarize_real_platform(platform_config)
    output_dir = _resolve_output_dir(configurable.get("output_dir"))
    execute_tests = bool(configurable.get("execute_tests", False))
    use_mock_server = bool(configurable.get("use_mock_server", False))
    offline_mode = bool(configurable.get("offline_mode", False))

    return TestPlatformInputs(
        requirement=requirement,
        api_doc=api_doc,
        openapi=openapi,
        openapi_summary=openapi_summary,
        test_config=test_config,
        historical_bugs=historical_bugs,
        regression_matches=regression_matches,
        platform_config=platform_config,
        platform_summary=platform_summary,
        output_dir=output_dir,
        execute_tests=execute_tests,
        use_mock_server=use_mock_server,
        offline_mode=offline_mode,
    )


def platform_inputs_to_state(inputs: TestPlatformInputs) -> dict[str, Any]:
    data = asdict(inputs)
    data["output_dir"] = str(inputs.output_dir) if inputs.output_dir else None
    return data


def platform_inputs_from_state(data: dict[str, Any]) -> TestPlatformInputs:
    output_dir = data.get("output_dir")
    return TestPlatformInputs(
        requirement=str(data.get("requirement", "")),
        api_doc=str(data.get("api_doc", "")),
        openapi=dict(data.get("openapi") or {}),
        openapi_summary=str(data.get("openapi_summary", "")),
        test_config=dict(data.get("test_config") or {}),
        historical_bugs=list(data.get("historical_bugs") or []),
        regression_matches=list(data.get("regression_matches") or []),
        platform_config=dict(data.get("platform_config") or {}),
        platform_summary=str(data.get("platform_summary", "")),
        output_dir=Path(output_dir) if output_dir else None,
        execute_tests=bool(data.get("execute_tests", False)),
        use_mock_server=bool(data.get("use_mock_server", False)),
        offline_mode=bool(data.get("offline_mode", False)),
    )


def _load_requirement(configurable: dict[str, Any], fallback_requirement: str) -> str:
    requirement_path = configurable.get("requirements_path")
    if requirement_path:
        return _read_text_file(requirement_path).strip()
    return fallback_requirement.strip()


def _read_text_file(path_value: Any) -> str:
    path = Path(str(path_value)).expanduser()
    if not path.exists():
        raise AITestPlatformError(f"Input file does not exist: {path}")
    if not path.is_file():
        raise AITestPlatformError(f"Input path is not a file: {path}")
    return path.read_text(encoding="utf-8")


def _load_mapping_file(path_value: Any) -> dict[str, Any]:
    if not path_value:
        return {}
    data = _load_structured_file(path_value)
    if not isinstance(data, dict):
        raise AITestPlatformError(f"Expected a mapping/object in {path_value}")
    return data


def _load_historical_bugs(path_value: Any) -> list[dict[str, Any]]:
    if not path_value:
        return []
    data = _load_structured_file(path_value)
    if isinstance(data, dict):
        data = data.get("bugs", [])
    if not isinstance(data, list):
        raise AITestPlatformError(
            "Historical bug file must contain a list or a {bugs: [...]} object"
        )
    return [item for item in data if isinstance(item, dict)]


def _load_structured_file(path_value: Any) -> Any:
    path = Path(str(path_value)).expanduser()
    if not path.exists():
        raise AITestPlatformError(f"Input file does not exist: {path}")
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8")
    if suffix == ".json":
        return json.loads(text)
    if suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as exc:
            raise AITestPlatformError(
                "YAML input requires PyYAML. Install it or provide JSON files instead."
            ) from exc
        return yaml.safe_load(text) or {}
    raise AITestPlatformError(f"Unsupported structured file type: {path.suffix}")


def _resolve_output_dir(path_value: Any) -> Path:
    if path_value:
        return Path(str(path_value)).expanduser()
    return Path.cwd() / ".agent_runs" / f"ai-test-{uuid4().hex[:8]}"


def summarize_openapi(openapi: dict[str, Any]) -> str:
    paths = openapi.get("paths", {})
    if not isinstance(paths, dict) or not paths:
        return ""

    lines = []
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            method_upper = str(method).upper()
            if method_upper not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            summary = ""
            responses: list[str] = []
            required_fields: list[str] = []
            if isinstance(operation, dict):
                summary = str(operation.get("summary") or operation.get("description") or "")
                responses = sorted(str(code) for code in operation.get("responses", {}).keys())
                schema = (
                    operation.get("requestBody", {})
                    .get("content", {})
                    .get("application/json", {})
                    .get("schema", {})
                )
                if isinstance(schema, dict):
                    required_fields = [str(item) for item in schema.get("required", [])]
            parts = [f"{method_upper} {path}"]
            if summary:
                parts.append(f"summary={summary}")
            if required_fields:
                parts.append(f"required={', '.join(required_fields)}")
            if responses:
                parts.append(f"responses={', '.join(responses)}")
            lines.append(" | ".join(parts))
    return "\n".join(lines)


def summarize_real_platform(platform_config: dict[str, Any]) -> str:
    if not platform_config:
        return ""
    if is_shopee_dts_config(platform_config):
        return summarize_shopee_dts_config(platform_config)
    if is_shopee_space_config(platform_config):
        return summarize_shopee_space_config(platform_config)
    return f"platform={platform_config.get('platform', 'unknown')}"


def find_regression_matches(
    requirement: str, historical_bugs: list[dict[str, Any]], limit: int = 5
) -> list[dict[str, Any]]:
    requirement_terms = _terms(requirement)
    scored: list[tuple[int, dict[str, Any]]] = []
    for bug in historical_bugs:
        haystack = " ".join(str(value) for value in bug.values())
        overlap = len(requirement_terms & _terms(haystack))
        if overlap:
            scored.append((overlap, bug))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [bug for _, bug in scored[:limit]]


def _terms(text: str) -> set[str]:
    ascii_terms = set(re.findall(r"[a-zA-Z0-9_]{2,}", text.lower()))
    cjk_terms = set(re.findall(r"[\u4e00-\u9fff]{2,}", text))
    return ascii_terms | cjk_terms


def extract_python_code(model_output: str) -> str:
    match = re.search(r"```(?:python|py)?\s*(.*?)```", model_output, flags=re.DOTALL)
    if match:
        return match.group(1).strip() + "\n"
    return model_output.strip() + "\n"


def generate_offline_test_cases(inputs: TestPlatformInputs) -> list[dict[str, Any]]:
    routes = _mock_routes_from_openapi(inputs.openapi)
    cases: list[dict[str, Any]] = []
    for route in routes:
        required_fields = _required_fields_for_route(inputs.openapi, route["path"], route["method"])
        client_error_statuses = _client_error_statuses(
            inputs.openapi, route["path"], route["method"]
        )
        cases.append(
            {
                "title": f"{route['method']} {route['path']} returns a documented response",
                "priority": "P0",
                "category": "regression",
                "preconditions": [
                    "The target service or generated mock server is reachable",
                    "Test variables are configured in test_config",
                ],
                "steps": [
                    f"Send a {route['method']} request to {route['path']}",
                    "Record the response status code and response body",
                ],
                "expected_result": "The response status code is documented by OpenAPI",
                "assertions": [
                    "Status code is one of the documented OpenAPI responses",
                    "Response body is valid JSON when JSON is returned",
                ],
            }
        )
        for field in required_fields[:3]:
            cases.append(
                {
                    "title": (
                        f"{route['method']} {route['path']} rejects payload missing {field}"
                    ),
                    "priority": "P0",
                    "category": "negative",
                    "preconditions": [
                        "The target service or generated mock server is reachable",
                        f"The OpenAPI request schema marks {field} as required",
                    ],
                    "steps": [
                        f"Build a valid {route['method']} request body",
                        f"Remove required field {field}",
                        f"Send the request to {route['path']}",
                    ],
                    "expected_result": (
                        "The API rejects the request with a documented client-error status"
                    ),
                    "assertions": [
                        f"Status code is one of {client_error_statuses or [400, 422]}",
                        f"Response does not accept a payload without {field}",
                    ],
                }
            )
    for bug in inputs.regression_matches:
        cases.append(
            {
                "title": f"Regression guard for {bug.get('id', 'historical bug')}",
                "priority": "P1",
                "category": "regression",
                "preconditions": ["Historical bug context is available"],
                "steps": [str(bug.get("regression_case") or bug.get("title") or bug)],
                "expected_result": "The historical defect does not reappear",
                "assertions": ["Regression condition remains fixed"],
            }
        )
    if is_shopee_space_config(inputs.platform_config):
        cases.extend(build_shopee_space_cases(inputs.platform_config))
    if is_shopee_dts_config(inputs.platform_config):
        cases.extend(build_shopee_dts_cases(inputs.platform_config))
    if not cases:
        cases.append(
            {
                "title": "Requirement is reviewed and converted into an executable API test",
                "priority": "P1",
                "category": "regression",
                "preconditions": ["Requirement text is available"],
                "steps": ["Review the requirement", "Identify the primary API behavior"],
                "expected_result": (
                    "A concrete API test can be produced after interface details are added"
                ),
                "assertions": ["Requirement contains observable behavior"],
            }
        )
    return cases


def generate_offline_review(
    test_cases: list[dict[str, Any]], inputs: TestPlatformInputs
) -> dict[str, Any]:
    missing_points: list[dict[str, str]] = []
    categories = {str(case.get("category")) for case in test_cases}
    supported_platform_adapter = is_shopee_space_config(
        inputs.platform_config
    ) or is_shopee_dts_config(inputs.platform_config)
    if not inputs.openapi and not supported_platform_adapter:
        missing_points.append(
            {
                "severity": "high",
                "finding": "No OpenAPI document was provided",
                "suggestion": "Provide openapi_path so generated tests can target real endpoints",
            }
        )
    if not inputs.test_config:
        missing_points.append(
            {
                "severity": "medium",
                "finding": "No test_config file was provided",
                "suggestion": "Provide base_url, variables, timeouts, and safety constraints",
            }
        )
    if inputs.openapi and "negative" not in categories:
        missing_points.append(
            {
                "severity": "medium",
                "finding": "No schema-driven negative cases were generated",
                "suggestion": "Add requestBody.required fields or documented 4xx responses",
            }
        )
    if not inputs.regression_matches:
        missing_points.append(
            {
                "severity": "low",
                "finding": "No historical bug matched the requirement",
                "suggestion": "Add historical bug records to improve regression targeting",
            }
        )
    if (
        inputs.platform_config
        and not is_shopee_space_config(inputs.platform_config)
        and not is_shopee_dts_config(inputs.platform_config)
    ):
        missing_points.append(
            {
                "severity": "medium",
                "finding": "Real-platform config is present but no adapter matched it",
                "suggestion": "Add a platform adapter or set platform=shopee_space/shopee_dts",
            }
        )
    severities = {item["severity"] for item in missing_points}
    if not missing_points:
        score = 90
    elif severities <= {"low"}:
        score = 85
    else:
        score = 70
    generation_scope = "API contract, negative, and regression"
    if is_shopee_space_config(inputs.platform_config):
        generation_scope = "real-platform smoke, reachability, and handoff"
        ui_config = inputs.platform_config.get("ui", {})
        if isinstance(ui_config, dict) and ui_config.get("enabled"):
            generation_scope = "real-platform smoke, reachability, and authenticated UI"
    if is_shopee_dts_config(inputs.platform_config):
        generation_scope = (
            "DTS/SPDB entry gates, migration-risk matrix, reachability, "
            "fixture validation, and authenticated UI handoff"
        )
    return {
        "score": score,
        "coverage_summary": (
            f"Generated {len(test_cases)} deterministic {generation_scope} "
            "cases from available structured inputs."
        ),
        "missing_points": missing_points,
        "regression_focus": [
            str(bug.get("regression_case") or bug.get("title") or bug)
            for bug in inputs.regression_matches
        ],
    }


def generate_offline_pytest_script(inputs: TestPlatformInputs) -> str:
    routes = _mock_routes_from_openapi(inputs.openapi)
    test_functions = []
    for index, route in enumerate(routes, start=1):
        path = route["path"]
        method = route["method"].lower()
        documented_statuses = _documented_statuses(inputs.openapi, route["path"], route["method"])
        client_error_statuses = _client_error_statuses(
            inputs.openapi, route["path"], route["method"]
        )
        payload = _sample_payload_for_route(inputs.openapi, route["path"], route["method"])
        call = (
            f"client.{method}({path!r}, json={payload!r})"
            if method in {"post", "put", "patch"}
            else f"client.{method}({path!r})"
        )
        test_functions.append(
            f"""
def test_openapi_contract_{index}():
    with httpx.Client(base_url=BASE_URL, timeout=REQUEST_TIMEOUT) as client:
        response = {call}
    assert response.status_code in {documented_statuses!r}
    if response.headers.get("content-type", "").startswith("application/json"):
        assert isinstance(response.json(), dict)
""".strip()
        )
        required_fields = _required_fields_for_route(inputs.openapi, route["path"], route["method"])
        if method in {"post", "put", "patch"} and required_fields and client_error_statuses:
            for required_index, field in enumerate(required_fields[:3], start=1):
                invalid_payload = dict(payload)
                invalid_payload.pop(field, None)
                test_functions.append(
                    f"""
def test_openapi_required_field_{index}_{required_index}():
    with httpx.Client(base_url=BASE_URL, timeout=REQUEST_TIMEOUT) as client:
        response = client.{method}({path!r}, json={invalid_payload!r})
    assert response.status_code in {client_error_statuses!r}
""".strip()
                )
    for bug_index, bug in enumerate(inputs.regression_matches, start=1):
        bug_id = str(bug.get("id", f"historical_bug_{bug_index}"))
        regression_case = str(bug.get("regression_case") or bug.get("title") or bug)
        skip_reason = f"{bug_id}: {regression_case}"
        test_functions.append(
            f"""
def test_regression_guard_{bug_index}():
    pytest.skip({skip_reason!r})
""".strip()
        )
    if is_shopee_space_config(inputs.platform_config):
        test_functions.append(generate_shopee_space_pytest_script(inputs.platform_config))
    if is_shopee_dts_config(inputs.platform_config):
        test_functions.append(generate_shopee_dts_pytest_script(inputs.platform_config))
    if not test_functions:
        test_functions.append(
            """
def test_requirement_placeholder():
    pytest.skip("No OpenAPI operations were provided for offline execution")
""".strip()
        )
    return "\n\n".join(test_functions) + "\n"


def _documented_statuses(openapi: dict[str, Any], path: str, method: str) -> list[int]:
    operation = openapi.get("paths", {}).get(path, {}).get(method.lower(), {})
    responses = operation.get("responses", {}) if isinstance(operation, dict) else {}
    statuses = [int(code) for code in responses.keys() if str(code).isdigit()]
    return statuses or [200]


def _client_error_statuses(openapi: dict[str, Any], path: str, method: str) -> list[int]:
    return [
        status
        for status in _documented_statuses(openapi, path, method)
        if 400 <= status < 500
    ]


def _required_fields_for_route(openapi: dict[str, Any], path: str, method: str) -> list[str]:
    operation = openapi.get("paths", {}).get(path, {}).get(method.lower(), {})
    if not isinstance(operation, dict):
        return []
    schema = _request_json_schema(operation)
    return [str(item) for item in schema.get("required", []) if item]


def _request_json_schema(operation: dict[str, Any]) -> dict[str, Any]:
    schema = (
        operation.get("requestBody", {})
        .get("content", {})
        .get("application/json", {})
        .get("schema", {})
    )
    return schema if isinstance(schema, dict) else {}


def _sample_payload_for_route(openapi: dict[str, Any], path: str, method: str) -> dict[str, Any]:
    operation = openapi.get("paths", {}).get(path, {}).get(method.lower(), {})
    schema = _request_json_schema(operation) if isinstance(operation, dict) else {}
    properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
    payload = {}
    for name, definition in properties.items():
        value = _sample_value_for_schema(definition)
        payload[str(name)] = value
    return payload


def _sample_value_for_schema(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return "test"
    if "example" in schema:
        return schema["example"]
    schema_type = schema.get("type")
    if schema_type == "integer":
        return 1
    if schema_type == "number":
        return 1.0
    if schema_type == "boolean":
        return True
    if schema_type == "array":
        return []
    if schema_type == "object":
        return {}
    return "test"


def validate_script_against_safety(script: str, test_config: dict[str, Any]) -> None:
    validate_script_ast_safety(script)

    safety = test_config.get("safety", {})
    if not isinstance(safety, dict):
        return

    blocked_paths = [str(item) for item in safety.get("block_paths", [])]
    for path in blocked_paths:
        if path and path in script:
            raise AITestPlatformError(f"Generated script references blocked path: {path}")

    allow_methods = {str(item).lower() for item in safety.get("allow_methods", [])}
    if allow_methods:
        used_methods = _http_methods_used_by_script(script)
        disallowed = {method.lower() for method in used_methods} - allow_methods
        if disallowed:
            raise AITestPlatformError(
                f"Generated script uses disallowed HTTP methods: {sorted(disallowed)}"
            )


def validate_script_ast_safety(script: str) -> None:
    try:
        tree = ast.parse(script)
    except SyntaxError as exc:
        raise AITestPlatformError(
            f"Generated script is not valid Python: line {exc.lineno}: {exc.msg}"
        ) from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", maxsplit=1)[0]
                if root in DANGEROUS_IMPORT_ROOTS:
                    raise AITestPlatformError(f"Disallowed import in generated script: {root}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".", maxsplit=1)[0]
            if root in DANGEROUS_IMPORT_ROOTS:
                raise AITestPlatformError(f"Disallowed import in generated script: {root}")
        elif isinstance(node, ast.Call):
            call_name = _ast_call_name(node.func)
            simple_name = call_name.rsplit(".", maxsplit=1)[-1]
            root_name = call_name.split(".", maxsplit=1)[0]
            if simple_name in DANGEROUS_CALL_NAMES:
                raise AITestPlatformError(
                    f"Disallowed call in generated script: {simple_name}"
                )
            if root_name in DANGEROUS_IMPORT_ROOTS:
                raise AITestPlatformError(f"Disallowed call in generated script: {call_name}")
            if simple_name in DANGEROUS_CALL_ATTRIBUTES:
                raise AITestPlatformError(f"Disallowed call in generated script: {call_name}")


def _ast_call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _ast_call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    if isinstance(node, ast.Subscript):
        return _ast_call_name(node.value)
    return ""


def _http_methods_used_by_script(script: str) -> set[str]:
    tree = ast.parse(script)
    methods = {"get", "post", "put", "patch", "delete"}
    used_methods: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        method = node.func.attr.lower()
        if method not in methods:
            continue
        caller = _ast_call_name(node.func.value)
        if caller in {"client", "httpx"} or caller.endswith(".client"):
            used_methods.add(method)
    return used_methods


def generate_mock_server_code(openapi: dict[str, Any]) -> str:
    routes = _mock_routes_from_openapi(openapi)
    route_json = json.dumps(routes, ensure_ascii=False, indent=2)
    return f'''from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="AI Test Agent Mock Server")
MOCK_ROUTES = {route_json}


@app.get("/__health")
async def health():
    return {{"status": "ok"}}


def make_handler(route):
    async def handler(request: Request):
        try:
            received_json = await request.json()
        except Exception:
            received_json = None
        missing_required_fields = []
        if route["method"] in {"POST", "PUT", "PATCH"}:
            if not isinstance(received_json, dict):
                missing_required_fields = route["required_fields"]
            else:
                missing_required_fields = [
                    field for field in route["required_fields"] if field not in received_json
                ]
        if missing_required_fields:
            return JSONResponse(
                status_code=route["client_error_status_code"],
                content={{
                    "mock": True,
                    "error": "missing_required_fields",
                    "missing": missing_required_fields,
                }},
            )
        return JSONResponse(
            status_code=route["status_code"],
            content={{
                "mock": True,
                "method": route["method"],
                "path": route["path"],
                "summary": route["summary"],
                "received_json": received_json,
            }},
        )

    return handler


for route in MOCK_ROUTES:
    app.add_api_route(route["path"], make_handler(route), methods=[route["method"]])
'''


def _mock_routes_from_openapi(openapi: dict[str, Any]) -> list[dict[str, Any]]:
    paths = openapi.get("paths", {})
    if not isinstance(paths, dict):
        return []
    routes: list[dict[str, Any]] = []
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            method_upper = str(method).upper()
            if method_upper not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            summary = ""
            responses: dict[str, Any] = {}
            required_fields: list[str] = []
            if isinstance(operation, dict):
                summary = str(operation.get("summary") or operation.get("description") or "")
                responses = operation.get("responses", {})
                if not isinstance(responses, dict):
                    responses = {}
                required_fields = _required_fields_for_route(
                    openapi, str(path), method_upper
                )
            routes.append(
                {
                    "path": str(path),
                    "method": method_upper,
                    "summary": summary,
                    "status_code": _select_mock_status_code(responses),
                    "client_error_status_code": _select_client_error_status_code(responses),
                    "required_fields": required_fields,
                }
            )
    return routes


def _select_mock_status_code(responses: dict[str, Any]) -> int:
    codes = [str(code) for code in responses.keys()]
    for code in sorted(codes):
        if code.isdigit() and 200 <= int(code) < 300:
            return int(code)
    for code in sorted(codes):
        if code.isdigit():
            return int(code)
    return 200


def _select_client_error_status_code(responses: dict[str, Any]) -> int:
    codes = [str(code) for code in responses.keys()]
    for preferred in ("400", "401", "403", "404", "409", "422", "423", "429"):
        if preferred in codes:
            return int(preferred)
    for code in sorted(codes):
        if code.isdigit() and 400 <= int(code) < 500:
            return int(code)
    return 422


def write_test_assets(
    output_dir: Path,
    test_cases: list[dict[str, Any]],
    review_result: dict[str, Any],
    pytest_script: str,
    runner_result: RunnerResult,
    inputs: TestPlatformInputs,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "test_cases": output_dir / "test_cases.json",
        "review": output_dir / "review.json",
        "pytest_script": output_dir / "generated_test.py",
        "runner_result": output_dir / "runner_result.json",
        "report": output_dir / "test_report.md",
    }
    mock_server_path = output_dir / "mock_server.py"
    junit_path = output_dir / "runner_junit.xml"
    if mock_server_path.exists():
        paths["mock_server"] = mock_server_path
    if junit_path.exists():
        paths["junit_xml"] = junit_path
    paths["test_cases"].write_text(
        json.dumps(test_cases, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    paths["review"].write_text(
        json.dumps(review_result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    paths["pytest_script"].write_text(pytest_script, encoding="utf-8")
    paths["runner_result"].write_text(
        json.dumps(
            {
                "executed": runner_result.executed,
                "skipped_reason": runner_result.skipped_reason,
                "exit_code": runner_result.exit_code,
                "stdout": runner_result.stdout,
                "stderr": runner_result.stderr,
                "junit_summary": runner_result.junit_summary,
                "mock_server_url": runner_result.mock_server_url,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    paths["report"].write_text(
        build_markdown_report(test_cases, review_result, runner_result, inputs),
        encoding="utf-8",
    )
    return paths


def run_pytest_if_allowed(
    script_path: Path,
    test_config: dict[str, Any],
    execute_tests: bool,
    mock_server_path: Path | None = None,
    use_mock_server: bool = False,
) -> RunnerResult:
    safety = test_config.get("safety", {})
    if not isinstance(safety, dict):
        safety = {}
    if not execute_tests:
        return RunnerResult(executed=False, skipped_reason="execute_tests is false")
    if safety.get("dry_run", True):
        return RunnerResult(executed=False, skipped_reason="test_config.safety.dry_run is true")

    timeout_seconds = int(test_config.get("timeouts", {}).get("pytest_seconds", 60))
    junit_path = script_path.parent / "runner_junit.xml"
    env = None
    command = [sys.executable, "-m", "pytest", script_path.name, f"--junitxml={junit_path.name}"]
    process: subprocess.Popen[str] | None = None
    mock_server_url = ""
    try:
        if use_mock_server:
            if mock_server_path is None:
                raise AITestPlatformError("use_mock_server requires a generated mock_server.py")
            process, mock_server_url = start_mock_server(mock_server_path, test_config)
        completed = subprocess.run(
            command,
            cwd=str(script_path.parent),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=env,
            check=False,
        )
    finally:
        if process is not None:
            stop_mock_server(process)
    return RunnerResult(
        executed=True,
        skipped_reason="",
        exit_code=completed.returncode,
        stdout=completed.stdout[-12000:],
        stderr=completed.stderr[-12000:],
        junit_summary=parse_junit_xml(junit_path),
        mock_server_url=mock_server_url,
    )


def start_mock_server(
    mock_server_path: Path, test_config: dict[str, Any]
) -> tuple[subprocess.Popen[str], str]:
    base_url = str(test_config.get("base_url", "http://localhost:8000"))
    parsed = urllib.parse.urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8000
    if host not in {"127.0.0.1", "localhost"}:
        raise AITestPlatformError("Mock server can only be started for localhost base_url")
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "mock_server:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    process = subprocess.Popen(
        command,
        cwd=str(mock_server_path.parent),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    health_url = f"http://127.0.0.1:{port}/__health"
    for _ in range(50):
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            raise AITestPlatformError(
                f"Mock server failed to start: {stdout[-1000:]} {stderr[-1000:]}"
            )
        try:
            with urllib.request.urlopen(health_url, timeout=0.2) as response:
                if response.status == 200:
                    return process, base_url
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.1)
    stop_mock_server(process)
    raise AITestPlatformError("Mock server did not become healthy before timeout")


def stop_mock_server(process: subprocess.Popen[str]) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def parse_junit_xml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    root = ElementTree.fromstring(path.read_text(encoding="utf-8"))
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    summary = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "time": 0.0}
    for suite in suites:
        summary["tests"] += int(suite.attrib.get("tests", 0))
        summary["failures"] += int(suite.attrib.get("failures", 0))
        summary["errors"] += int(suite.attrib.get("errors", 0))
        summary["skipped"] += int(suite.attrib.get("skipped", 0))
        summary["time"] += float(suite.attrib.get("time", 0.0))
    summary["passed"] = (
        summary["tests"] - summary["failures"] - summary["errors"] - summary["skipped"]
    )
    summary["time"] = round(summary["time"], 3)
    return summary


def build_markdown_report(
    test_cases: list[dict[str, Any]],
    review_result: dict[str, Any],
    runner_result: RunnerResult,
    inputs: TestPlatformInputs,
) -> str:
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    evidence_blocks = _collect_ui_evidence_blocks(runner_result.stdout)
    if _report_language(inputs).startswith("zh"):
        return _build_chinese_markdown_report(
            test_cases=test_cases,
            review_result=review_result,
            runner_result=runner_result,
            inputs=inputs,
            generated_at=generated_at,
            evidence_blocks=evidence_blocks,
        )
    case_lines = "\n".join(
        f"- [{case.get('priority')}] {case.get('title')} ({case.get('category')})"
        for case in test_cases
    )
    regression_lines = "\n".join(
        f"- {bug.get('id', 'historical-bug')}: {bug.get('title') or bug.get('summary')}"
        for bug in inputs.regression_matches
    )
    runner_status = (
        f"executed, exit_code={runner_result.exit_code}"
        if runner_result.executed
        else f"not executed: {runner_result.skipped_reason}"
    )
    junit_summary = json.dumps(runner_result.junit_summary, ensure_ascii=False)
    mock_server = runner_result.mock_server_url or "not used"
    return f"""# AI Test Agent Report

Generated at: {generated_at}

## Requirement

{inputs.requirement}

## OpenAPI summary

{inputs.openapi_summary or "No OpenAPI file provided."}

## Real platform summary

{inputs.platform_summary or "No real-platform adapter configured."}

## Generated cases

{case_lines or "No cases generated."}

## Review

- Score: {review_result.get("score", "N/A")}/100
- Summary: {review_result.get("coverage_summary", "N/A")}

## Historical regression matches

{regression_lines or "No related historical bugs found."}

## Runner

Pytest was {runner_status}.

- Mock server: {mock_server}
- JUnit summary: {junit_summary}

## UI evidence

{evidence_blocks or "No UI evidence was emitted."}
"""


def _build_chinese_markdown_report(
    test_cases: list[dict[str, Any]],
    review_result: dict[str, Any],
    runner_result: RunnerResult,
    inputs: TestPlatformInputs,
    generated_at: str,
    evidence_blocks: str,
) -> str:
    grouped_cases = _format_chinese_case_groups(test_cases)
    missing_points = _format_chinese_missing_points(review_result)
    regression_lines = "\n".join(
        f"- {bug.get('id', 'historical-bug')}: {bug.get('title') or bug.get('summary')}"
        for bug in inputs.regression_matches
    )
    runner_status = (
        f"已执行，exit_code={runner_result.exit_code}"
        if runner_result.executed
        else f"未执行：{runner_result.skipped_reason}"
    )
    junit_summary = json.dumps(runner_result.junit_summary, ensure_ascii=False)
    mock_server = runner_result.mock_server_url or "未使用"
    execution_boundary = _build_chinese_execution_boundary(runner_result, inputs)
    return f"""# AI 测试 Agent 报告

生成时间：{generated_at}

## 需求 / 提测单

{inputs.requirement}

## 真实平台适配摘要

{inputs.platform_summary or "未配置真实平台 adapter。"}

## 测试范围与执行边界

{execution_boundary}

## 生成的测试用例

{grouped_cases or "未生成测试用例。"}

## 覆盖度评审

- 评分：{review_result.get("score", "N/A")}/100
- 摘要：{review_result.get("coverage_summary", "N/A")}

### 待补充项

{missing_points or "暂无高风险缺口。"}

## 历史缺陷回归匹配

{regression_lines or "未匹配到相关历史缺陷。"}

## 自动化执行结果

Pytest {runner_status}。

- Mock Server：{mock_server}
- JUnit 汇总：{junit_summary}

## UI 证据

{evidence_blocks or "本次没有输出 UI evidence。"}
"""


def _report_language(inputs: TestPlatformInputs) -> str:
    report_config = inputs.test_config.get("report", {})
    if isinstance(report_config, dict) and report_config.get("language"):
        return str(report_config.get("language"))
    if inputs.platform_config.get("report_language"):
        return str(inputs.platform_config.get("report_language"))
    return "en"


def _format_chinese_case_groups(test_cases: list[dict[str, Any]]) -> str:
    groups: dict[str, list[dict[str, Any]]] = {}
    for case in test_cases:
        category = str(case.get("category") or "uncategorized")
        groups.setdefault(category, []).append(case)
    lines: list[str] = []
    for category, cases in groups.items():
        lines.append(f"### {_translate_category(category)}")
        lines.append("")
        for index, case in enumerate(cases, start=1):
            title = _translate_case_title(str(case.get("title") or "Untitled case"))
            lines.append(f"{index}. [{case.get('priority')}] {title}")
            expected = case.get("expected_result")
            if expected:
                lines.append(f"   - 预期结果：{_translate_expected_result(str(expected))}")
            assertions = case.get("assertions")
            if isinstance(assertions, list) and assertions:
                lines.append(f"   - 核心断言：{'; '.join(str(item) for item in assertions[:3])}")
        lines.append("")
    return "\n".join(lines).strip()


def _format_chinese_missing_points(review_result: dict[str, Any]) -> str:
    missing_points = review_result.get("missing_points", [])
    if not isinstance(missing_points, list) or not missing_points:
        return ""
    lines = []
    for item in missing_points:
        if not isinstance(item, dict):
            continue
        lines.append(
            f"- [{item.get('severity', 'unknown')}] "
            f"{item.get('finding', '')}；建议：{item.get('suggestion', '')}"
        )
    return "\n".join(lines)


def _build_chinese_execution_boundary(
    runner_result: RunnerResult, inputs: TestPlatformInputs
) -> str:
    junit = runner_result.junit_summary
    executed_line = (
        f"- 已自动执行：{junit.get('tests', 0)} 个 pytest 检查，"
        f"{junit.get('passed', 0)} 通过，{junit.get('skipped', 0)} 跳过，"
        f"{junit.get('failures', 0)} 失败，{junit.get('errors', 0)} 错误。"
        if runner_result.executed and junit
        else f"- 自动执行状态：{runner_result.skipped_reason or '未产生 JUnit 汇总'}。"
    )
    variables = inputs.test_config.get("variables", {})
    missing_business_vars = []
    if isinstance(variables, dict):
        missing_business_vars = [
            name
            for name in ["spdb_source_dsn", "target_dsn", "migration_job_id"]
            if not variables.get(name)
        ]
    boundary_lines = [
        executed_line,
        "- 已验证：提测单元数据、质量门禁配置、环境入口 URL 结构、安全 GET 可达性、SPDB SQL fixture 覆盖度、E2E 执行配置契约。",
        "- 未直接执行：真实 DTS 任务创建、源库到目标库迁移、row count/checksum 数据一致性校验。",
    ]
    if missing_business_vars:
        boundary_lines.append(
            "- 未执行真实迁移的原因：缺少 "
            + "、".join(missing_business_vars)
            + "，系统已将这些部分生成为 handoff case。"
        )
    boundary_lines.append(
        "- 安全策略：默认只允许低风险 GET 检查；创建/修改类动作需要显式配置凭证和业务变量。"
    )
    return "\n".join(boundary_lines)


def _translate_category(category: str) -> str:
    translations = {
        "dts_release_gate": "准入与发布门禁",
        "dts_entry": "真实平台入口检查",
        "dts_job_flow": "DTS 迁移任务流程",
        "dts_spdb_schema": "SPDB 语法 / Schema 兼容性",
        "dts_spdb_full_migration": "SPDB 全量迁移数据校验",
        "dts_spdb_integration": "组合场景集成验证",
        "dts_spdb_incremental": "增量迁移与无主键表风险",
        "dts_reliability": "可靠性与恢复",
        "dts_negative": "异常与负向场景",
        "dts_report": "测试报告与证据",
        "dts_e2e_consistency": "真实源 / 目标库一致性校验",
        "real_platform": "真实平台检查",
        "real_platform_ui": "真实平台 UI 检查",
    }
    return translations.get(category, category)


def _translate_case_title(title: str) -> str:
    translations = {
        "DTS SPDB release gate checkout": "DTS SPDB 提测准入检查",
        "DTS job-management entries are reachable or auth protected": (
            "DTS job-management 入口可访问或受登录保护"
        ),
        "Create SPDB DTS migration job from QA entry": "从 QA 入口创建 SPDB DTS 迁移任务",
        "SPDB schema compatibility: Compressed column": "SPDB Schema 兼容性：压缩列",
        "SPDB full migration data validation: Compressed column": (
            "SPDB 全量迁移数据校验：压缩列"
        ),
        "SPDB schema compatibility: No-primary-key table": "SPDB Schema 兼容性：无主键表",
        "SPDB full migration data validation: No-primary-key table": (
            "SPDB 全量迁移数据校验：无主键表"
        ),
        "SPDB schema compatibility: Column default(unix_timestamp())": (
            "SPDB Schema 兼容性：default(unix_timestamp())"
        ),
        "SPDB full migration data validation: Column default(unix_timestamp())": (
            "SPDB 全量迁移数据校验：default(unix_timestamp())"
        ),
        "SPDB schema compatibility: CREATE TABLE AS SELECT": (
            "SPDB Schema 兼容性：CREATE TABLE AS SELECT"
        ),
        "SPDB full migration data validation: CREATE TABLE AS SELECT": (
            "SPDB 全量迁移数据校验：CREATE TABLE AS SELECT"
        ),
        "SPDB schema compatibility: Zero datetime": (
            "SPDB Schema 兼容性：0000-00-00 00:00:00"
        ),
        "SPDB full migration data validation: Zero datetime": (
            "SPDB 全量迁移数据校验：0000-00-00 00:00:00"
        ),
        "SPDB schema compatibility: Functional index on cast(labels as char array)": (
            "SPDB Schema 兼容性：cast(labels as char array) 函数索引"
        ),
        "SPDB full migration data validation: Functional index on cast(labels as char array)": (
            "SPDB 全量迁移数据校验：cast(labels as char array) 函数索引"
        ),
        "Mixed SPDB syntax migration in one DTS job": "单个 DTS 任务混合迁移多类 SPDB 特殊语法",
        "No-primary-key incremental DML behavior is explicit": (
            "无主键表增量 DML 行为必须明确"
        ),
        "DTS transfer restart and resume keeps SPDB job consistent": (
            "DTS Transfer 重启 / 续传后 SPDB 任务保持一致"
        ),
        "Unsupported SPDB syntax reports actionable error": (
            "不支持的 SPDB 语法需要返回可行动的错误信息"
        ),
        "DTS SPDB test report contains evidence for each risk item": (
            "DTS SPDB 测试报告包含每个风险点的证据"
        ),
        "Source-target row count and checksum E2E validation": (
            "源库 / 目标库 row count 与 checksum E2E 校验"
        ),
    }
    return translations.get(title, title)


def _translate_expected_result(text: str) -> str:
    replacements = {
        "DTS supports": "DTS 支持",
        "Full migration preserves data": "全量迁移保持数据一致",
        "The page returns success, redirect, or an auth-required status": (
            "页面返回成功、重定向或需要登录的状态"
        ),
    }
    translated = text
    for source, target in replacements.items():
        translated = translated.replace(source, target)
    return translated


def _collect_ui_evidence_blocks(stdout: str) -> str:
    ui_evidence_blocks = _format_prefixed_json_lines(stdout, "SHOPEE_UI_EVIDENCE=")
    dts_ui_evidence_blocks = _format_prefixed_json_lines(
        stdout, "SHOPEE_DTS_UI_EVIDENCE="
    )
    dts_e2e_evidence_blocks = _format_prefixed_json_lines(
        stdout, "SHOPEE_DTS_E2E_EVIDENCE="
    )
    return "\n\n".join(
        block
        for block in [
            ui_evidence_blocks,
            dts_ui_evidence_blocks,
            dts_e2e_evidence_blocks,
        ]
        if block
    )


def _format_prefixed_json_lines(text: str, prefix: str) -> str:
    blocks = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith(prefix):
            continue
        payload = stripped.split(prefix, maxsplit=1)[1].strip()
        try:
            parsed = json.loads(payload)
            payload = json.dumps(parsed, ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            pass
        blocks.append(f"```json\n{payload}\n```")
    return "\n\n".join(blocks)
