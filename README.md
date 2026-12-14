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

While waiting for a reply, the worker checks turn status **about every 2 seconds**. It requests **one prediction per completed turn** while the loop is active. The polling interval is fixed.

1. **Watch the current chat.** The skill reads `CODEX_THREAD_ID` and starts a background worker. The timer includes the wait for the first reply.
2. **Take a snapshot.** Once the reply finishes and the queue is empty, the worker copies the local chat history, `auth.json`, and any model cache into a temporary directory under `CODEX_HOME`. A separate Codex app-server opens the copy in a read-only sandbox. Desktop keeps control of the original thread.
3. **Request a prediction.** The worker calls `thread/sample` on the snapshot using your account's Composer settings. This fresh suggestion can differ from the one displayed in Desktop. The worker then closes the separate server and removes the snapshot. If Composer returns no suggestion, the loop stops without retrying.
4. **Queue the message.** The worker checks that the original turn is still the latest and the queue is still empty. If either check fails, it stops. Otherwise, it runs `codex queue --thread <thread-id> --message "<prediction>"`. Desktop processes the message in the original chat with that chat's permissions.
5. **Verify the reply.** The worker polls until Desktop finishes the next turn, then checks that its user message exactly matches the queued prediction. A mismatch stops the loop. If the turn and time limits allow, the worker takes a new snapshot and repeats.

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
