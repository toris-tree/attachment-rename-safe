#!/usr/bin/env python3
import argparse, datetime as dt
from pathlib import Path


def today_path():
    d = dt.datetime.now().strftime('%Y-%m-%d')
    return Path(f'/home/tori/.openclaw/workspace/memory/{d}.md')


def ensure_section(text: str, header: str) -> str:
    if header in text:
        return text
    return text.rstrip() + f"\n\n{header}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--actions', required=True)
    ap.add_argument('--changes', required=True)
    ap.add_argument('--outcome', required=True)
    ap.add_argument('--decision', required=True)
    ap.add_argument('--next', dest='next_step', required=True)
    args = ap.parse_args()

    p = today_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    txt = p.read_text(encoding='utf-8') if p.exists() else f"# {dt.datetime.now().strftime('%Y-%m-%d')}\n"
    txt = ensure_section(txt, '## Task Ledger (Compacted)')

    ts = dt.datetime.now().strftime('%H:%M')
    block = (
        f"\n### {ts}\n"
        f"- Task: {args.task}\n"
        f"- Actions: {args.actions}\n"
        f"- Changes: {args.changes}\n"
        f"- Outcome: {args.outcome}\n"
        f"- Decision: {args.decision}\n"
        f"- Next: {args.next_step}\n"
    )
    p.write_text(txt.rstrip() + block + '\n', encoding='utf-8')
    print('OK')


if __name__ == '__main__':
    main()
