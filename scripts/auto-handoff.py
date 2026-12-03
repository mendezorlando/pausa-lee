#!/usr/bin/env python3
"""Automatic handoff on compaction, without interrupting the task.

  PreCompact  -> its stdout becomes the instructions for the compaction summary:
                 it asks for the shape of /pausa (Decided, Touched, In progress,
                 Next step, Do not repeat). The compaction itself writes it, so
                 there is no extra model call.
  PostCompact -> receives that summary (compact_summary) and saves it where
                 /pausa would have written it (pause-name.py: thread title + date,
                 in its folder), with «# title» on the first line for /lee.

Only the <summary> is kept: the <analysis> block is the compaction's draft
(measured: 9 of 14 KB). With no resolvable title it writes nothing, like /pausa
with UNKNOWN. It never blocks: on any error it exits 0.

Headless sessions (`claude -p` and the SDKs: entrypoint `sdk-*`) write
nothing. Nobody will /lee there, and another tool's task (for instance a
Plodot «encargo», which carries its own title) would leave a handoff in the
user's project under the task's name, even when the task may only read:
hooks run outside its permissions. Interactive sessions (`cli`,
`claude-desktop`) are unaffected.
"""
import json, os, re, sys, importlib.util
from datetime import datetime

NAME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pause-name.py")

INSTRUCTIONS = """Write the summary as a handoff to resume cold, in the conversation's language, with these sections in this order (in Spanish the headings are Decidido, Tocado, A medias, Siguiente paso and No repetir, and «Nada» for nothing in progress):
## Decided — decisions that need not be discussed again, one line each (include the user's answers and approvals, in their words when it matters).
## Touched — files modified or created, with relative path and what was done; commits with their hash.
## In progress — only what is incomplete and the exact point where it stopped, one bullet each; if nothing, «Nothing».
## Next step — a single imperative sentence.
## Do not repeat — paths ruled out and why.
Rules: numbers and paths, not adjectives; every sentence must make sense without this conversation; keep the user's standing instructions and pending requests; no filler."""


def clean(s):
    s = re.sub(r"<analysis>.*?</analysis>", "", s, flags=re.S)
    m = re.search(r"<summary>(.*?)(?:</summary>|$)", s, flags=re.S)
    return (m.group(1) if m else s).strip()


def namer():
    spec = importlib.util.spec_from_file_location("pause_name", NAME)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def headless(path):
    """True if the transcript's first `entrypoint` is `sdk-*` (`claude -p`, the SDKs)."""
    try:
        with open(path, errors="replace") as f:
            for l in f:
                m = re.search(r'"entrypoint"\s*:\s*"([^"]*)"', l)
                if m:
                    return m.group(1).startswith("sdk")
    except OSError:
        pass
    return False


def save(d):
    summary = clean(d.get("compact_summary") or "")
    if not summary:
        return
    if d.get("cwd"):
        os.chdir(d["cwd"])   # folder() matches against the project's handoffs
    m = namer()
    path = d.get("transcript_path")
    if not path or not os.path.isfile(path):
        path = m.transcript(d.get("session_id"))
    if path and headless(path):
        return
    t = m.title(path) if path else ""
    s = m.slug(t) if t else ""
    if not s:
        return
    dest = os.path.join(m.folder(t), f"{s}-{datetime.now():%Y-%m-%d}.md")
    body = f"# {t}\n\n_Automatic handoff on compaction ({datetime.now():%Y-%m-%d %H:%M})._\n\n{summary}\n"
    tmp = f"{dest}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(body)
    os.replace(tmp, dest)


def first(d):
    """True only for the first copy of this hook in this compaction.

    The plugin and a personal copy (or the plugin installed twice) may both be
    registered: without this, the summary would get the instructions twice.
    All copies share the marker dir; os.O_EXCL makes the claim atomic, and a
    marker older than 120 s is stale (the next compaction)."""
    import time
    dir_ = os.path.expanduser("~/.claude/.auto-handoff")
    os.makedirs(dir_, exist_ok=True)
    mark = os.path.join(dir_, f"{d.get('session_id') or 'x'}.{d.get('hook_event_name')}")
    try:
        if time.time() - os.path.getmtime(mark) > 120:
            os.remove(mark)
    except OSError:
        pass
    try:
        os.close(os.open(mark, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        return False


def main():
    d = json.load(sys.stdin)
    ev = d.get("hook_event_name")
    if not first(d):
        return
    if ev == "PreCompact":
        extra = (d.get("custom_instructions") or "").strip()
        print(INSTRUCTIONS + (f"\nAlso: {extra}" if extra else ""))
    elif ev == "PostCompact":
        save(d)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
