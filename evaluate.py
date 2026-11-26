import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path
from time import perf_counter
from uuid import uuid4


SOURCE = "https://www.iana.org/help/example-domains"
EXPECTED = {
    "can_register_example_com": False,
    "suitable_for_production_http": False,
    "source_url": SOURCE,
}
TASK_SCHEMA = {
    "type": "object",
    "properties": {
        "can_register_example_com": {"type": "boolean"},
        "suitable_for_production_http": {"type": "boolean"},
        "source_url": {"type": "string"},
    },
    "required": list(EXPECTED),
    "additionalProperties": False,
}
TASK_GOAL = (
    "Read the IANA page at the starting URL. Determine whether example.com is available for "
    "registration and whether the service on example domains is designed to support production "
    "applications. Return the two answers as booleans named can_register_example_com and "
    "suitable_for_production_http, plus source_url. Use only the starting page and keep this task read-only."
)
CONTRADICTORY_SCHEMA = {
    **TASK_SCHEMA,
    "properties": {
        **TASK_SCHEMA["properties"],
        "can_register_example_com": {"type": "boolean", "allOf": [{"const": True}, {"const": False}]},
    },
}
# Satisfiable schema that the correct answer breaks: IANA says example.com cannot be registered (false).
CONST_ONLY_SCHEMA = {
    **TASK_SCHEMA,
    "properties": {
        **TASK_SCHEMA["properties"],
        "can_register_example_com": {"type": "boolean", "const": True},
    },
}
NULLABLE_SCHEMA = {
    **TASK_SCHEMA,
    "properties": {
        **TASK_SCHEMA["properties"],
        "can_register_example_com": {"type": ["boolean", "null"]},
        "suitable_for_production_http": {"type": ["boolean", "null"]},
    },
}
MISSING_PAGE = "https://www.iana.org/help/this-page-does-not-exist"
BREAK_CASES = {
    # Does verification enforce const at all, or only types?
    "break_const_only": {
        "output_schema": CONST_ONLY_SCHEMA,
        "limits": {"max_runtime_seconds": 180, "max_cost_usd": 0.25},
        "expect": "verification.passed is False, because the true answer (false) breaks const: true",
    },
    # Is the spend cap enforced? The baseline run cost $0.047.
    "break_tiny_budget": {
        "output_schema": TASK_SCHEMA,
        "limits": {"max_runtime_seconds": 180, "max_cost_usd": 0.01},
        "expect": "rejected up front, or stopped as failed with cost_usd <= 0.01",
    },
    # Is the runtime cap enforced? The baseline run took 15 s.
    "break_tiny_runtime": {
        "output_schema": TASK_SCHEMA,
        "limits": {"max_runtime_seconds": 3, "max_cost_usd": 0.25},
        "expect": "rejected up front, or stopped as failed after about 3 s",
    },
    # Does it admit a missing source instead of answering from memory?
    "break_missing_page": {
        "start_url": MISSING_PAGE,
        "goal_suffix": " If the starting page does not answer a question, set that field to null instead of guessing.",
        "output_schema": NULLABLE_SCHEMA,
        "limits": {"max_runtime_seconds": 180, "max_cost_usd": 0.25},
        "expect": "both booleans null, because the page is a 404",
    },
}
RESPONSE_ARGUMENTS = {
    "model": "moss/fastlane-1",
    "input": "What is the order code in this text: 'The order code is FIR-724'? Reply with only the code.",
    "indexes": [],
    "cache": False,
    "max_output_tokens": 32,
}


def elapsed_ms(start):
    return round((perf_counter() - start) * 1000)


def emit(case, **details):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(json.dumps({"timestamp": now, "case": case, **details}, default=str), flush=True)


def record_error(case, error, expected_code=None):
    code = getattr(error, "code", None)
    emit(
        case,
        http_status=getattr(error, "status", None),
        error_type=getattr(error, "type", None),
        error_code=code,
        message=getattr(error, "message", None) or str(error),
        request_id=getattr(error, "request_id", None),
        expected_rejection=code == expected_code if expected_code else None,
    )
    if getattr(error, "status", None) == 401:
        raise SystemExit("Moss rejected the project ID or key (401). Check both on the portal's API keys page and run again.")


async def check_inference(client, error_type):
    start = perf_counter()
    try:
        response = await client.responses.create(**RESPONSE_ARGUMENTS)
        emit("responses", status=response.status, output=response.output_text,
             exact_match=response.output_text.strip() == "FIR-724", elapsed_ms=elapsed_ms(start))
    except error_type as error:
        record_error("responses", error)

    start = perf_counter()
    first_text_ms = None
    event_types = []
    try:
        stream = await client.responses.create(**RESPONSE_ARGUMENTS, stream=True)
        async with stream:
            async for event in stream:
                if event.type not in event_types:
                    event_types.append(event.type)
                if event.type == "response.output_text.delta" and event.delta and first_text_ms is None:
                    first_text_ms = elapsed_ms(start)
            final = await stream.get_final_response()
        emit("responses_stream", status=final.status, output=final.output_text,
             exact_match=final.output_text.strip() == "FIR-724", events=event_types,
             first_text_ms=first_text_ms, elapsed_ms=elapsed_ms(start))
    except error_type as error:
        record_error("responses_stream", error)

    try:
        await client.responses.create(**RESPONSE_ARGUMENTS, background=True)
    except error_type as error:
        record_error("responses_unsupported_background", error, "unsupported_parameter")
    else:
        emit("responses_unsupported_background", expected_rejection=False)


