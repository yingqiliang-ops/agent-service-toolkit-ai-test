# AI Test Agent

The AI Test Agent is an example LangGraph workflow for test-development tasks. It turns a natural-language requirement plus optional project files into:

1. structured test cases,
2. a QA review with missing coverage points, and
3. a pytest/httpx script,
4. generated test assets on disk,
5. an optional pytest run, and
6. a report that includes historical regression matches and JUnit XML results.

This example is intentionally small enough to understand quickly, but it demonstrates a production-friendly pattern: split an LLM task into typed, reviewable graph nodes instead of asking one prompt to produce everything at once.

## Workflow

```text
User requirement / requirements.md / OpenAPI / test_config / historical_bugs
→ prepare_input
→ generate_test_cases
→ review_test_cases
→ generate_pytest_script
→ persist_and_optionally_run_tests
→ compose_final_response
```

## Why this pattern is useful

Testing work usually has a quality gate before automation. This agent mirrors that workflow:

- `generate_test_cases` drafts the suite.
- `review_test_cases` acts like a QA lead and checks coverage gaps.
- `generate_pytest_script` only runs after the review state is available.

The graph state keeps the intermediate artifacts structured, which makes the workflow easier to inspect, test, and extend.

## Input files

The agent is deliberately scoped to HTTP API testing. It does not claim to know an arbitrary product by magic. For executable output, provide:

- `requirements_path`: a Markdown file describing business rules and risk scenarios.
- `openapi_path`: an OpenAPI JSON/YAML file describing endpoints.
- `test_config_path`: a JSON/YAML file containing `base_url`, test variables, timeouts, and safety rules.
- `historical_bugs_path`: an optional JSON/YAML file with historical defects for regression memory.
- `platform_config_path`: an optional JSON/YAML file for a real-platform adapter.
- `output_dir`: where generated assets should be written.
- `execute_tests`: whether the pytest runner may execute the generated script.
- `use_mock_server`: whether to start the generated FastAPI mock server during execution.
- `offline_mode`: whether to use deterministic rule-based generation instead of an LLM.

The runner is safe by default: `test_config.safety.dry_run` should be `true` unless you explicitly want execution.

See [`examples/ai-test-agent`](../examples/ai-test-agent) for a complete input set.

## Offline generation strategy

When `offline_mode` is enabled, the agent uses deterministic rules instead of an LLM:

- one contract test for each OpenAPI operation,
- negative tests for missing `requestBody.required` fields,
- regression guard cases from matched historical bugs,
- a local FastAPI mock server generated from OpenAPI routes, and
- JUnit parsing after pytest execution.

The mock server is intentionally simple, but it is not a pure 200-response stub: for write operations, it checks required JSON fields and returns a documented 4xx status when required fields are missing.

## Real-platform adapter mode

The agent can also generate safe smoke tests for a real test platform. Supported adapters:

- `shopee_space`: Shopee Space RDS page validation.
- `shopee_dts`: DTS/SPDB release-ticket validation and migration-risk case generation.

Example:

```bash
python scripts/run_ai_test_agent_demo.py \
  --requirements-path examples/shopee-real-platform/requirements.md \
  --test-config-path examples/shopee-real-platform/test_config.json \
  --platform-config-path examples/shopee-real-platform/platform_config.json \
  --output-dir .agent_runs/shopee-rds-slow-query \
  --execute-tests \
  --no-dry-run
```

The real-platform adapter intentionally separates what can be safely executed from what
requires an authenticated business adapter:

- URL and query-shape validation runs locally.
- Confluence and Shopee Space reachability checks use safe `GET` requests.
- Authenticated UI/business assertions run through an optional Playwright storage-state adapter.
  If Playwright or the storage state file is missing, the UI test is explicitly skipped.

This prevents the agent from pretending it has verified business state that requires company
login, fixtures, database state, or workflow-specific setup.

To enable authenticated UI validation, first export a local Playwright storage state:

```bash
python -m pip install playwright
python -m playwright install chromium
python scripts/export_shopee_space_storage_state.py
```

The script opens Shopee Space in a visible browser. Log in manually, wait for the target page to
load, then press Enter in the terminal. The storage state is saved under `.secrets/`, which is
ignored by git.

After that, rerun the real-platform demo. The generated pytest will open the authenticated RDS
page and validate configured URL fragments, visible texts, and selectors from
`platform_config.json`.

The `ui` section in `platform_config.json` controls authenticated browser checks:

- `click_texts`: visible texts to click before assertions, such as a tab or filter entry.
- `wait_until_text_absent`: loading texts that must disappear before assertions.
- `expected_url_contains`: URL fragments that must remain present after navigation/clicks.
- `expected_texts`: visible page texts that must be present.
- `required_selectors`: CSS selectors that must exist, such as a table or pagination control.
- `screenshot_path`: screenshot file written by the generated pytest in its working directory.

