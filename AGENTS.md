# AGENTS.md — hk11-custom-watchfaces

This checkout is the shipped tool (desktop GUI, TUI, CLI, probes) for the HK11
PRO-A watch. Protocol rules, evidence and the current hardware state live in the
**private workspace one level up** (`../AGENTS.md`); read it before changing
anything that touches the watch. The operator tooling (capture, preflight,
selftest) also lives there, not in this repo — it is deliberately unpublished.

## Ground rules for this repo

- `linux-senders/CONTRACT.md` is the interface. Changes to the session API go
  there first, with the result type, and every fake/stub implementing it is
  updated in the same pass — a new method missing from a test stub fails as what
  looks like a UI bug.
- Flat imports (`import hk11_protocol`) mean the package is NOT built as a wheel:
  `[tool.uv] package = false`, runtime deps listed, run with
  `uv sync` once then `uv run python linux-senders/<tool>.py`.
- Offline suite before any claim, with and without the venv:
  `python3 -m unittest discover -s linux-senders -v` and
  `uv run --offline python -m unittest discover -s linux-senders -v`.
  Report discovered / passed / skipped separately — a green run without textual
  does not mean the TUI tests ran.
- Graduating a probe into a shipped command is one commit and one doc set:
  `CONTRACT.md`, the CLI synopsis, the verified row in the protocol doc, and the
  README run line. A probe left in the working tree gets rewritten by the next
  session.
- Set repo-local `git config user.name/email` before the first commit on a fresh
  checkout; a failed author identity leaves work uncommitted and looks like done.
- Never commit captures, `.private-captures/`, or anything with message bodies,
  serials or Bluetooth addresses.

## Hardware

Any live run needs a separately authorised window, Wearfit stopped on the phone,
and post-run restoration (see `../AGENTS.md`). A submitted write is not an
observed effect; say which results still need a human eye.
