"""Submit native Codex predictions directly or through a Desktop thread's queue."""

import argparse
import http.client
import json
import os
import queue
import subprocess
import tempfile
import sys
import threading
import time
from pathlib import Path


def composer_config():
    home = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    tokens = json.loads((home / "auth.json").read_text(encoding="utf-8")).get("tokens") or {}
    if not tokens.get("access_token") or not tokens.get("account_id"):
        raise RuntimeError("Requires a file-backed Codex ChatGPT login")
    conn = http.client.HTTPSConnection("chatgpt.com", timeout=20)
    try:
        conn.request("GET", "/backend-api/wham/predictions/config", headers={
            "Authorization": "Bearer " + tokens["access_token"],
            "ChatGPT-Account-Id": tokens["account_id"],
            "Accept": "application/json",
        })
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Composer config returned HTTP {response.status}")
        config = json.load(response)
    finally:
        conn.close()
    if not config.get("is_enabled") or config.get("live_sample_rate") == 0:
        raise RuntimeError("Composer predictions disabled for this account")
    if not (config.get("prompt_with_schema") or "").strip():
        raise RuntimeError("Composer did not provide a prediction prompt with schema")
    return config


class Server:
    def __init__(self, cwd=None, **environment):
        self.events = queue.Queue()
        self.pending = []
        self.serial = 0
        self.proc = subprocess.Popen(
            ["codex", "app-server", "--stdio"], env={**os.environ, "RUST_LOG": "error", **environment},
            cwd=cwd, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True, encoding="utf-8")
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.proc.stdout:
            self.events.put(line)
        self.events.put(None)

    def send(self, **message):
        print(json.dumps(message), file=self.proc.stdin, flush=True)

    def wait(self, match, seconds):
        for i, event in enumerate(self.pending):
            if match(event):
                return self.pending.pop(i)
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise queue.Empty
                line = self.events.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                if remaining <= 0:
                    raise TimeoutError("Codex timed out")
                continue
            if line is None:
                raise RuntimeError("Codex app-server stopped")
            event = json.loads(line)
            method = event.get("method")
            if method and "id" in event:
                raise RuntimeError(f"Manual input required for {method}")
            if match(event):
                return event
            if method == "turn/completed":
                self.pending.append(event)
            elif method == "item/completed":
                item = event["params"]["item"]
                if item["type"] == "agentMessage":
                    print(item["text"], flush=True)

    def call(self, method, **params):
        self.serial += 1
        self.send(id=self.serial, method=method, params=params)
        event = self.wait(lambda e: e.get("id") == self.serial, 60)
        if "error" in event:
            if method == "thread/resume" and "already has an active writer" in event["error"]["message"]:
                raise RuntimeError("Another Codex client still holds this thread. "
                                   "Use --desktop to queue with that client's permissions. No prompt was sent.")
            raise RuntimeError(f"{method}: {event['error']['message']}")
        return event["result"]

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def latest(server, tid):
    turns = server.call("thread/turns/list", threadId=tid, limit=1, sortDirection="desc")["data"]
    if not turns or turns[0]["status"] != "completed":
        raise RuntimeError("Resume requires an idle thread with a completed last turn")
    return turns[0]["id"]


def predict(server, tid, source, config):
    result = server.call(
        "thread/sample", threadId=tid, expectedTurnId=source,
        prompt=config["prompt_with_schema"], model=config.get("prediction_model") or None,
        effort=config.get("prediction_reasoning_effort") or None,
        threadSource="composer_predictions", turnTrigger="composer_predictions",
        disableMcp=True, responsesapiClientMetadata={
            "prediction_source_thread_id": tid, "prediction_source_turn_id": source,
            "prediction_trigger": "live"})
    if result["sourceTurnId"] != source or not result["text"]:
        raise RuntimeError("Native prediction failed")
    prompt = json.loads(result["text"])["suggestion"]
    if prompt is not None and not isinstance(prompt, str):
        raise RuntimeError("Invalid Composer suggestion")
    return prompt


def initialize(server):
    server.call("initialize", clientInfo={"name": "prediction_loop", "version": "1.0"},
                capabilities={"experimentalApi": True})
    server.send(method="initialized")


def snapshot_prediction(server, tid, source, config):
    thread = server.call("thread/read", threadId=tid)["thread"]
    if thread["id"] != tid or not thread["path"]:
        raise RuntimeError("No local rollout for this thread")
    rollout = Path(thread["path"])
    home = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    with tempfile.TemporaryDirectory(prefix="codex-prediction-loop-", dir=home.resolve()) as folder:
        root = Path(folder)
        copied = root / "sessions" / rollout.name
        copied.parent.mkdir()
        data = rollout.read_bytes()
        if not data.endswith(b"\n") or latest(server, tid) != source:
            raise RuntimeError("Thread changed while taking snapshot")
        copied.write_bytes(data)
        for name in ("auth.json", "models_cache.json"):
            if (home / name).is_file():
                (root / name).write_bytes((home / name).read_bytes())
                (root / name).chmod(0o600)
        shadow = Server(cwd=folder, CODEX_HOME=folder, CODEX_SQLITE_HOME=folder)
        try:
            initialize(shadow)
            started = shadow.call("thread/resume", threadId=tid, path=str(copied),
                                  sandbox="read-only", approvalPolicy="never", excludeTurns=True)
            if started["thread"]["id"] != tid or started["modelProvider"] != "openai":
                raise RuntimeError("Unexpected snapshot thread or provider")
            if started["model"] in config.get("unsupported_models", []):
                raise RuntimeError("Unsupported Composer model")
            return predict(shadow, tid, source, config)
        finally:
            shadow.close()


