#!/usr/bin/env python3
"""Unit tests for Connect Four game logic and README rendering."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from print_bed import (
    COLS,
    RED,
    RED_FILL,
    END_MARK,
    ROWS,
    START_MARK,
    YELLOW,
    YELLOW_FILL,
    apply_move,
    board_full,
    cell_at,
    drop,
    empty_board,
    load_state,
    new_state,
    open_columns,
    parse_issue_title,
    replace_section,
    render_board_svg,
    render_section,
    winner_of,
)


class ParseTitleTests(unittest.TestCase):
    def test_valid_columns(self):
        for n in range(1, 8):
            kind, col = parse_issue_title(f"print|{n}")
            self.assertEqual(kind, "move")
            self.assertEqual(col, n)

    def test_strips_whitespace(self):
        kind, col = parse_issue_title("  print|4\n")
        self.assertEqual((kind, col), ("move", 4))

    def test_near_misses(self):
        for title in ("print|8", "print|0", "print|42", "print|three", "print|", "print| 3"):
            kind, col = parse_issue_title(title)
            self.assertEqual(kind, "near_miss", title)
            self.assertIsNone(col)

    def test_unrelated_titles_are_ignored(self):
        for title in ("", "Hello", "bug: printer", "PRINT|3", "print-3", "feat: add game"):
            kind, col = parse_issue_title(title)
            self.assertEqual(kind, "ignore", title)
            self.assertIsNone(col)


class BoardTests(unittest.TestCase):
    def test_drop_stacks_from_the_bottom(self):
        board = empty_board()
        board = drop(board, 3, RED)
        board = drop(board, 3, YELLOW)
        self.assertEqual(cell_at(board, 2, 0), RED)
        self.assertEqual(cell_at(board, 2, 1), YELLOW)
        self.assertIsNone(cell_at(board, 2, 2))

    def test_full_column_raises(self):
        board = empty_board()
        for i in range(ROWS):
            board = drop(board, 1, RED if i % 2 == 0 else YELLOW)
        with self.assertRaises(ValueError):
            drop(board, 1, RED)

    def test_out_of_range_raises(self):
        board = empty_board()
        with self.assertRaises(ValueError):
            drop(board, 0, RED)
        with self.assertRaises(ValueError):
            drop(board, 8, RED)

    def test_horizontal_win(self):
        board = empty_board()
        for col in range(1, 5):
            board = drop(board, col, RED)
        self.assertEqual(winner_of(board), RED)

    def test_vertical_win(self):
        board = empty_board()
        for _ in range(4):
            board = drop(board, 2, YELLOW)
        self.assertEqual(winner_of(board), YELLOW)

    def test_diagonal_up_right_win(self):
        board = empty_board()
        # Build a rising red diagonal: cols 1-4.
        board = drop(board, 1, RED)
        board = drop(board, 2, YELLOW)
        board = drop(board, 2, RED)
        board = drop(board, 3, YELLOW)
        board = drop(board, 3, YELLOW)
        board = drop(board, 3, RED)
        board = drop(board, 4, YELLOW)
        board = drop(board, 4, YELLOW)
        board = drop(board, 4, YELLOW)
        board = drop(board, 4, RED)
        self.assertEqual(winner_of(board), RED)

    def test_diagonal_up_left_win(self):
        board = empty_board()
        # Rising yellow diagonal toward the left: (4,0),(3,1),(2,2),(1,3)
        board = drop(board, 4, YELLOW)
        board = drop(board, 3, RED)
        board = drop(board, 3, YELLOW)
        board = drop(board, 2, RED)
        board = drop(board, 2, RED)
        board = drop(board, 2, YELLOW)
        board = drop(board, 1, RED)
        board = drop(board, 1, RED)
        board = drop(board, 1, RED)
        board = drop(board, 1, YELLOW)
        self.assertEqual(winner_of(board), YELLOW)

    def test_no_winner_on_empty_or_short_run(self):
        board = empty_board()
        self.assertIsNone(winner_of(board))
        for col in range(1, 4):
            board = drop(board, col, RED)
        self.assertIsNone(winner_of(board))

    DRAW_BOARD = [
        ["red", "yellow", "red", "yellow", "yellow", "red"],
        ["red", "yellow", "red", "yellow", "red", "yellow"],
        ["yellow", "red", "red", "yellow", "red", "yellow"],
        ["yellow", "red", "yellow", "red", "yellow", "red"],
        ["red", "yellow", "yellow", "yellow", "red", "yellow"],
        ["red", "yellow", "red", "red", "yellow", "yellow"],
        ["red", "yellow", "yellow", "red", "red", "red"],
    ]

    def test_draw_detection(self):
        board = [list(col) for col in self.DRAW_BOARD]
        self.assertTrue(board_full(board))
        self.assertIsNone(winner_of(board))


class ApplyMoveTests(unittest.TestCase):
    def test_ignore_does_not_mutate(self):
        state = new_state()
        after, out = apply_move(state, "random issue", "alice")
        self.assertEqual(out.kind, "ignored")
        self.assertFalse(out.changed)
        self.assertEqual(after, state)
        self.assertEqual(out.comment, "")

    def test_near_miss_is_invalid_with_comment(self):
        state = new_state()
        after, out = apply_move(state, "print|9", "alice")
        self.assertEqual(out.kind, "invalid")
        self.assertFalse(out.changed)
        self.assertIn("print|3", out.comment)
        self.assertIn("@alice", out.comment)
        self.assertEqual(after["board"], state["board"])

    def test_valid_drop_flips_turn(self):
        state = new_state()
        after, out = apply_move(state, "print|3", "alice")
        self.assertEqual(out.kind, "played")
        self.assertTrue(out.changed)
        self.assertEqual(after["board"][2], [RED])
        self.assertEqual(after["turn"], YELLOW)
        self.assertEqual(after["moves"][-1]["by"], "alice")
        self.assertIn("@alice", out.comment)

    def test_full_column_invalid(self):
        state = new_state()
        for i in range(ROWS):
            state, out = apply_move(state, "print|1", f"p{i}")
            self.assertIn(out.kind, ("played", "won", "draw"))
        # Column 1 is full (6 high). Next drop there is invalid.
        # After 6 drops the turn may have flipped; either way column is full.
        after, out = apply_move(state, "print|1", "zoe")
        self.assertEqual(out.kind, "invalid")
        self.assertFalse(out.changed)
        self.assertIn("stacked to the top", out.comment)

    def test_win_resets_board_and_counts(self):
        state = new_state()
        # Red plays 1,3,5,7 and yellow plays 2,4,6 — not a win yet.
        # Simpler: four red in a row on the bottom, yellow dropping elsewhere.
        # C:1, T:1 (stacked), C:2, T:1, C:3, T:1, C:4 wins.
        script = [
            ("print|1", "a"),
            ("print|1", "b"),
            ("print|2", "a"),
            ("print|1", "b"),
            ("print|3", "a"),
            ("print|1", "b"),
            ("print|4", "a"),
        ]
        for title, actor in script[:-1]:
            state, out = apply_move(state, title, actor)
            self.assertEqual(out.kind, "played", out.comment)
        state, out = apply_move(state, script[-1][0], script[-1][1])
        self.assertEqual(out.kind, "won")
        self.assertEqual(out.winner, RED)
        self.assertEqual(state["game_number"], 2)
        self.assertEqual(state["board"], empty_board())
        self.assertEqual(state["turn"], RED)
        self.assertEqual(state["wins"][RED], 1)
        self.assertEqual(state["last_finished"]["winner"], RED)
        self.assertIn("connected four", out.comment)

    def test_draw_resets_and_counts(self):
        state = new_state()
        board = [list(col) for col in BoardTests.DRAW_BOARD]
        # Leave the top of column 7 empty; that cell is red in the draw position.
        last = board[6].pop()
        self.assertEqual(last, RED)
        state["board"] = board
        state["turn"] = RED
        state, out = apply_move(state, "print|7", "finisher")
        self.assertEqual(out.kind, "draw", out.comment)
        self.assertEqual(state["wins"]["draw"], 1)
        self.assertEqual(state["game_number"], 2)
        self.assertEqual(state["board"], empty_board())
        self.assertIn("draw", out.comment)


class RenderTests(unittest.TestCase):
    def test_svg_has_forty_two_wells(self):
        svg = render_board_svg(empty_board())
        self.assertGreaterEqual(svg.count("<circle"), COLS * ROWS)
        self.assertIn('aria-label="Connect Four board"', svg)
        self.assertIn(RED_FILL, render_board_svg([[RED], [], [], [], [], [], []]))
        self.assertIn(YELLOW_FILL, render_board_svg([[YELLOW], [], [], [], [], [], []]))

    def test_section_uses_exact_title_in_links_and_markers(self):
        section = render_section(new_state(), "Nicolas-Cilia/Nicolas-Cilia")
        self.assertTrue(section.startswith(START_MARK))
        self.assertTrue(section.strip().endswith(END_MARK))
        self.assertIn("print%7C3", section)  # url-encoded print|3
        self.assertIn('<a href="https://github.com/Nicolas-Cilia/Nicolas-Cilia/issues/new?title=print%7C3', section)
        self.assertNotIn("**[", section)
        self.assertIn("issues/new?title=", section)
        self.assertIn("Red to drop", section)
        self.assertIn("assets/print-bed.svg", section)
        # No wide markdown table.
        self.assertNotIn("| --- |", section)

    def test_full_column_link_is_struck_through(self):
        state = new_state()
        state["board"][0] = [RED] * ROWS
        section = render_section(state, "Nicolas-Cilia/Nicolas-Cilia")
        self.assertIn("<s>1</s>", section)
        self.assertIn("print%7C2", section)

    def test_replace_section_appends_when_missing(self):
        readme = "# Hello\n\nIntro.\n"
        section = render_section(new_state(), "o/r")
        out = replace_section(readme, section)
        self.assertTrue(out.startswith("# Hello"))
        self.assertIn(START_MARK, out)
        self.assertIn(END_MARK, out)

    def test_replace_section_only_touches_markers(self):
        original = "AAA\n" + render_section(new_state(), "o/r") + "ZZZ\n"
        state, _ = apply_move(new_state(), "print|2", "mia")
        updated = replace_section(original, render_section(state, "o/r"))
        self.assertTrue(updated.startswith("AAA\n"))
        self.assertTrue(updated.endswith("ZZZ\n"))
        self.assertIn("print%7C2", updated)
        self.assertIn("Yellow to drop", updated)

    def test_broken_markers_raise(self):
        with self.assertRaises(ValueError):
            replace_section(f"{START_MARK}\nno end\n", "x")


class FileRoundTripTests(unittest.TestCase):
    def test_render_and_apply_via_cli_write_files(self):
        import print_bed as pb

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "game").mkdir()
            (root / "assets").mkdir()
            readme = root / "README.md"
            readme.write_text("# Nicolas\n\nv3 body stays here.\n")
            # Initial render
            rc = pb.main(
                [
                    "--root",
                    str(root),
                    "render",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue((root / "assets" / "print-bed.svg").exists())
            text = readme.read_text()
            self.assertTrue(text.startswith("# Nicolas"))
            self.assertIn("v3 body stays here.", text)
            self.assertIn(START_MARK, text)

            rc = pb.main(
                [
                    "--root",
                    str(root),
                    "apply",
                    "--title",
                    "print|5",
                    "--actor",
                    "sam",
                    "--dry-run",
                ]
            )
            self.assertEqual(rc, 0)
            state = json.loads((root / "game" / "state.json").read_text())
            self.assertEqual(state["board"][4], [RED])
            self.assertIn("Yellow to drop", readme.read_text())

            # Ignored title does not change state
            before = (root / "game" / "state.json").read_text()
            rc = pb.main(
                [
                    "--root",
                    str(root),
                    "apply",
                    "--title",
                    "please help",
                    "--actor",
                    "sam",
                    "--dry-run",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual((root / "game" / "state.json").read_text(), before)


if __name__ == "__main__":
    unittest.main()
