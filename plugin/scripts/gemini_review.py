"""Stream a Gemini review through Grok Build CLI. Only publish a completed review."""

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys


def stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def review(args):
    command = [
        "grok", "--model", "gemini-4-neon", "--reasoning-effort", "high",
        "--output-format", "stream-json", "--include-partial-messages",
        "--no-memory", "--no-subagents", "--disable-web-search",
        "--prompt-file", str(args.brief.resolve()),
    ]
    if args.worktree:
        command += ["--sandbox", "enabled", "--permission-mode", "auto"]
    else:
        command += ["--tools", "Read,Glob,Grep", "--permission-mode", "dontAsk"]

    def timeout(signum, frame):
        raise TimeoutError(f"Gemini idle for {args.idle_seconds}s without a stream event")

    signal.signal(signal.SIGALRM, timeout)
    process = subprocess.Popen(command, cwd=args.workspace, stdout=subprocess.PIPE,
                               stdin=subprocess.DEVNULL, start_new_session=True)
    model = None
    result = None
    try:
        signal.alarm(args.idle_seconds)
        for line in process.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                raise ValueError("Invalid Grok event")
            kind = event["type"]
            if kind == "error" or event.get("is_error"):
                raise ValueError("Grok reported an error. Check the event log")
            initialized = kind == "system" and event.get("subtype") == "init"
            if initialized:
                model = event.get("model", "")
                if model != "gemini-4-neon":
                    raise ValueError(f"Unexpected Grok model: {model}")
            if kind == "result":
                result = event.get("result")
                if event.get("subtype") != "success" or not isinstance(result, str) or not result.strip():
                    raise ValueError("Missing or unsuccessful Gemini result")
            if initialized or kind in {"thinking", "assistant", "tool_call", "result"}:
                signal.alarm(args.idle_seconds)
        status = process.wait()
    finally:
        signal.alarm(0)
        if process.returncode is None:
            stop_group(process)
        process.stdout.close()
    if status:
        raise ValueError(f"Grok exited with status {status}")
    if not model or not result:
        raise ValueError("Incomplete Gemini stream: missing model or result")
    args.result.write_text(result, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle-seconds", type=int, default=300)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--brief", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--worktree", action="store_true", help="Allow sandboxed worktree edits")
    args = parser.parse_args()
    if args.idle_seconds < 1:
        parser.error("--idle-seconds must be positive")
    if not args.brief.is_file() or args.result.exists():
        parser.error("Use an existing brief and a fresh result path")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        review(args)
    except TimeoutError as error:
        parser.exit(124, f"{error}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Gemini review interrupted\n")


if __name__ == "__main__":
    main()
