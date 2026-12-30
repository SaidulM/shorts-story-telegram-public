"""Prepare sanitized state locally from a private, quiesced predecessor.
Never run with the source directory inside the public repository. No network.
Raw private state is read only; output contains only approved redacted fields.
"""
import argparse
import json
import os
import sys
from pathlib import Path

try:
    from . import public_state
except ImportError:
    import public_state

def migrate(values,key):
    return {
        "identity.json":public_state.identity(key),
        "youtube_processed.json":public_state.youtube_ledger(values["youtube_processed.json"],key,migration=True),
        "content_ledger.json":public_state.content_ledger(values["content_ledger.json"],migration=True),
        "source_cooldown.json":public_state.cooldown(values.get("source_cooldown.json",{}),source=True),
        "telegram_cooldown.json":public_state.cooldown(values.get("telegram_cooldown.json",{})),
    }

def main(argv=None):
    parser=argparse.ArgumentParser(description="Generate a redacted state snapshot offline")
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args(argv)
    try:
        src=args.source.resolve(); dest=args.output.resolve()
        if src==dest or src in dest.parents or dest in src.parents or dest.exists():
            raise ValueError("Use a fresh output directory separate from private input")
        key=os.environ.get("STATE_HASH_KEY","")
        values={}
        for name in ("youtube_processed.json","content_ledger.json","source_cooldown.json","telegram_cooldown.json"):
            p=src/name
            if p.exists(): values[name]=json.loads(p.read_text(encoding="utf-8"))
        output=migrate(values,key)
        dest.mkdir(parents=True,exist_ok=False)
        for name,record in output.items():
            (dest/name).write_text(json.dumps(record,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print("Redacted state snapshot prepared; review output before committing.")
        return 0
    except (ValueError,TypeError,KeyError,OSError):
        print("Migration refused: missing or unsafe state/configuration. No private data printed.",file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
