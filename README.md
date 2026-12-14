# codex-prediction-loop

> [!CAUTION]
> **Use at your own risk. This skill relies on internal, undocumented OpenAI APIs.** It uses your ChatGPT login to fetch Composer settings from `/backend-api/wham/predictions/config` and calls the experimental Codex app-server method `thread/sample`. OpenAI may change or remove these interfaces without notice, which could break the loop or change its behavior.
>
> This skill sends AI-generated predictions as real user messages without asking you to review them. Codex can act on a suggestion you never intended, including editing files or running commands with your chat's permissions.
>
> Start with one turn in a disposable, read-only workspace. Keep approvals enabled and watch the queue. **Stopping the loop does not cancel work already queued or running.**
>
> Each prediction uses model quota. Sampling temporarily copies your chat history and `auth.json` under `CODEX_HOME`. A crash or forced shutdown can leave sensitive files behind. Never share those files.

Let Codex Desktop suggest and send the next message in your current chat. Set a turn limit and a timer. No thread ID required.

## Try one turn

After installation, paste this into a local Codex Desktop chat.

```text
$codex-prediction-loop turns=1 timeout=5m Show me Python sorted() on [9, 2, 6]. Next we'll try descending order. Text only, no tools.
```

Codex answers the initial request. If Composer predicts a follow-up, the worker queues it and waits for Desktop to answer. A missing prediction ends the loop. The initial request does not count toward the turn limit.

| Type in the same chat | Effect |
| --- | --- |
| `$codex-prediction-loop` | Allow up to 5 follow-ups over 30 minutes |
| `$codex-prediction-loop turns=3 timeout=10m` | Allow up to 3 follow-ups over 10 minutes |
| `$codex-prediction-loop status` | Show worker status and recent log output |
| `$codex-prediction-loop stop` | Stop future predictions once Codex processes the command |

## Install

Check [OpenAI's Composer predictions guide](https://help.openai.com/en/articles/20001601-composer-predictions) for eligible plans, supported models, and how to enable predictions in Codex Desktop.

You need Git, Python 3.10+ available as `python`, and a local Codex Desktop chat with Composer predictions enabled. The CLI must be on PATH as `codex` and support `thread/sample` and `codex queue`. Sign in with a ChatGPT account using file-backed credentials. API-key-only and keychain-only logins do not work.

**Windows PowerShell**

```powershell
$codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { "$HOME/.codex" }
git clone https://github.com/modhanami/codex-prediction-loop.git "$codexHome/skills/codex-prediction-loop"
```

**macOS and Linux**

```sh
git clone https://github.com/modhanami/codex-prediction-loop.git "${CODEX_HOME:-$HOME/.codex}/skills/codex-prediction-loop"
```

Open a fresh Desktop chat and type `$codex-prediction-loop status`. If the skill is missing, restart Desktop. To update, run `git pull --ff-only` inside the installed directory.

## How it works

1. The skill reads `CODEX_THREAD_ID` and starts a background worker. The timer starts at launch, including time spent on the first reply.
2. After the reply finishes, the worker loads a temporary snapshot into a separate read-only Codex app-server. Desktop keeps ownership of the original thread.
3. The worker requests a fresh sample using your account's Composer configuration. The result can differ from the suggestion visible in Desktop.
4. It checks the original turn and queue, sends the prediction through `codex queue`, and waits for a matching completed reply before repeating.

## Limits and recovery

- **Unofficial integration.** Tested on Windows with Codex CLI 0.177.3. Other platforms are unverified. Desktop or CLI changes can break sampling or queue pickup.
- **One loop per chat.** Avoid typing while the worker is sending. It checks for changes, but checking and sending are separate operations. Run only one copy of the skill or any similar automation.
- **Timeouts and crashes.** Check Desktop's queue and recent replies before restarting. A queued message may still run. If status stays armed after a crash, use the stop command to clear the marker.
- **Local files.** The default home is `~/.codex`. Worker logs and markers live under `codex-prediction-loop-runs/` in that home. Temporary snapshot folders use the prefix `codex-prediction-loop-`. After a crash, inspect leftovers privately before removing them. Keep the runs directory.
- **Uninstall.** Stop active loops, check queued messages, then remove the installed skill directory.

## Tests

Run `python -B -m unittest discover -s tests -v` from the repository root. The tests use simulated responses and do not send messages.

## Credits

The snapshot and queue approach was inspired by [Martin Prince Loop](https://github.com/turtlesoupy/martin-prince-loop). This is an independent project and is not affiliated with OpenAI.