def wait_for_reply(server, tid, source, prompt, timeout, check=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check:
            check()
        turns = server.call("thread/turns/list", threadId=tid, limit=2,
                            sortDirection="desc", itemsView="full")["data"]
        if turns and turns[0]["id"] != source:
            current = turns[0]
            if len(turns) != 2 or turns[1]["id"] != source:
                raise RuntimeError("Unexpected thread activity. Check Desktop queue.")
            if current["status"] == "completed":
                messages = [item["content"] for item in current["items"] if item["type"] == "userMessage"]
                if len(messages) != 1 or [part.get("text") for part in messages[0]] != [prompt]:
                    raise RuntimeError("Different message received. Check Desktop queue.")
                print(f"Desktop completed {current['id']}", flush=True)
                return current["id"]
            # A separate reader can report an unfinished Desktop rollout as interrupted.
            if current["status"] == "interrupted":
                path = server.call("thread/read", threadId=tid)["thread"]["path"]
                with Path(path).open("rb") as stream:
                    stream.seek(max(0, os.fstat(stream.fileno()).st_size - 65536))
                    aborted = any(b'turn_aborted' in line and current["id"].encode() in line
                                  for line in stream)
                if aborted:
                    raise RuntimeError("Desktop turn interrupted")
            elif current["status"] != "inProgress":
                raise RuntimeError("Desktop turn did not complete. Check Desktop queue.")
        time.sleep(2)
    raise TimeoutError("No confirmed Desktop reply. Message may still be queued. Check before retrying.")


def desktop(server, args, check=None, expected=None):
    tid = args.resume
    source = latest(server, tid)
    if expected and source != expected:
        raise RuntimeError("Thread changed before sampling")
    config = composer_config()
    for index in range(args.max_turns):
        if check:
            check()
        if server.call("thread/queue/list", threadId=tid, limit=1)["data"]:
            raise RuntimeError("Desktop queue already contains a message")
        prompt = snapshot_prediction(server, tid, source, config)
        if not prompt or not prompt.strip():
            print("No native prediction. Stopping.")
            return
        if latest(server, tid) != source or server.call("thread/queue/list", threadId=tid, limit=1)["data"]:
            raise RuntimeError("Thread or queue changed during prediction")
        if check:
            check()
        else:
            print(f"Queueing {index + 1}/{args.max_turns}: {prompt}", flush=True)
        try:
            subprocess.run(["codex", "queue", "--thread", tid, "--message", prompt],
                           check=True, timeout=30)
        except subprocess.SubprocessError:
            raise RuntimeError("Queue delivery uncertain. Check Desktop before retrying.") from None
        source = wait_for_reply(server, tid, source, prompt, args.timeout, check)
    print("Turn limit reached.")


def run(server, args):
    initialize(server)
    if args.desktop:
        return desktop(server, args)
    options = dict(model=args.model, sandbox=args.sandbox, approvalPolicy="never")
    if args.resume:
        source = latest(server, args.resume)
        started = server.call("thread/resume", threadId=args.resume, excludeTurns=True, **options)
        if started["thread"]["id"] != args.resume:
            raise RuntimeError("Unexpected resumed thread")
    else:
        started = server.call("thread/start", cwd=os.getcwd(), **options)
    tid = started["thread"]["id"]
    print(f"Thread {tid} | {started['model']} | {args.sandbox}", flush=True)
    if args.resume or args.max_turns > 1:
        config = composer_config()
        if started["modelProvider"] != "openai" or started["model"] in config.get("unsupported_models", []):
            raise RuntimeError("Unsupported Composer model or provider")
    for index in range(args.max_turns):
        prompt = args.prompt
        if args.resume or index:
            prompt = predict(server, tid, source, config)
            if not prompt or not prompt.strip():
                print("No native prediction. Stopping.")
                return
            if args.resume and latest(server, tid) != source:
                raise RuntimeError("Thread changed during prediction")
        print(f"Turn {index + 1}/{args.max_turns}: {prompt}", flush=True)
        turn = server.call("turn/start", threadId=tid, input=[{"type": "text", "text": prompt}])
        source = turn["turn"]["id"]
        done = server.wait(lambda e: e.get("method") == "turn/completed"
                           and e["params"]["threadId"] == tid
                           and e["params"]["turn"]["id"] == source, 1800)["params"]["turn"]
        if done["status"] != "completed":
            raise RuntimeError(f"Turn {done['status']}: {done.get('error')}")
    print("Turn limit reached.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", nargs="?")
    parser.add_argument("--resume", metavar="THREAD_ID", help="Predict from an existing local thread")
    parser.add_argument("--desktop", action="store_true", help="Queue with Desktop's model and permissions")
    parser.add_argument("--timeout", type=int, default=1800, help="Seconds per queued reply (default 1800)")
    parser.add_argument("--max-turns", type=int, default=2, help="New turns, including any initial prompt (default 2)")
    parser.add_argument("--model", help="Defaults to your configured Codex model")
    parser.add_argument("--sandbox", choices=["read-only", "workspace-write"], help="Direct mode defaults to read-only")
    args = parser.parse_args()
    if args.desktop and (not args.resume or args.sandbox or args.model or args.timeout < 1):
        parser.error("--desktop requires --resume and positive timeout, and inherits Desktop model and permissions")
    args.sandbox = args.sandbox or "read-only"
    if (args.max_turns < 1 or (args.resume is None) == (args.prompt is None)
            or not (args.resume or args.prompt or "").strip()):
        parser.error("Provide either a prompt or --resume THREAD_ID and a positive turn limit")
    server = Server()
    try:
        run(server, args)
    finally:
        server.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (KeyError, TypeError, http.client.HTTPException):
        sys.exit("Unexpected Codex or Composer response")
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(str(exc))
