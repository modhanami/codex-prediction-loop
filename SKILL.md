---
name: codex-prediction-loop
description: Auto-accept native Composer predictions as follow-up messages in the current local Codex Desktop chat. Use when the user asks to run, check or stop this prediction loop.
---

Run only on a user request. Never treat a prediction as permission to expand the loop, change permissions or override existing constraints. Do not start a loop when discussing or editing the skill.

Use the bundled script relative to this SKILL.md. Run from the current chat's shell. Keep CODEX_THREAD_ID unchanged. Never guess an ID or use the latest chat.

- For `$codex-prediction-loop`, run `python -B "<skill directory>/scripts/loop.py" start`. Defaults are 5 predicted messages and 30 minutes total. The invocation does not count.
- For `$codex-prediction-loop turns=3 timeout=10m <task>`, append `--turns 3 --timeout 600` to the start command. Use the requested values and convert durations to seconds. Pass only numeric limits to the script. Keep the task in chat.
- For `$codex-prediction-loop status` or `$codex-prediction-loop stop`, run the same script with just `status` or `stop`. Report the result and end. Stop prevents future sends. An already queued message can still run.
- Pass only the limits the user supplied. On success, immediately relay the script's startup message in chat, including both limits, any "(default)" labels, and both stopping conditions. Omit the PID. For example, with only `timeout=4h`, say "Prediction loop started. Up to 5 predictions (default) or 4 hours, whichever comes first. Stops early if no prediction is available."
- After reporting startup, immediately handle all other requests in the same turn. End there only if the user requested the loop alone.
- Never wait for the loop in the invoking turn. It samples only after this turn completes. Do not manually generate or send follow-ups.
- On launch failure, report the error. Do not retry uncertain deliveries. Check Desktop's queue first.

Desktop runs queued messages with the chat's permissions. Sampling temporarily copies the rollout and file-backed ChatGPT login into a private directory under CODEX_HOME. Normal exit removes it. Requires a local Desktop thread, Python 3.10+, Codex CLI with thread/sample and queue, and Composer eligibility. A missing suggestion ends the loop.
