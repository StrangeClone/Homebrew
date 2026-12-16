"""rules_engine MCP server: runs a Homebrew RPG session on the homebrew_rules library.

Usage::

    python server.py [--profile play|author] [--campaign ID] [--campaigns-dir DIR]
                     [--data-dir DIR] [--settings-dir DIR]

``play`` (default) has the table tools; ``author`` adds campaign setup and downtime tools.
The engine rolls every die (seeded, logged), does every calculation and writes every change to the
campaign folder (``Homebrew/campaigns/<id>``), with an event log that ``undo`` can revert.
"""
from __future__ import annotations

import argparse
import atexit
import sys

import session
from author_tools import AUTHOR_TOOLS
from play_tools import PLAY_TOOLS

INSTRUCTIONS = """Rules engine for the Homebrew RPG. The engine rolls all dice, does all arithmetic and saves all \
state: never compute modifiers, HP, DCs or outcomes yourself, call a tool and narrate its "summary".
Start with open_campaign (no id lists campaigns): it starts a session and returns a brief of the story so far. \
Keep the story memory up to date with story: mark beats and encounters as they happen, record NPC, faction, \
thread and fact changes, recall details on demand, and end_session with a short recap. Creature ids look like kasaa or bandit#2; groups: party, \
encounter, all. Fights: encounter(start) -> on each turn attack / cast_spell / check -> encounter(next) -> \
encounter(end). Use adjust for narrative damage, healing and conditions, rest for rests, clock for time, \
lookup for rules. A result with needs_ruling means the rules don't define it: decide, then repeat the call \
with the ruling (e.g. attack damage="1d6"). did_you_mean lists close names."""

AUTHOR_NOTE = """ Author tools: new_campaign, adventure (plan, activate and close adventures: close one after \
a session ends with the adventure over), create_creature, instantiate_template, party, award_xp, advance, \
learn_spell, undo, validate, roll."""


def build_server(profile: str = "play"):
    from mcp.server.fastmcp import FastMCP

    tools = PLAY_TOOLS + (AUTHOR_TOOLS if profile == "author" else [])
    mcp = FastMCP("Rules engine", instructions=INSTRUCTIONS + (AUTHOR_NOTE if profile == "author" else ""))
    for fn in tools:
        mcp.tool()(fn)
    return mcp


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Homebrew RPG rules engine MCP server")
    parser.add_argument("--profile", choices=("play", "author"), default="play")
    parser.add_argument("--campaign", help="campaign id to open at start")
    parser.add_argument("--campaigns-dir", help="folder of campaign folders (default Homebrew/campaigns)")
    parser.add_argument("--data-dir", help="core rules data (default Homebrew/core/data)")
    parser.add_argument("--settings-dir", help="settings folder (default Homebrew/settings)")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    session.configure(session.Session(args.campaigns_dir, args.data_dir, args.settings_dir))
    atexit.register(lambda: session.current().close())
    if args.campaign:
        try:
            session.current().open(args.campaign)
        except Exception as err:  # keep serving: open_campaign can still fix it
            print(f"could not open campaign '{args.campaign}': {err}", file=sys.stderr)
    build_server(args.profile).run()


if __name__ == "__main__":
    main()
