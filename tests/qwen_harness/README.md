# Qwen tool-calling harness (AgenTrace demo)

This is a minimal agent harness for an open-source Qwen model, instrumented with the AgenTrace SDK. It follows the structure of the CS2680 harness (`assignment5/starter_code/src`):

- an OpenAI-compatible chat-completions client;
- function tools defined with `_schema(...)`;
- a dispatcher that returns `(text, is_error)`;
- an `assistant_message(...)` helper;
- a step-capped solver loop that ends on `done`.

The CS2680 harness talks to SGLang serving `Qwen3.6-35B-A3B` on the course cluster. That model is about 20 GB even at 4-bit, so it doesn't fit a 16 GB laptop. Locally the harness uses **Qwen3-4B-Instruct-2507** (4-bit MLX, about 2.3 GB) through `mlx_lm.server`. Any OpenAI-compatible server with tool calling works: the course cluster's SGLang through the tunnel, vLLM, or Ollama.

| File | Purpose |
|---|---|
| `harness.py` | Tools (`list_files`, `read_file`, `write_file`, `run_python`, `done`), the `QwenAgent` loop (also an `AgentAdapter` registered as `qwen-harness`), and the deterministic validator |
| `run_demo.py` | Runs the demo task, or forks a checkpoint, and prints the trace |
| `test_qwen_harness.py` | Offline tests with a scripted fake client, plus an opt-in live test |

**Demo task.** From `data/sales.csv`, compute total revenue and revenue per region, counting a repeated `order_id` only once and normalizing region names. Write `out/summary.json` and `out/report.md`. The validator checks the total against the ground truth, $2191.19.

## Run it (Apple Silicon)

```bash
pip install -e ".[dev,harness]"     # openai client + mlx-lm
mlx_lm.server --model mlx-community/Qwen3-4B-Instruct-2507-4bit --port 8080   # first run downloads ~2.3 GB

# from the repository root, in another shell
python -m tests.qwen_harness.run_demo                     # runs the task, prints the trace
python -m tests.qwen_harness.run_demo --fork <ckpt_id> --instruction "Write outputs under out/."
```

Pointing it at another server:

```bash
QWEN_BASE_URL=http://172.17.0.1:30000/v1 QWEN_MODEL=cs2680-model QWEN_API_KEY=$CS2680_API_KEY \
  python -m tests.qwen_harness.run_demo
```

To see the trace in the dashboard and fork Qwen runs from the UI, start the server with the harness's adapter loaded:

```bash
AGENTRACE_ADAPTER_MODULES=tests.qwen_harness.harness agentrace serve
cd frontend && npm run dev                                # open the URL run_demo prints
```

## What gets traced

- **Model calls.** Each chat completion is a `model_call` event named `qwen.chat`. Its inputs are the model id, the message count, and only the messages added since the last call. Its outputs are the content, tool calls, finish reason and token usage.
- **Tool calls.** Each tool call is a `tool_call` event, with a checkpoint (chat history plus workspace) immediately before it.
  - `read_file` and `run_python` declare reads with `record_read`. Only the script itself is declared; files the script opens are not.
  - Writes are observed by diffing the workspace, so files written *by a script* are attributed to the `run_python` event that ran it.
  - A non-zero exit from `run_python` marks the event failed.
- **Validation.** `validate_summary` is a `validation` event that reads `out/summary.json` and `data/sales.csv`.

## Harness behaviour for a small model

- **Escaped newlines.** Qwen-4B sometimes double-escapes newlines inside the JSON `write_file` argument. When the literal `\n` sequences make a `.py` file fail to compile, `write_file` converts the ones *outside* string literals and tells the model it did. The note is visible in the trace.
- **Missing modules.** A `ModuleNotFoundError` from `run_python` gets a hint that only the standard library is installed.

## Observed runs (Qwen3-4B-Instruct-2507, 4-bit, M2)

Small-model runs vary. These three were recorded while building the harness:

1. **No escape repair.** The model wrote scripts with escaped newlines, hit `SyntaxError` and `pandas` imports, and looped until the 20-step cap. Validation failed because `out/summary.json` was missing.
2. **Repair and hint added.** The run finished in 9 steps, but the script wrote `summary.json` to the workspace **root**. Validation failed. The trace shows the write attributed to `#16 run_python`.
3. **Fork of run 2.** It forked from the checkpoint before `#14 write_file` with *"Write the outputs to out/summary.json and out/report.md…"*. Qwen re-planned, fixed its script, and **validation passed** at $2191.19. The parent run is unchanged.

Run 2 in the dashboard: the upstream slice of the misplaced `summary.json` leads to `#16 run_python`, then the script `process.py`, then `#14 write_file`. The file's content is correct; only its path was wrong.

![Failed Qwen run: upstream slice of the misplaced summary.json](../../docs/img/qwen-failed-slice.png)

Run 3, the fork, passes validation with the revised instruction shown:

![Forked Qwen run passing validation](../../docs/img/qwen-fork-passed.png)

## Limitations

- Empty directories are not versioned, so a fork's workspace lacks empty dirs that existed at the checkpoint. The task asks the agent to create `out/` itself.
- `run_python` executes model-written code on the host. The only safeguards are a timeout and the workspace as the current directory, which is fine for a local demo but is not a sandbox.