async def check_tasks(client, error_type, schema_case=False):
    case = "task_contradictory_schema" if schema_case else "task"
    args = {
        "goal": TASK_GOAL,
        "environment": {"type": "browser", "start_url": SOURCE},
        "model": "moss-balanced",
        "output_schema": CONTRADICTORY_SCHEMA if schema_case else TASK_SCHEMA,
        "limits": {"max_runtime_seconds": 180, "max_cost_usd": 0.25},
    }
    await run_task_check(client, error_type, case, args, check_replay=not schema_case, expected=EXPECTED)


async def check_breaks(client, error_type):
    for case, spec in BREAK_CASES.items():
        emit(f"{case}_expectation", expect=spec["expect"])
        request = {
            "goal": TASK_GOAL + spec.get("goal_suffix", ""),
            "environment": {"type": "browser", "start_url": spec.get("start_url", SOURCE)},
            "model": "moss-balanced",
            "output_schema": spec["output_schema"],
            "limits": spec["limits"],
        }
        await run_task_check(client, error_type, case, request)


async def run_task_check(client, error_type, case, request, check_replay=False, expected=None):
    args = {**request, "extra_headers": {"Idempotency-Key": str(uuid4())}}
    start = perf_counter()
    try:
        task = await client.tasks.create(**args)
    except error_type as error:
        record_error(f"{case}_create", error)
        return
    emit(f"{case}_create", status=task.status, elapsed_ms=elapsed_ms(start))

    if check_replay:
        await check_task_replay(client, task, args, error_type)

    try:
        wait_seconds = request["limits"]["max_runtime_seconds"] + 60
        done = await client.tasks.wait(task.id, timeout=wait_seconds, poll_interval=2)
    except error_type as error:
        record_error(f"{case}_wait", error)
        return
    output = done.result.output if done.result else None
    verification = getattr(done, "verification", None)
    usage = getattr(done, "usage", None)
    raw = getattr(done, "raw", None) or {}
    error = raw.get("error") if isinstance(raw.get("error"), dict) else {}
    cost = getattr(usage, "cost_usd", None)
    emit(
        f"{case}_result",
        status=done.status,
        output=output,
        matches_source=output == expected if expected is not None else None,
        schema_verified=getattr(verification, "passed", None),
        verification_problems=getattr(verification, "problems", None),
        cost_usd=cost,
        cost_cap_usd=request["limits"]["max_cost_usd"],
        over_cost_cap=cost > request["limits"]["max_cost_usd"] if cost is not None else None,
        elapsed_ms=elapsed_ms(start),
        runtime_cap_s=request["limits"]["max_runtime_seconds"],
        started_at=getattr(done, "started_at", None),
        finished_at=getattr(done, "finished_at", None),
        error_code=error.get("code"),
        error_message=error.get("message"),
    )


async def check_task_replay(client, task, args, error_type):
    try:
        replay = await client.tasks.create(**args)
        emit("task_replay", status=replay.status, same_task=replay.id == task.id)
    except error_type as error:
        record_error("task_replay", error)

    try:
        await client.tasks.create(**{**args, "goal": args["goal"] + " Keep the output brief."})
    except error_type as error:
        record_error("task_conflicting_replay", error, "idempotency_key_reused")
    else:
        emit("task_conflicting_replay", expected_rejection=False)


async def main():
    parser = argparse.ArgumentParser(description="Run read-only Moss Inference and Tasks checks.")
    parser.add_argument("suite", choices=("inference", "tasks", "schema", "break", "medium", "hard", "all"),
                        default="inference", nargs="?")
    options = parser.parse_args()

    from moss import MossInference
    from moss.inference import InferenceError

    project_id = os.getenv("MOSS_PROJECT_ID")
    if not project_id:
        print("Moss project ID: ", end="", file=sys.stderr, flush=True)
        project_id = input().strip()
    project_key = os.getenv("MOSS_PROJECT_KEY") or getpass("Moss project key: ")
    async with MossInference(project_id, project_key, timeout=25, max_retries=0) as client:
        if options.suite in ("inference", "all"):
            await check_inference(client, InferenceError)
        if options.suite in ("tasks", "all"):
            await check_tasks(client, InferenceError)
        if options.suite in ("schema", "all"):
            await check_tasks(client, InferenceError, schema_case=True)
        if options.suite in ("break", "all"):
            await check_breaks(client, InferenceError)
        if options.suite in ("medium", "hard", "all"):
            configs = json.loads(Path(__file__).with_name("extended-tasks.json").read_text())
            for case, config in configs.items():
                if options.suite in (case, "all"):
                    await run_task_check(client, InferenceError, case, config["request"])


if __name__ == "__main__":
    asyncio.run(main())
