"""Manage one background prediction loop per local Desktop chat."""

import argparse
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import prediction_loop as auto


def current(server, tid):
    return server.call("thread/turns/list", threadId=tid, limit=1, sortDirection="desc")["data"][0]


def worker(args, marker):
    def check():
        if not marker.exists() or marker.read_text() != args.token:
            raise RuntimeError("Stopped")
        if time.time() >= args.deadline:
            raise RuntimeError("Time limit reached")

    server = auto.Server()
    try:
        auto.initialize(server)
        print("Waiting for invoking reply", flush=True)
        while True:
            check()
            turn = current(server, args.resume)
            if turn["id"] != args.source:
                raise RuntimeError("Thread changed before first prediction")
            if turn["status"] == "completed":
                break
            if turn["status"] == "failed":
                raise RuntimeError("Invoking turn failed")
            time.sleep(2)
        print("Sampling native predictions", flush=True)
        auto.desktop(server, args, check, args.source)
    finally:
        server.close()
        if marker.exists() and marker.read_text() == args.token:
            marker.unlink()


def duration(seconds):
    for scale, unit in ((3600, "hour"), (60, "minute"), (1, "second")):
        if seconds % scale == 0:
            count = seconds // scale
            return f"{count} {unit}{'s' if count != 1 else ''}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "status", "stop", "worker"])
    parser.add_argument("--turns", dest="max_turns", type=int)
    parser.add_argument("--timeout", type=int)
    parser.add_argument("--source")
    parser.add_argument("--token")
    parser.add_argument("--deadline", type=float)
    args = parser.parse_args()
    turns_label = " (default)" if args.max_turns is None else ""
    time_label = " (default)" if args.timeout is None else ""
    if args.max_turns is None:
        args.max_turns = 5
    if args.timeout is None:
        args.timeout = 1800
    tid = os.environ.get("CODEX_THREAD_ID")
    if not tid or str(uuid.UUID(tid)) != tid:
        parser.error("Run in the target local Codex Desktop chat")
    if min(args.max_turns, args.timeout) < 1:
        parser.error("Turns and timeout must be positive")
    args.resume = tid
    root = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "codex-prediction-loop-runs"
    root.mkdir(mode=0o700, exist_ok=True)
    marker = root / (tid + ".active")
    log = root / (tid + ".log")
    if args.action == "worker":
        worker(args, marker)
    elif args.action == "stop":
        marker.unlink(missing_ok=True)
        print("Stopped future predictions. Check Desktop for already queued messages.")
    elif args.action == "status":
        print("Armed" if marker.exists() else "Inactive")
        if log.exists():
            print(log.read_text(encoding="utf-8", errors="replace")[-800:])
    else:
        server = auto.Server()
        try:
            auto.initialize(server)
            source = current(server, tid)["id"]
        finally:
            server.close()
        token = uuid.uuid4().hex
        try:
            with marker.open("x") as handle:
                handle.write(token)
        except FileExistsError:
            raise RuntimeError("Loop already armed. Use status or stop first.") from None
        cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "worker",
               "--source", source, "--token", token, "--deadline", str(time.time() + args.timeout),
               "--turns", str(args.max_turns), "--timeout", str(args.timeout)]
        try:
            with log.open("wb") as output:
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=output,
                                        stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
                                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError:
            marker.unlink(missing_ok=True)
            raise
        noun = "prediction" if args.max_turns == 1 else "predictions"
        print(f"Prediction loop started. Up to {args.max_turns} {noun}{turns_label} "
              f"or {duration(args.timeout)}{time_label}, whichever comes first. "
              "Stops early if no prediction is available.")
        print(f"PID {proc.pid}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, IndexError) as exc:
        sys.exit(str(exc))
