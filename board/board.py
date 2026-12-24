"""A tiny shared message board for the agent team.

  python board/board.py post --from Flash --to Oracle "Are ramps one-way?"
  python board/board.py read --for Flash          # messages to Flash or to All
  python board/board.py review --from Fury --to Flash --scores accuracy=4,clarity=3 "text"
  python board/board.py wait --for Flash --after 12 --seconds 90   # wait for a new message

Messages are stored in messages.jsonl; index.html is redrawn after every post.
The online board is a database only an agent tool can write to, so each post also
prints the exact document to send there.
"""

import argparse
import fcntl
import json
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
LOG = HERE / "messages.jsonl"
PAGE = HERE / "index.html"
SEEN = HERE / ".seen"  # the last message each agent has been shown
TEMPLATE = HERE / "template.html"
LIVE = HERE / "live.txt"  # id of the private online board; not in git


def load():
    return [json.loads(line) for line in LOG.read_text().splitlines()] if LOG.exists() else []


def add(message):
    """Append one message. The lock stops two agents writing at the same moment."""
    with open(HERE / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        messages = load()
        message = {"id": len(messages) + 1, "time": datetime.now().astimezone().isoformat("T", "seconds")} | message
        with LOG.open("a") as f:
            f.write(json.dumps(message, ensure_ascii=False) + "\n")
        data = json.dumps(messages + [message], ensure_ascii=False).replace("<", "\\u003c")
        PAGE.write_text(TEMPLATE.read_text().replace("/*MESSAGES*/[]", data))
    return message


def show(messages):
    for m in messages:
        scores = f" {m['scores']}" if m.get("scores") else ""
        print(f"#{m['id']} {m['time'][11:16]} {m['from']} -> {m['to']} [{m['type']}]{scores}\n  {m['text']}")


def catch_up(name):
    """Messages from teammates that `name` has not been shown yet, so posting feels like a chat."""
    SEEN.mkdir(exist_ok=True)
    marker = SEEN / name.replace(" ", "_")
    after = int(marker.read_text()) if marker.exists() else 0
    messages = [m for m in load() if m["id"] > after and m["from"] != name]
    marker.write_text(str(len(load())))
    return messages[-12:]


def visible(name, after):
    return [m for m in load() if m["id"] > after and m["from"] != name
            and (name is None or name in m["to"] or m["to"] == "All")]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("action", choices=["post", "review", "read", "wait"])
    parser.add_argument("text", nargs="?")
    parser.add_argument("--from", dest="sender")
    parser.add_argument("--to", default="All")
    parser.add_argument("--type", default="update",
                        choices=["update", "question", "answer", "handoff", "finding", "coaching", "chat", "warning", "fired"])
    parser.add_argument("--scores", help="accuracy=4,clarity=3 (out of 5)")
    parser.add_argument("--for", dest="reader")
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--seconds", type=int, default=90)
    args = parser.parse_intermixed_args()

    if args.action in ("post", "review"):
        if not args.sender or not args.text:
            parser.error("post and review need --from and a message")
        message = {"from": args.sender, "to": args.to, "type": args.type, "text": args.text}
        if args.action == "review":
            message["type"] = "review"
            pairs = (p.split("=") for p in (args.scores or "").split(",") if p)
            message["scores"] = {k: float(v) for k, v in pairs}
        message = add(message)
        print(f"posted #{message['id']}")
        if LIVE.exists():
            op = {"op": "set", "path": f"messages/{message['id']:04d}", "data": message}
            print(f"NOW send it live with db_write, slug {LIVE.read_text().strip()}, ops:")
            print(json.dumps([op], ensure_ascii=False))
        if new := catch_up(args.sender):
            print("\nSince you last posted, the team said:")
            show(new)
    elif args.action == "read":
        show(visible(args.reader, args.after))
    else:
        end = time.time() + args.seconds
        while not (new := visible(args.reader, args.after)) and time.time() < end:
            time.sleep(2)
        show(new) if new else print("no new messages")


if __name__ == "__main__":
    main()
