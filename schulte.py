#!/usr/bin/env python3
"""Terminal Schulte grid: character-drawn, mouse clicks, timer."""

import argparse
import os
import random
import re
import select
import shutil
import sys
import termios
import time
import tty

CELL_W = 5
CELL_H = 1

SGR_MOUSE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
X10_MOUSE = re.compile(rb"\x1b\[M(.)(.)(.)", re.S)
CSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z~]")
SS3 = re.compile(rb"\x1bO.")

MOUSE_ON = "\x1b[?1000h\x1b[?1006h"
MOUSE_OFF = "\x1b[?1006l\x1b[?1000l"

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DONE = "\x1b[2;32m"
RIGHT = "\x1b[1;30;42m"
WRONG = "\x1b[1;97;41m"


class Game:
    def __init__(self, n):
        self.n = n
        self.total = n * n
        self.cells = list(range(1, self.total + 1))
        random.shuffle(self.cells)
        self.next = 1
        self.errors = 0
        self.started = None
        self.finished = None
        self.flash = None

    def click(self, index, now):
        if index is None or self.finished is not None:
            return
        if self.started is None:
            self.started = now
        if self.cells[index] == self.next:
            self.next += 1
            self.flash = (index, now + 0.15, True)
            if self.next > self.total:
                self.finished = now
        else:
            self.errors += 1
            self.flash = (index, now + 0.35, False)

    def elapsed(self, now):
        if self.started is None:
            return 0.0
        end = now if self.finished is None else self.finished
        return end - self.started


def board_size(n):
    return n * CELL_W + n + 1, n * CELL_H + n + 1


def min_size(n):
    bw, bh = board_size(n)
    return max(bw + 2, 40), bh + 7


def layout(n, size):
    rows, cols = size
    bw, bh = board_size(n)
    return max(1, (cols - bw) // 2 + 1), max(4, (rows - bh) // 2)


def cell_pos(n, left, top, index):
    row, col = divmod(index, n)
    return top + 1 + row * (CELL_H + 1), left + 1 + col * (CELL_W + 1)


def cell_at(n, left, top, x, y):
    cx, cy = x - left, y - top
    if cx < 0 or cy < 0:
        return None
    col, rx = divmod(cx, CELL_W + 1)
    row, ry = divmod(cy, CELL_H + 1)
    if rx == 0 or ry == 0 or col >= n or row >= n:
        return None
    return row * n + col


def frame_lines(n):
    bar = "─" * CELL_W
    blank = " " * CELL_W
    top = "┌" + "┬".join([bar] * n) + "┐"
    mid = "├" + "┼".join([bar] * n) + "┤"
    bot = "└" + "┴".join([bar] * n) + "┘"
    row = "│" + "│".join([blank] * n) + "│"
    lines = [top]
    for i in range(n):
        lines.append(row)
        lines.append(mid if i < n - 1 else bot)
    return lines


def render(game, size, now, clear):
    n = game.n
    bh = board_size(n)[1]
    rows, cols = size
    need_cols, need_rows = min_size(n)
    out = ["\x1b[2J"] if clear else []
    if cols < need_cols or rows < need_rows:
        out.append("\x1b[HTerminal too small, resize to at least %d cols x %d rows"
                   % (need_cols, need_rows))
        return "".join(out)

    left, top = layout(n, size)
    done = game.next - 1
    status = "Time %6.2f s   %d/%d   Errors %d" % (
        game.elapsed(now), done, game.total, game.errors)
    if game.finished is None:
        footer = "Click 1 → %d in order" % game.total
    else:
        footer = BOLD + "Done! Time %.2f s   Errors %d" % (
            game.elapsed(now), game.errors) + RESET

    out.append("\x1b[1;%dH%sSchulte Grid %d×%d%s" % (left, BOLD, n, n, RESET))
    out.append("\x1b[2;%dH\x1b[K%s" % (left, status))
    for i, line in enumerate(frame_lines(n)):
        out.append("\x1b[%d;%dH%s" % (top + i, left, line))
    for index, num in enumerate(game.cells):
        row, col = cell_pos(n, left, top, index)
        if game.flash and game.flash[0] == index and now < game.flash[1]:
            style = RIGHT if game.flash[2] else WRONG
        elif game.cells[index] < game.next:
            style = DONE
        else:
            style = ""
        out.append("\x1b[%d;%dH%s%s%s" % (row, col, style, str(num).center(CELL_W), RESET))
    out.append("\x1b[%d;%dH\x1b[K%s" % (top + bh, left, footer))
    out.append("\x1b[%d;%dH\x1b[K%s" % (top + bh + 1, left, "r restart   q quit"))
    return "".join(out)


def parse(buf):
    """Split raw input into events; return (events, bytes not parsed yet)."""
    events = []
    i = 0
    while i < len(buf):
        if buf[i] != 0x1B:
            events.append(("key", chr(buf[i])))
            i += 1
            continue
        m = SGR_MOUSE.match(buf, i)
        if m:
            events.append(("mouse", int(m[1]), int(m[2]), int(m[3]), m[4] == b"M"))
            i = m.end()
            continue
        m = X10_MOUSE.match(buf, i)
        if m:
            button = m[1][0] - 32
            events.append(("mouse", button, m[2][0] - 32, m[3][0] - 32, (button & 3) != 3))
            i = m.end()
            continue
        m = CSI.match(buf, i) or SS3.match(buf, i)
        if m:
            i = m.end()
            continue
        if len(buf) - i < 16:
            break
        i += 1
    return events, buf[i:]


def terminal_size():
    try:
        size = os.get_terminal_size(sys.stdout.fileno())
        return size.lines, size.columns
    except OSError:
        size = shutil.get_terminal_size()
        return size.lines, size.columns


def main():
    parser = argparse.ArgumentParser(description="Terminal Schulte grid (mouse driven)")
    parser.add_argument("-n", "--size", type=int, default=5, help="grid size, default 5")
    args = parser.parse_args()
    if not 2 <= args.size <= 9:
        parser.error("size must be between 2 and 9")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.exit("Run this in an interactive terminal")

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    game = Game(args.size)
    buf = b""
    stale = 0
    last_size = None
    force_clear = True
    quit_requested = False
    try:
        tty.setcbreak(fd)
        sys.stdout.write(MOUSE_ON + "\x1b[?25l")
        while True:
            now = time.monotonic()
            size = terminal_size()
            clear = force_clear or size != last_size
            last_size = size
            force_clear = False
            sys.stdout.write(render(game, size, now, clear))
            sys.stdout.flush()

            ready, _, _ = select.select([fd], [], [], 0.05)
            if ready:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                buf += chunk
                stale = 0
            elif buf:
                stale += 1
                if stale >= 3:
                    buf = b""
            else:
                stale = 0

            events, buf = parse(buf)
            for ev in events:
                if ev[0] == "key":
                    if ev[1] in "qQ":
                        quit_requested = True
                    elif ev[1] in "rR":
                        game = Game(args.size)
                        force_clear = True
                elif ev[0] == "mouse" and ev[4] and ev[1] == 0:
                    need_cols, need_rows = min_size(game.n)
                    rows, cols = size
                    if cols >= need_cols and rows >= need_rows:
                        left, top = layout(game.n, size)
                        game.click(cell_at(game.n, left, top, ev[2], ev[3]), time.monotonic())
            if quit_requested:
                break
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write(MOUSE_OFF + "\x1b[?25h" + "\n")
        sys.stdout.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
    if game.finished is not None:
        print("Time %.2f s   Errors %d" % (game.elapsed(game.finished), game.errors))


if __name__ == "__main__":
    main()
