import subprocess
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, MessagesState, StateGraph

from ai_test_platform import (
    AITestPlatformError,
    extract_python_code,
    generate_offline_pytest_script,
    generate_offline_review,
    generate_offline_test_cases,
    generate_mock_server_code,
    load_platform_inputs,
    platform_inputs_from_state,
    platform_inputs_to_state,
    run_pytest_if_allowed,
    validate_script_against_safety,
    write_test_assets,
)
from schema.testing import TestCaseCollection, TestReview


class AgentState(MessagesState, total=False):
    """State carried across the AI test development workflow."""

    requirement: str
    api_doc: str
    test_cases: list[dict[str, Any]]
    review_result: dict[str, Any]
    pytest_script: str
    runner_result: dict[str, Any]
    asset_paths: dict[str, str]
    platform_inputs: dict[str, Any]
    input_error: str


def _latest_human_message(messages: list[BaseMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return str(message.content)
    return ""


async def prepare_input(state: AgentState, config: RunnableConfig) -> AgentState:
    """Load requirement, API, execution config, and historical regression memory."""

    try:
        inputs = load_platform_inputs(
            config.get("configurable", {}),
            fallback_requirement=_latest_human_message(state["messages"]),
        )
    except AITestPlatformError as exc:
        return {"input_error": str(exc)}
    return {
        "requirement": inputs.requirement,
        "api_doc": inputs.api_doc,
        "platform_inputs": platform_inputs_to_state(inputs),
        "input_error": "",
    }


def route_after_prepare(state: AgentState) -> str:
    if state.get("input_error"):
        return "compose_input_error"
    return "generate_test_cases"


async def compose_input_error(state: AgentState, config: RunnableConfig) -> AgentState:
    return {
        "messages": [
            AIMessage(content=f"AI Test Agent input error: {state['input_error']}")
        ]
    }


async def generate_test_cases(state: AgentState, config: RunnableConfig) -> AgentState:
    """Generate structured test cases from a natural-language requirement."""

    platform_inputs = platform_inputs_from_state(state["platform_inputs"])
    if platform_inputs.offline_mode:
        return {"test_cases": generate_offline_test_cases(platform_inputs)}

    model = _get_model(config)
    structured_model = model.with_structured_output(TestCaseCollection)

    api_doc_section = (
        f"\nOptional API documentation or interface notes:\n{state['api_doc']}\n"
        if state.get("api_doc")
        else ""
    )
    openapi_section = (
        f"\nOpenAPI operation summary:\n{platform_inputs.openapi_summary}\n"
        if platform_inputs.openapi_summary
        else ""
    )
    regression_section = (
        f"\nHistorical regression bugs to consider:\n{platform_inputs.regression_matches}\n"
        if platform_inputs.regression_matches
        else ""
    )
    platform_section = (
        f"\nReal platform target:\n{platform_inputs.platform_summary}\n"
        if platform_inputs.platform_summary
        else ""
    )
    result: TestCaseCollection = await structured_model.ainvoke(
        [
            SystemMessage(
                content=(
                    "You are a senior test development engineer. Generate concise, "
                    "executable, high-signal test cases. Cover happy path, negative "
                    "path, boundary values, permission or state transitions, data "
                    "consistency, regression risk, and performance risk when relevant. "
                    "Prefer 5 to 8 cases unless the requirement is tiny."
                )
            ),
            HumanMessage(
                content=(
                    f"Requirement:\n{state['requirement']}\n"
                    f"{api_doc_section}"
                    f"{openapi_section}"
                    f"{regression_section}"
                    f"{platform_section}\n"
                    "Return only structured test cases."
                )
            ),
        ],
        config,
    )
    return {"test_cases": [case.model_dump() for case in result.cases]}


async def review_test_cases(state: AgentState, config: RunnableConfig) -> AgentState:
    """Review generated cases and identify gaps before script generation."""

    platform_inputs = platform_inputs_from_state(state["platform_inputs"])
    if platform_inputs.offline_mode:
        return {"review_result": generate_offline_review(state["test_cases"], platform_inputs)}

    model = _get_model(config)
    structured_model = model.with_structured_output(TestReview)

    result: TestReview = await structured_model.ainvoke(
        [
            SystemMessage(
                content=(
                    "You are a strict QA lead reviewing test cases before a release. "
                    "Score the suite and identify missing high-risk scenarios. Focus on "
                    "verifiability, regression value, boundary coverage, data consistency, "
                    "and whether expected results are concrete enough to automate."
                )
            ),
            HumanMessage(
                content=(
                    f"Requirement:\n{state['requirement']}\n\n"
                    f"Generated test cases:\n{state['test_cases']}\n\n"
                    "Return a structured review."
                )
            ),
        ],
        config,
    )
    return {"review_result": result.model_dump()}


async def generate_pytest_script(state: AgentState, config: RunnableConfig) -> AgentState:
    """Generate a pytest/httpx skeleton that matches the reviewed cases."""

    api_doc = state.get("api_doc") or "No API documentation was provided. Use placeholders."
    platform_inputs = platform_inputs_from_state(state["platform_inputs"])
    test_config = platform_inputs.test_config
    if platform_inputs.offline_mode:
        script = generate_offline_pytest_script(platform_inputs)
        prefix = _pytest_prefix(test_config)
        return {"pytest_script": prefix + "\n\n" + script}

    model = _get_model(config)
    response = await model.ainvoke(
        [
            SystemMessage(
                content=(
                    "You are a Python test development engineer. Generate a practical "
                    "pytest script using httpx. The script should be runnable after the "
                    "user fills endpoint-specific placeholders. Include fixtures, clear "
                    "test names, assertions, and comments for any required adaptation. "
                    "Use BASE_URL, TEST_VARS, and REQUEST_TIMEOUT constants. "
                    "Do not generate unrelated explanation outside the code block."
                )
            ),
            HumanMessage(
                content=(
                    f"Requirement:\n{state['requirement']}\n\n"
                    f"API documentation:\n{api_doc}\n\n"
                    f"OpenAPI operation summary:\n{platform_inputs.openapi_summary}\n\n"
                    f"Real platform target:\n{platform_inputs.platform_summary}\n\n"
                    f"Real platform config:\n{platform_inputs.platform_config}\n\n"
                    f"Test configuration:\n{test_config}\n\n"
                    f"Test cases:\n{state['test_cases']}\n\n"
                    f"Review result:\n{state['review_result']}\n"
                )
            ),
        ],
        config,
    )
    script = extract_python_code(str(response.content))
    prefix = _pytest_prefix(test_config)
    return {"pytest_script": prefix + "\n\n" + script}


def _pytest_prefix(test_config: dict[str, Any]) -> str:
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


def _get_model(config: RunnableConfig):
    from core import get_model, settings

    return get_model(config["configurable"].get("model", settings.DEFAULT_MODEL))


def _format_cases(cases: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for index, case in enumerate(cases, start=1):
        lines.append(
            "\n".join(
                [
                    f"{index}. [{case['priority']}] {case['title']}",
                    f"   - Category: {case['category']}",
                    f"   - Preconditions: {'; '.join(case['preconditions'])}",
                    f"   - Steps: {'; '.join(case['steps'])}",
                    f"   - Expected: {case['expected_result']}",
                    f"   - Assertions: {'; '.join(case['assertions'])}",
                ]
            )
        )
    return "\n\n".join(lines)


async def persist_and_optionally_run_tests(
    state: AgentState, config: RunnableConfig
) -> AgentState:
    """Write generated assets and run pytest only when the user explicitly allows it."""

    inputs = platform_inputs_from_state(state["platform_inputs"])
    output_dir = inputs.output_dir
    if output_dir is None:
        raise AITestPlatformError("output_dir could not be resolved")

    try:
        validate_script_against_safety(state["pytest_script"], inputs.test_config)
        script_path = output_dir / "generated_test.py"
        mock_server_path = output_dir / "mock_server.py"
        output_dir.mkdir(parents=True, exist_ok=True)
        script_path.write_text(state["pytest_script"], encoding="utf-8")
        if inputs.openapi:
            mock_server_path.write_text(
                generate_mock_server_code(inputs.openapi), encoding="utf-8"
            )
        runner_result = run_pytest_if_allowed(
            script_path,
            inputs.test_config,
            inputs.execute_tests,
            mock_server_path=mock_server_path if inputs.openapi else None,
            use_mock_server=inputs.use_mock_server,
        )
        asset_paths = write_test_assets(
            output_dir=output_dir,
            test_cases=state["test_cases"],
            review_result=state["review_result"],
            pytest_script=state["pytest_script"],
            runner_result=runner_result,
            inputs=inputs,
        )
    except (AITestPlatformError, OSError, subprocess.SubprocessError) as exc:
        return {"messages": [AIMessage(content=f"AI Test Agent execution error: {exc}")]}

    return {
        "runner_result": {
            "executed": runner_result.executed,
            "skipped_reason": runner_result.skipped_reason,
            "exit_code": runner_result.exit_code,
            "stdout": runner_result.stdout,
            "stderr": runner_result.stderr,
        },
        "asset_paths": {key: str(value) for key, value in asset_paths.items()},
    }


async def compose_final_response(state: AgentState, config: RunnableConfig) -> AgentState:
    """Return one consolidated message for the existing service endpoints."""

    review = state["review_result"]
    platform_inputs = platform_inputs_from_state(state["platform_inputs"])
    missing_points = review.get("missing_points", [])
    gaps = "\n".join(
        f"- [{item['severity']}] {item['finding']} — {item['suggestion']}"
        for item in missing_points
    )
    regression_focus = "\n".join(f"- {item}" for item in review.get("regression_focus", []))
    regression_matches = "\n".join(
        f"- {bug.get('id', 'historical-bug')}: {bug.get('title') or bug.get('summary')}"
        for bug in platform_inputs.regression_matches
    )
    platform_summary = platform_inputs.platform_summary or "No real-platform adapter configured."
    assets = "\n".join(f"- {name}: `{path}`" for name, path in state["asset_paths"].items())
    runner = state["runner_result"]
    runner_line = (
        f"executed with exit code {runner['exit_code']}"
        if runner["executed"]
        else f"not executed ({runner['skipped_reason']})"
    )

    content = f"""## AI Test Agent Result

### Test cases

{_format_cases(state["test_cases"])}

### Review

- Score: {review["score"]}/100
- Coverage summary: {review["coverage_summary"]}

### Missing or risky points

{gaps or "- No major gaps found."}

### Regression focus

{regression_focus or "- Keep the P0 happy path and highest-risk negative path in regression."}

### Historical regression memory

{regression_matches or "- No related historical bugs found."}

### Real platform target

{platform_summary}

### Runner

Pytest was {runner_line}.

### Generated assets

{assets}

### Pytest script

{state["pytest_script"]}
"""
    return {"messages": [AIMessage(content=content)]}


builder = StateGraph(AgentState)
builder.add_node("prepare_input", prepare_input)
builder.add_node("compose_input_error", compose_input_error)
builder.add_node("generate_test_cases", generate_test_cases)
builder.add_node("review_test_cases", review_test_cases)
builder.add_node("generate_pytest_script", generate_pytest_script)
builder.add_node("persist_and_optionally_run_tests", persist_and_optionally_run_tests)
builder.add_node("compose_final_response", compose_final_response)

builder.add_edge(START, "prepare_input")
builder.add_conditional_edges(
    "prepare_input",
    route_after_prepare,
    {
        "compose_input_error": "compose_input_error",
        "generate_test_cases": "generate_test_cases",
    },
)
builder.add_edge("compose_input_error", END)
builder.add_edge("generate_test_cases", "review_test_cases")
builder.add_edge("review_test_cases", "generate_pytest_script")
builder.add_edge("generate_pytest_script", "persist_and_optionally_run_tests")
builder.add_edge("persist_and_optionally_run_tests", "compose_final_response")
builder.add_edge("compose_final_response", END)

ai_test_agent = builder.compile()