When the UI test runs, it prints a `SHOPEE_UI_EVIDENCE=...` JSON line to pytest stdout with the
final page title, URL, clicked texts, matched checks, remaining loading texts, console errors,
failed requests, bad HTTP responses, and screenshot path.

### DTS/SPDB release-ticket example

`examples/shopee-dts-spdb` demonstrates a more business-specific adapter for the release ticket
“DTS 支持 SPDB 迁移功能提测”. It maps the ticket scope into a DTS migration test matrix:

- release gate checkout: Jira, branch, image, MR, coverage, unit/smoke pass rate, code scan;
- environment entry checks for QA/liveish/live job-management URLs;
- SPDB syntax coverage for compressed columns, no-primary-key tables,
  `default(unix_timestamp())`, CTAS, zero datetime, and functional array-cast index;
- full migration consistency checks with row count/checksum/sample rows;
- incremental/retry/negative/report handoff cases for work that needs real source/target DBs.

Run it locally:

```bash
python scripts/run_ai_test_agent_demo.py \
  --requirements-path examples/shopee-dts-spdb/requirements.md \
  --test-config-path examples/shopee-dts-spdb/test_config.json \
  --platform-config-path examples/shopee-dts-spdb/platform_config.json \
  --output-dir .agent_runs/shopee-dts-spdb \
  --execute-tests \
  --no-dry-run
```

By default this remains safe: the generated pytest only performs `GET` reachability checks and
fixture/config validation. The actual DTS job creation and database consistency checks are emitted
as explicit handoff cases until `spdb_source_dsn`, `target_dsn`, and `migration_job_id` are
configured.

For reviewer-facing output, set `test_config.report.language` to `zh-CN`. The generated Markdown
report will include Chinese section titles, grouped cases, execution results, and an explicit
execution-boundary statement that separates automatically verified checks from real migration
handoff items.

To move from handoff to real E2E validation, enable the DTS E2E adapter in
`platform_config.json` and provide database variables in `test_config.json`:

```json
{
  "e2e": {
    "enabled": true,
    "driver": "mysql",
    "consistency_mode": "row_count",
    "prepare_fixtures": false,
    "allow_database_writes": false
  }
}
```

Required variables:

- `spdb_source_dsn`: source database DSN, for example `mysql://user:pass@host:3306/db`.
- `target_dsn`: target database DSN.
- `migration_job_id`: DTS job id used as report evidence.

With `e2e.enabled=true`, the generated pytest attempts read-only source/target consistency
checks and emits `SHOPEE_DTS_E2E_EVIDENCE=...`. Fixture DDL/DML is still blocked unless both
`prepare_fixtures=true` and `allow_database_writes=true` are set explicitly.

## Invocation

Start the service as usual, then call the registered agent:

```bash
curl -X POST http://localhost:8080/ai-test-agent/invoke \
  -H "Content-Type: application/json" \
  -d '{
    "message": "Generate API tests for the login lock requirement.",
    "agent_config": {
      "requirements_path": "examples/ai-test-agent/requirements.md",
      "openapi_path": "examples/ai-test-agent/openapi.json",
      "test_config_path": "examples/ai-test-agent/test_config.json",
      "historical_bugs_path": "examples/ai-test-agent/historical_bugs.json",
      "output_dir": ".agent_runs/login-lock-demo",
      "execute_tests": false,
      "use_mock_server": false,
      "offline_mode": false
    }
  }'
```

For a local demo that does not require an LLM API key, set `offline_mode: true`. To execute against the generated mock server, also set `execute_tests: true`, `use_mock_server: true`, and change `test_config.safety.dry_run` to `false`.

You can also run the whole offline path without starting the service:

```bash
python scripts/run_ai_test_agent_demo.py \
  --execute-tests \
  --use-mock-server \
  --no-dry-run
```

This command loads the example requirement, OpenAPI, test config, and historical bugs; generates test cases and a pytest script; starts a local FastAPI mock server; executes pytest; parses JUnit XML; and writes the report under `.agent_runs/offline-demo`.

Generated assets:

- `test_cases.json`
- `review.json`
- `generated_test.py`
- `mock_server.py`
- `runner_result.json`
- `runner_junit.xml` when pytest executes
- `test_report.md`

## Safety gate

Generated Python is validated before it is written and executed. The safety gate checks:

- dangerous imports such as `os`, `subprocess`, `shutil`, and `socket`,
- dangerous calls such as `eval`, `exec`, `open`, process execution, and file deletion,
- blocked URL paths from `test_config.safety.block_paths`, and
- allowed HTTP methods from `test_config.safety.allow_methods`.

## Extension ideas

- Add a scoring rubric specific to API, database, UI, or AI-agent testing.
- Replace file-based historical bugs with a vector store backed by the repo's long-term memory store.
- Add richer mock behavior from OpenAPI response examples and schemas.
