#!/usr/bin/env python3
"""Connect Four: a community game for a GitHub profile README.

Visitors play by opening an issue whose title is exactly `print|<column>`,
where <column> is 1-7. A GitHub Action runs this script, drops the piece,
rewrites the README section between markers, and closes the issue.

This file has no third-party dependencies. GitHub API calls go through `gh`
when available; tests exercise the pure functions only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Literal, Optional
from urllib.parse import quote

COLS = 7
ROWS = 6
RED = "red"
YELLOW = "yellow"
Color = Literal["red", "yellow"]
TITLE_MOVE = re.compile(r"^print\|([1-7])$")
TITLE_PREFIX = re.compile(r"^print\|")
START_MARK = "<!-- print-bed:start -->"
END_MARK = "<!-- print-bed:end -->"
DEFAULT_REPO = "Nicolas-Cilia/Nicolas-Cilia"

# Classic digital Connect Four toy palette (Y8 / Hasbro-style).
# The board is a self-contained royal-blue rack so it reads on both
# light and dark GitHub themes.
FRAME_BLUE = "#1A66C4"
FRAME_BLUE_DARK = "#0D4A9C"
FRAME_BLUE_DEEP = "#0A3A7C"
FRAME_BLUE_DEEPER = "#072E64"
FRAME_BLUE_LIGHT = "#3D86DC"
FRAME_BLUE_TOP = "#1657B0"
FOOT_BLUE = "#154E9E"
HOLE_FILL = "#E8EAED"
HOLE_INNER = "#B4B9C4"
RED_FILL = "#E53935"
RED_EDGE = "#B71C1C"
RED_HI = "#FFCDD2"
YELLOW_FILL = "#FFD54F"
YELLOW_EDGE = "#F9A825"
YELLOW_HI = "#FFF8E1"
LABEL = "#FFFFFF"


@dataclass
class Outcome:
    """Result of trying to apply an issue title to the current state."""

    kind: Literal["ignored", "invalid", "played", "won", "draw"]
    comment: str = ""
    changed: bool = False
    column: Optional[int] = None
    color: Optional[str] = None
    winner: Optional[str] = None


def empty_board() -> list[list[str]]:
    """7 columns, each a bottom-to-top list of colors (length 0-6)."""
    return [[] for _ in range(COLS)]


def new_state(game_number: int = 1) -> dict:
    return {
        "game_number": game_number,
        "board": empty_board(),
        "turn": RED,
        "moves": [],
        "wins": {RED: 0, YELLOW: 0, "draw": 0},
        "last_finished": None,
    }


def other(color: str) -> str:
    return YELLOW if color == RED else RED


def parse_issue_title(title: str) -> tuple[Literal["move", "near_miss", "ignore"], Optional[int]]:
    """Classify an issue title.

    - move: exact `print|1` … `print|7` (whitespace trimmed)
    - near_miss: starts with `print|` but is not a valid column
    - ignore: anything else (do not comment or close)
    """
    cleaned = (title or "").strip()
    m = TITLE_MOVE.match(cleaned)
    if m:
        return "move", int(m.group(1))
    if TITLE_PREFIX.match(cleaned):
        return "near_miss", None
    return "ignore", None


def drop(board: list[list[str]], column: int, color: str) -> list[list[str]]:
    """Return a new board with `color` dropped into `column` (1-7).

    Raises ValueError if the column is full or out of range.
    """
    if column < 1 or column > COLS:
        raise ValueError(f"Column {column} is off the bed. Use 1–7.")
    col = board[column - 1]
    if len(col) >= ROWS:
        raise ValueError(f"Column {column} is already stacked to the top.")
    new_board = [list(c) for c in board]
    new_board[column - 1] = col + [color]
    return new_board


def cell_at(board: list[list[str]], col: int, row: int) -> Optional[str]:
    """col and row are 0-based; row 0 is the bottom of the bed."""
    if col < 0 or col >= COLS or row < 0 or row >= ROWS:
        return None
    column = board[col]
    if row >= len(column):
        return None
    return column[row]


def winner_of(board: list[list[str]]) -> Optional[str]:
    """Return red/yellow if four are connected, else None."""
    directions = ((1, 0), (0, 1), (1, 1), (1, -1))
    for col in range(COLS):
        for row in range(ROWS):
            color = cell_at(board, col, row)
            if not color:
                continue
            for dx, dy in directions:
                if all(cell_at(board, col + dx * i, row + dy * i) == color for i in range(4)):
                    return color
    return None


def board_full(board: list[list[str]]) -> bool:
    return all(len(col) >= ROWS for col in board)


def open_columns(board: list[list[str]]) -> list[int]:
    return [i + 1 for i, col in enumerate(board) if len(col) < ROWS]


def apply_move(state: dict, title: str, actor: str) -> tuple[dict, Outcome]:
    """Pure state transition. Does not touch the filesystem or GitHub."""
    kind, column = parse_issue_title(title)
    if kind == "ignore":
        return state, Outcome(kind="ignored")
    if kind == "near_miss":
        return state, Outcome(
            kind="invalid",
            comment=(
                f"Hey @{actor}, I only read issue titles like `print|3` "
                "(a column number from 1 to 7). This one didn't match, "
                "so I didn't touch the board. Close and try a drop link from the README?"
            ),
        )

    assert column is not None
    color = state["turn"]
    try:
        board = drop(state["board"], column, color)
    except ValueError as exc:
        return state, Outcome(
            kind="invalid",
            column=column,
            color=color,
            comment=f"Hey @{actor}, I couldn't drop that disc: {exc} Try another column?",
        )

    new_state_data = json.loads(json.dumps(state))  # deep copy via JSON
    new_state_data["board"] = board
    new_state_data["moves"] = list(state["moves"]) + [
        {"column": column, "color": color, "by": actor}
    ]

    win = winner_of(board)
    if win:
        new_state_data["wins"][win] = new_state_data["wins"].get(win, 0) + 1
        finished = {
            "game_number": state["game_number"],
            "winner": win,
            "drops": len(new_state_data["moves"]),
            "last_by": actor,
            "last_column": column,
        }
        # Keep the winning bed visible until we seed the next game in render?
        # Auto-reset so the README stays playable, but remember the result.
        next_game = new_state(game_number=state["game_number"] + 1)
        next_game["wins"] = new_state_data["wins"]
        next_game["last_finished"] = finished
        label = "Red" if win == RED else "Yellow"
        comment = (
            f"Nice drop, @{actor}! {label} just connected four in a row "
            f"on game #{state['game_number']} (column {column}). "
            f"I cleared the board for game #{next_game['game_number']} — Red starts."
        )
        return next_game, Outcome(
            kind="won",
            changed=True,
            column=column,
            color=color,
            winner=win,
            comment=comment,
        )

    if board_full(board):
        new_state_data["wins"]["draw"] = new_state_data["wins"].get("draw", 0) + 1
        finished = {
            "game_number": state["game_number"],
            "winner": "draw",
            "drops": len(new_state_data["moves"]),
            "last_by": actor,
            "last_column": column,
        }
        next_game = new_state(game_number=state["game_number"] + 1)
        next_game["wins"] = new_state_data["wins"]
        next_game["last_finished"] = finished
        comment = (
            f"@{actor} packed the last slot — game #{state['game_number']} is a draw, "
            f"board cleared. Red starts game #{next_game['game_number']}."
        )
        return next_game, Outcome(
            kind="draw",
            changed=True,
            column=column,
            color=color,
            comment=comment,
        )

    new_state_data["turn"] = other(color)
    nxt = "Red" if new_state_data["turn"] == RED else "Yellow"
    here = "Red" if color == RED else "Yellow"
    comment = (
        f"Dropped a {here.lower()} disc in column {column} for @{actor}. "
        f"{nxt} is up next — grab a column from the README."
    )
    return new_state_data, Outcome(
        kind="played",
        changed=True,
        column=column,
        color=color,
        comment=comment,
    )


def issue_url(repo: str, column: int) -> str:
    title = quote(f"print|{column}")
    body = quote(
        f"Drop a disc in column {column}.\n\n"
        "You don't need to edit this page. Click Submit / Create to open the issue. "
        "A GitHub Action will place the piece, update the README, and close the issue."
    )
    return f"https://github.com/{repo}/issues/new?title={title}&body={body}"


def sample_midgame_board() -> list[list[str]]:
    """A recognizable mid-game position used only for README previews.

    Red has just dropped (8 discs to Yellow's 7), and nobody has four in a row.
    The live game starts empty; this is never written to game/state.json.
    """
    return [
        [RED, RED],
        [YELLOW, RED],
        [RED, YELLOW, YELLOW],
        [RED, YELLOW, RED, YELLOW],
        [YELLOW],
        [RED, RED],
        [YELLOW],
    ]


def render_board_svg(board: list[list[str]]) -> str:
    """Classic upright Connect Four toy (display only — links live in the markdown)."""
    width, height = 700, 640
    fx, fy = 80.0, 30.0
    fw, fh = 540.0, 498.0
    corner = 26.0
    top_rail = 58.0
    bot_rail = 52.0
    side = 36.0
    play_x = fx + side
    play_y = fy + top_rail
    play_w = fw - 2 * side
    play_h = fh - top_rail - bot_rail
    cell_w = play_w / COLS
    cell_h = play_h / ROWS
    hole_r = min(cell_w, cell_h) * 0.38
    foot_drop = 80.0
    fy_b = fy + fh

    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="Connect Four board">',
        "<defs>",
        # Frame: bright royal blue with a slightly darker base and a lighter top edge.
        '<linearGradient id="cf-frame" x1="0" y1="0" x2="0" y2="1">',
        '  <stop offset="0%" stop-color="#2B7DE0"/>',
        '  <stop offset="10%" stop-color="#1A66C4"/>',
        '  <stop offset="100%" stop-color="#1458AE"/>',
        "</linearGradient>",
        '<linearGradient id="cf-foot" x1="0" y1="0" x2="0" y2="1">',
        '  <stop offset="0%" stop-color="#1A66C4"/>',
        '  <stop offset="100%" stop-color="#0D4A9C"/>',
        "</linearGradient>",
        # Soft shadow that reads on a light page without a harsh outline on dark.
        '<linearGradient id="cf-shadow" x1="0" y1="0" x2="0" y2="1">',
        '  <stop offset="0%" stop-color="#07224A" stop-opacity="0.28"/>',
        '  <stop offset="100%" stop-color="#07224A" stop-opacity="0.05"/>',
        "</linearGradient>",
        "</defs>",
        # Grounding shadow under the feet.
        f'<ellipse cx="{fx + fw / 2:.1f}" cy="{fy_b + foot_drop - 6:.1f}" '
        f'rx="{fw / 2 + 18:.1f}" ry="16" fill="url(#cf-shadow)"/>',
        # Angled stand legs at the bottom corners.
        (
            f'<path d="M {fx + 16:.1f} {fy_b - 4:.1f} '
            f'L {fx - 30:.1f} {fy_b + foot_drop:.1f} '
            f'L {fx + 108:.1f} {fy_b + foot_drop:.1f} '
            f'L {fx + 124:.1f} {fy_b - 4:.1f} Z" '
            f'fill="url(#cf-foot)" stroke="{FRAME_BLUE_DEEP}" stroke-width="2" '
            f'stroke-linejoin="round"/>'
        ),
        (
            f'<path d="M {fx + fw - 16:.1f} {fy_b - 4:.1f} '
            f'L {fx + fw + 30:.1f} {fy_b + foot_drop:.1f} '
            f'L {fx + fw - 108:.1f} {fy_b + foot_drop:.1f} '
            f'L {fx + fw - 124:.1f} {fy_b - 4:.1f} Z" '
            f'fill="url(#cf-foot)" stroke="{FRAME_BLUE_DEEP}" stroke-width="2" '
            f'stroke-linejoin="round"/>'
        ),
        # A light edge on each foot so the stand reads as plastic, not a flat cutout.
        (
            f'<path d="M {fx + 22:.1f} {fy_b - 2:.1f} L {fx + 118:.1f} {fy_b - 2:.1f}" '
            f'stroke="{FRAME_BLUE_LIGHT}" stroke-width="2.5" stroke-linecap="round" opacity="0.55"/>'
        ),
        (
            f'<path d="M {fx + fw - 118:.1f} {fy_b - 2:.1f} L {fx + fw - 22:.1f} {fy_b - 2:.1f}" '
            f'stroke="{FRAME_BLUE_LIGHT}" stroke-width="2.5" stroke-linecap="round" opacity="0.55"/>'
        ),
        # Darker rim sitting just behind the face (gives the top/side edge).
        (
            f'<rect x="{fx - 6:.1f}" y="{fy - 6:.1f}" width="{fw + 12:.1f}" '
            f'height="{fh + 12:.1f}" rx="{corner + 4:.1f}" fill="{FRAME_BLUE_DEEP}"/>'
        ),
        # Main face.
        (
            f'<rect x="{fx:.1f}" y="{fy:.1f}" width="{fw:.1f}" height="{fh:.1f}" '
            f'rx="{corner:.1f}" fill="url(#cf-frame)"/>'
        ),
        # Slightly darker top lip / rim.
        (
            f'<path d="M {fx:.1f} {fy + 28:.1f} '
            f'L {fx:.1f} {fy + corner:.1f} '
            f'Q {fx:.1f} {fy:.1f} {fx + corner:.1f} {fy:.1f} '
            f'L {fx + fw - corner:.1f} {fy:.1f} '
            f'Q {fx + fw:.1f} {fy:.1f} {fx + fw:.1f} {fy + corner:.1f} '
            f'L {fx + fw:.1f} {fy + 28:.1f} Z" fill="{FRAME_BLUE_DARK}"/>'
        ),
        # Thin highlight along the top edge so the rim reads as plastic, not flat.
        (
            f'<path d="M {fx + 14:.1f} {fy + 5:.1f} '
            f'L {fx + fw - 14:.1f} {fy + 5:.1f}" '
            f'stroke="{FRAME_BLUE_LIGHT}" stroke-width="3" stroke-linecap="round" '
            f'opacity="0.75"/>'
        ),
    ]

    # Entry slots along the top rail — a classic Connect Four cue.
    slot_w = hole_r * 1.7
    slot_h = 16.0
    slot_cy = fy + 28.0
    for col in range(COLS):
        sx = play_x + (col + 0.5) * cell_w
        parts.append(
            f'<rect x="{sx - slot_w / 2:.1f}" y="{slot_cy - slot_h / 2:.1f}" '
            f'width="{slot_w:.1f}" height="{slot_h:.1f}" rx="{slot_h / 2:.1f}" '
            f'fill="{FRAME_BLUE_DEEPER}" stroke="{FRAME_BLUE_DEEP}" stroke-width="1.5"/>'
        )

    # Holes, bottom row at the bottom of the rack.
    for row_from_top in range(ROWS):
        row = ROWS - 1 - row_from_top
        for col in range(COLS):
            x = play_x + (col + 0.5) * cell_w
            y = play_y + (row_from_top + 0.5) * cell_h
            color = cell_at(board, col, row)
            # Recessed darker-blue ring / inner shadow around every hole.
            parts.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{hole_r + 5.6:.1f}" fill="{FRAME_BLUE_DEEP}"/>'
            )
            parts.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{hole_r + 2.4:.1f}" fill="{FRAME_BLUE_DEEPER}"/>'
            )
            if color == RED:
                parts.append(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{hole_r:.1f}" '
                    f'fill="{RED_FILL}" stroke="{RED_EDGE}" stroke-width="2.2"/>'
                )
                parts.append(
                    f'<ellipse cx="{x - hole_r * 0.32:.1f}" cy="{y - hole_r * 0.38:.1f}" '
                    f'rx="{hole_r * 0.38:.1f}" ry="{hole_r * 0.22:.1f}" '
                    f'fill="{RED_HI}" opacity="0.7"/>'
                )
            elif color == YELLOW:
                parts.append(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{hole_r:.1f}" '
                    f'fill="{YELLOW_FILL}" stroke="{YELLOW_EDGE}" stroke-width="2.2"/>'
                )
                parts.append(
                    f'<ellipse cx="{x - hole_r * 0.32:.1f}" cy="{y - hole_r * 0.38:.1f}" '
                    f'rx="{hole_r * 0.38:.1f}" ry="{hole_r * 0.22:.1f}" '
                    f'fill="{YELLOW_HI}" opacity="0.8"/>'
                )
            else:
                # Flat light-gray holes; the dark blue ring does the recessed work
                # so empty slots don't read as white tokens.
                parts.append(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{hole_r:.1f}" fill="{HOLE_FILL}"/>'
                )
                parts.append(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{hole_r - 0.8:.1f}" fill="none" '
                    f'stroke="{HOLE_INNER}" stroke-width="1.6" opacity="0.55"/>'
                )
                # Thin shadow tucked under the top of the ring.
                r_arc = hole_r - 1.2
                parts.append(
                    f'<path d="M {x - r_arc * 0.72:.1f} {y - r_arc * 0.7:.1f} '
                    f'A {r_arc:.1f} {r_arc:.1f} 0 0 1 {x + r_arc * 0.72:.1f} {y - r_arc * 0.7:.1f}" '
                    f'fill="none" stroke="{FRAME_BLUE_DEEPER}" stroke-width="2.4" '
                    f'stroke-linecap="round" opacity="0.35"/>'
                )

    # Column labels 1–7 on the bottom lip, white so they hold up on both themes.
    font = "ui-sans-serif, system-ui, Segoe UI, Helvetica, Arial, sans-serif"
    label_y = fy + fh - bot_rail / 2 + 7
    for col in range(COLS):
        x = play_x + (col + 0.5) * cell_w
        parts.append(
            f'<text x="{x:.1f}" y="{label_y:.1f}" text-anchor="middle" '
            f'font-family="{font}" font-size="22" font-weight="700" '
            f'fill="{LABEL}">{col + 1}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _format_move(move: dict) -> str:
    who = move.get("by") or "someone"
    color = "Red" if move.get("color") == RED else "Yellow"
    return f"{color} col {move['column']} (@{who})"


def render_section(state: dict, repo: str) -> str:
    """Markdown between the print-bed markers, including the marker lines."""
    turn = "Red" if state["turn"] == RED else "Yellow"
    wins = state.get("wins") or {}
    red_w = wins.get(RED, 0)
    yellow_w = wins.get(YELLOW, 0)
    draws = wins.get("draw", 0)
    last = state.get("last_finished")
    bits = []
    if last:
        if last.get("winner") == "draw":
            bits.append(
                f"Last game ended in a draw after {last['drops']} drops."
            )
        else:
            label = "Red" if last["winner"] == RED else "Yellow"
            bits.append(
                f"Last game: {label} connected four "
                f"(@{last['last_by']}, column {last['last_column']})."
            )
    recent = state.get("moves") or []
    if recent:
        bits.append("Recent: " + " · ".join(_format_move(m) for m in recent[-5:]))
    bits.append(
        f"Game #{state['game_number']} — Red {red_w} · Yellow {yellow_w} · draws {draws}."
    )
    status_line = " ".join(bits)

    # Use HTML anchors: GitHub does not process markdown inside block-level HTML.
    drop_links = []
    for col in range(1, COLS + 1):
        if col in open_columns(state["board"]):
            drop_links.append(
                f'<a href="{issue_url(repo, col)}"><strong>{col}</strong></a>'
            )
        else:
            drop_links.append(f"<s>{col}</s>")
    links = " · ".join(drop_links)

    body = f"""{START_MARK}
## Connect Four

**{turn} to drop.** Click a column, submit the issue, and the bot drops your disc.

<div align="center">
  <img src="assets/print-bed.svg" alt="Connect Four board" width="460" />
</div>

<p align="center">{links}</p>

{status_line}
{END_MARK}
"""
    return body


def replace_section(readme: str, section: str) -> str:
    """Replace or append the marked Connect Four section."""
    start = readme.find(START_MARK)
    end = readme.find(END_MARK)
    section = section.strip() + "\n"
    if start == -1 and end == -1:
        if readme and not readme.endswith("\n"):
            readme += "\n"
        return readme + "\n" + section
    if start == -1 or end == -1 or end < start:
        raise ValueError("README has a broken print-bed marker pair.")
    end += len(END_MARK)
    # Leave a blank line between the block and whatever follows it.
    rest = readme[end:].lstrip("\n")
    if rest:
        return readme[:start] + section + "\n" + rest
    return readme[:start] + section


def load_state(path: Path) -> dict:
    if not path.exists():
        return new_state()
    data = json.loads(path.read_text())
    # tolerate a missing board
    if "board" not in data:
        data = new_state()
    return data


def write_outputs(changed: bool, processed: bool) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if not out:
        return
    with open(out, "a", encoding="utf-8") as fh:
        fh.write(f"changed={'true' if changed else 'false'}\n")
        fh.write(f"processed={'true' if processed else 'false'}\n")


def gh_comment_and_close(repo: str, number: str, body: str, close: bool) -> None:
    if not os.environ.get("GITHUB_TOKEN"):
        return
    subprocess.run(
        [
            "gh",
            "issue",
            "comment",
            number,
            "--repo",
            repo,
            "--body",
            body,
        ],
        check=True,
    )
    if close:
        subprocess.run(
            [
                "gh",
                "issue",
                "close",
                number,
                "--repo",
                repo,
                "--reason",
                "completed",
                "--comment",
                "Closing the drop request.",
            ],
            check=True,
        )


def cmd_render(args: argparse.Namespace) -> int:
    root = Path(args.root)
    state = load_state(root / args.state)
    board = sample_midgame_board() if getattr(args, "sample", False) else state["board"]
    svg = render_board_svg(board)
    svg_path = root / args.svg
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(svg)
    if not getattr(args, "svg_only", False):
        section = render_section(state, args.repo)
        readme_path = root / args.readme
        readme = readme_path.read_text() if readme_path.exists() else ""
        readme_path.write_text(replace_section(readme, section))
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    root = Path(args.root)
    title = args.title if args.title is not None else os.environ.get("ISSUE_TITLE", "")
    actor = args.actor if args.actor is not None else os.environ.get("ISSUE_ACTOR", "visitor")
    number = args.issue if args.issue is not None else os.environ.get("ISSUE_NUMBER", "")
    repo = args.repo
    state_path = root / args.state
    readme_path = root / args.readme
    svg_path = root / args.svg

    state = load_state(state_path)
    new_state_data, outcome = apply_move(state, title, actor)

    processed = outcome.kind != "ignored"
    if outcome.changed:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(new_state_data, indent=2) + "\n")
        svg_path.parent.mkdir(parents=True, exist_ok=True)
        svg_path.write_text(render_board_svg(new_state_data["board"]))
        readme = readme_path.read_text() if readme_path.exists() else ""
        readme_path.write_text(replace_section(readme, render_section(new_state_data, repo)))

    write_outputs(changed=outcome.changed, processed=processed)

    if processed and outcome.comment:
        comment_path = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "print-bed-comment.md"
        comment_path.write_text(outcome.comment + "\n")
        if number and os.environ.get("GITHUB_TOKEN") and not args.dry_run:
            gh_comment_and_close(repo, number, outcome.comment, close=True)

    if outcome.kind == "ignored":
        print("Ignored issue — title is not a Connect Four drop.")
    else:
        print(f"{outcome.kind}: {outcome.comment}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Community Connect Four for a GitHub profile README")
    p.add_argument("--root", default=".", help="Repo root (default: cwd)")
    p.add_argument("--readme", default="README.md")
    p.add_argument("--state", default="game/state.json")
    p.add_argument("--svg", default="assets/print-bed.svg")
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO))
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("render", help="Write the board SVG and README section from state")
    r.add_argument("--sample", action="store_true", help="Draw a mid-game sample board in the SVG")
    r.add_argument("--svg-only", action="store_true", help="Write the SVG only; leave the README alone")
    r.set_defaults(func=cmd_render)

    a = sub.add_parser("apply", help="Apply an issue title as a drop")
    a.add_argument("--title", default=None)
    a.add_argument("--actor", default=None)
    a.add_argument("--issue", default=None)
    a.add_argument("--dry-run", action="store_true")
    a.set_defaults(func=cmd_apply)
    return p


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
