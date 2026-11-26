# Moss Inference work sample

This repo covers Moss Inference (Responses) and read-only browser Tasks. I tested both in the portal and through the Python SDK. It keeps two kinds of check apart: Moss's own schema verification, and my own checks against the source pages.

| File | What it is |
| --- | --- |
| [`portal-results.json`](portal-results.json) | Typed up from the portal runs on November 25, 2026: inputs, outputs, timings, spend |
| [`extended-tasks.json`](extended-tasks.json) | The medium (RFC) and difficult (Census) task requests and their portal results |
| [`verify_census.py`](verify_census.py) | Recomputes the Census task from the official tables and scores Moss's output |
| [`evaluate.py`](evaluate.py) | SDK script for Responses, Tasks, idempotency and the break tests below |
| [`logs/`](logs/) | Raw JSON Lines output from `evaluate.py` runs |
| [`screenshots/`](screenshots/) | Portal screenshots backing the typed-up results |

No keys are included. The screenshots show task and request IDs, which aren't secret.

## Portal runs (November 25, 2026)

Fastlane 1 returned `FIR-724`. The Playground showed 99 ms to first token and 129 ms total. Logs & Traces showed 56 ms and 86 ms for the same request. Both views agree on 30 ms from first token to finish. The Playground numbers are a flat 43 ms higher, which looks like browser-to-gateway time that the server-side trace doesn't count. Neither view says what its timer includes ([trace screenshot](screenshots/02-logs-traces-fastlane-56ms-86ms.jpg)).

| Moss Balanced task | Elapsed | Spend (recorded → listed now) | Moss verification | My check |
| --- | ---: | ---: | --- | --- |
| Small · IANA fact check | 15 s | $0.047 → $0.053 | Matches the schema | Both facts matched [IANA](https://www.iana.org/help/example-domains). |
| Small · contradictory schema | 18 s | $0.050 → $0.056 | **Matches the schema** | Wrong. No value can be both `const: true` and `const: false` under `allOf`. Moss's own agent spotted this. Its caption in the recording says the schema requires the value to be both true and false, “which is impossible”. The verifier still passed it ([screenshot](screenshots/01-contradictory-schema-agent-notices-but-matches.jpg)). I reopened the task afterwards and both rules were still saved. |
| Medium · HTTP status reference | 30 s | $0.077 → $0.079 | Matches the schema | All eight facts and three citations matched [RFC 6585 §4](https://www.rfc-editor.org/rfc/rfc6585.html#section-4), [RFC 7725 §§3–4](https://www.rfc-editor.org/rfc/rfc7725.html#section-3), and [RFC 9110 §§10.2.3 and 15.6.4](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.6.4). |
| Difficult · eight-state Census audit | 83 s | $0.185 → $0.194 | Matches the schema | All 56 row values and five summaries matched (`python verify_census.py`). |

Each first figure is the spend I wrote down at the time. The Tasks list showed a higher figure for every task the next day ([screenshot](screenshots/03-tasks-list-portal-runs.jpg)), and nothing on the page says why. My guess is that some costs, such as browser time, get added after the run finishes.

### Census check

I typed the populations and seat counts in `verify_census.py` by hand from [Census Table A](https://www2.census.gov/programs-surveys/decennial/2020/data/apportionment/apportionment-2020-tableA.pdf) and [Census Table C1](https://www2.census.gov/programs-surveys/decennial/2020/data/apportionment/apportionment-2020-tableC1.pdf). I didn't copy them from Moss's answer. The script redoes every calculation and compares it with the recorded output:

```
$ python verify_census.py
State order matches: True
Row values: 56/56
Aggregate values: 5/5
```

The eight states gained 11,019,082 residents, with zero net seat change. California and New York both grew and still lost a seat.

## SDK checks

Use Python 3.10 or newer and [Moss Python SDK 1.26.0](https://pypi.org/project/moss/1.26.0/).

```sh
python -m pip install moss==1.26.0
python evaluate.py all | tee logs/run-$(date +%Y%m%d-%H%M).jsonl
```

If `MOSS_PROJECT_ID` and `MOSS_PROJECT_KEY` aren't set, the script asks for them. The key prompt is hidden. Run one suite with `inference`, `tasks`, `schema`, `break`, `medium` or `hard`, or all seven with `all`. Each task has its own runtime and spend cap. The most `all` can spend is about $2.50, and the portal runs above cost about $0.36 in total.

## SDK results (November 26, 2026)

Raw output: [`logs/run-1.jsonl`](logs/run-1.jsonl). The whole run spent $0.55.

| Case | Expected | Result |
| --- | --- | --- |
| `responses` / `responses_stream` | `FIR-724` both times | ✅ Both returned `FIR-724`. Streaming: first text after 81 ms, 112 ms total (timed on my laptop), ending with `response.completed`. |
| `responses_unsupported_background` | Error naming the parameter | ✅ `400 unsupported_parameter`, "background true is not supported" |
| `task_replay` | Same key → original task | ✅ Same task ID returned |
| `task_conflicting_replay` | Changed goal, same key → 422 | ✅ `422 idempotency_key_reused`, with a clear message |
| `task_result` | Passes and matches IANA | ✅ Both facts correct, verified, 20 s, $0.054 |
| `task_contradictory_schema_result` | Rejected, or verification fails | ❌ **`verification.passed: true`**, the same as in the portal |
| `medium_result` (RFCs) | Matches the RFCs | ✅ All eight facts again, 27 s, $0.067 |
| `hard_result` (Census) | 56/56 and 5/5 | ✅ 56/56 rows and 5/5 summaries, scored with `verify_census.py`. 102 s, $0.242. |

### Break tests

| Case | Expected | Result |
| --- | --- | --- |
| `break_const_only` | `verification.passed: false` | ❌ **Passed.** The output had `false` where the schema required `const: true`. So verification isn't checking `const` at all. It isn't just missing contradictions. |
| `break_tiny_budget` ($0.01 cap) | Rejected, or stopped at ≤ $0.01 | ⚠️ Stopped as `failed` with `budget_exceeded`, **after spending $0.0246, 2.5× the cap**. The cap looks like it is checked after spending rather than enforced as a hard limit. |
| `break_tiny_runtime` (3 s cap) | Rejected, or stopped at about 3 s | ✅ Rejected up front: `max_runtime_seconds must be a number from 60 to 7200` |
| `break_missing_page` (404 start URL) | Both answers `null` | ✅ Both `null`. Moss didn't answer from memory. |

[`logs/run-0-bad-credentials.jsonl`](logs/run-0-bad-credentials.jsonl) is an earlier run made before a project key existed. Every authenticated call returned `401`, but the `background=True` call still returned `400 unsupported_parameter`. So Moss checks request parameters before it checks credentials.
