import argparse
import json
import os
from pathlib import Path

from .core import Fact, Source, augment, chat_model, dedupe, extract
from .store import Store


def print_rows(rows):
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(prog="factloom")
    parser.add_argument("--db", default=os.getenv("FACTLOOM_DB", "factloom.db"))
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("pending", help="Review queued submissions and similar assertions")
    for action in ("accept", "reject"):
        actions.add_parser(action).add_argument("id")
    server = actions.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    actions.add_parser("augment").add_argument("file", type=Path)
    p = actions.add_parser("extract")
    p.add_argument("file", type=Path)
    p.add_argument("--scope", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--locator", required=True)
    p.add_argument("--condition", default="")
    p.add_argument("--edition", default="")
    p.add_argument("--kind", choices=("book", "manual", "other"), default="other")
    p.add_argument("--license", default="")
    p.add_argument("--model", default=os.getenv("FACTLOOM_MODEL"))
    p.add_argument("--url", default=os.getenv("MODEL_URL", "http://127.0.0.1:11434/v1"))
    args = parser.parse_args()
    if args.action == "serve":
        import uvicorn
        from .app import create_app
        uvicorn.run(create_app(args.db), host=args.host, port=args.port)
    elif args.action == "augment":
        with args.file.open(encoding="utf-8") as lines:
            print_rows(augment(Fact.model_validate_json(line) for line in lines if line.strip()))
    elif args.action == "extract":
        if not args.model:
            parser.error("Pass --model or set FACTLOOM_MODEL")
        source = Source(title=args.title, locator=args.locator, kind=args.kind,
                        edition=args.edition, license=args.license)
        model = chat_model(args.url, args.model, os.getenv("MODEL_KEY", ""))
        facts = extract(args.file.read_text(encoding="utf-8"), source, args.scope, model, args.condition)
        print_rows(f.model_dump() for f in dedupe(facts))
    elif args.action == "pending":
        print_rows(Store(args.db).pending())
    elif not Store(args.db).review(args.id, args.action == "accept"):
        parser.error("Unknown or already reviewed ID")


if __name__ == "__main__":
    main()
