"""Tile-based Pac-Man rules: maze, buffered turns, and ghost personalities.

The browser never decides collisions, scoring, or ghost targets. It only draws
snapshots from this module and sends key names back.
"""

from __future__ import annotations

import math
import random
import threading
from dataclasses import dataclass

TICK_RATE = 60
PAC_SPEED = 7.6
GHOST_SPEED = 7.1
FRIGHT_SPEED = 4.2
EATEN_SPEED = 15.0
CATCH_DISTANCE = 0.62

# Up, left, down, right — classic tie-break order.
DIRS = ((0, -1), (-1, 0), (0, 1), (1, 0))
DIR_NAMES = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}
PREF = {d: i for i, d in enumerate(DIRS)}

# Original layout inspired by the arcade maze, not a copied ROM map.
# '#' wall, '.' pellet, 'o' power pellet, '-' ghost door, ' ' empty floor.
MAZE = [
    "############################",
    "#............##............#",
    "#.####.#####.##.#####.####.#",
    "#o####.#####.##.#####.####o#",
    "#.####.#####.##.#####.####.#",
    "#..........................#",
    "#.####.##.########.##.####.#",
    "#.####.##.########.##.####.#",
    "#......##....##....##......#",
    "######.#####.##.#####.######",
    "######.#####.##.#####.######",
    "######.##..........##.######",
    "######.##.###--###.##.######",
    "######.##.#      #.##.######",
    "..........#      #..........",
    "######.##.#      #.##.######",
    "######.##.########.##.######",
    "######.##..........##.######",
    "######.#####.##.#####.######",
    "#............##............#",
    "#.####.#####.##.#####.####.#",
    "#.####.#####.##.#####.####.#",
    "#o..##................##..o#",
    "###.##.##.########.##.##.###",
    "#......##....##....##......#",
    "#.####.#####.##.#####.####.#",
    "#.####.##.########.##.####.#",
    "#......##....##....##......#",
    "#.##########.##.##########.#",
    "#..........................#",
    "############################",
]

PAC_START = (14, 22)
FRUIT_TILE = (14, 17)
MODE_SCHEDULE = (
    ("scatter", 7),
    ("chase", 20),
    ("scatter", 7),
    ("chase", 20),
    ("scatter", 5),
    ("chase", 20),
    ("scatter", 5),
    ("chase", 10_000),
)

GHOST_SPECS = (
    {"name": "blinky", "color": "#ff2a2a", "col": 13, "row": 11, "house": False, "release": 0.0, "scatter": (25, -3)},
    {"name": "pinky", "color": "#ffb8ff", "col": 13, "row": 13, "house": True, "release": 0.6, "scatter": (2, -3)},
    {"name": "inky", "color": "#00e5e5", "col": 14, "row": 13, "house": True, "release": 3.2, "scatter": (27, 34)},
    {"name": "clyde", "color": "#ffb851", "col": 15, "row": 13, "house": True, "release": 6.5, "scatter": (0, 34)},
)


@dataclass
class Actor:
    col: int
    row: int
    dx: int = 0
    dy: int = 0
    progress: float = 0.0
    queued: tuple[int, int] | None = None
    facing: tuple[int, int] = (-1, 0)
    name: str = ""
    color: str = ""
    mode: str = "scatter"
    in_house: bool = False
    exiting: bool = False
    release_timer: int = 0
    scatter: tuple[int, int] = (0, 0)


class Game:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.high = 0
        self.running = False
        self._thread: threading.Thread | None = None
        self.event_id = 1
        self.events: list[dict] = []
        self.popups: list[dict] = []
        self.score = 0
        self.lives = 3
        self.level = 1
        self.extra_life = False
        self.phase = "attract"
        self.phase_timer = 0
        self.maze: list[list[str]] = []
        self.pellets_left = 0
        self.pellets_start = 0
        self.fruit_spawned = False
        self.fruit: dict | None = None
        self.ghost_mode = "scatter"
        self.mode_index = 0
        self.mode_timer = 0
        self.fright_timer = 0
        self.ghost_chain = 0
        self.anim = 0
        self.pacman = Actor(0, 0)
        self.ghosts: list[Actor] = []
        self._reset_full()

    @property
    def rows(self) -> int:
        return len(self.maze)

    @property
    def cols(self) -> int:
        return len(self.maze[0])

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="pacman", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.running = False

    def command(self, cmd: str) -> None:
        with self.lock:
            self._command(cmd.strip().lower())

    def tick(self) -> None:
        with self.lock:
            self._tick()

    def snapshot(self) -> dict:
        with self.lock:
            return self._snapshot()

    def _loop(self) -> None:
        import time

        interval = 1 / TICK_RATE
        while self.running:
            start = time.perf_counter()
            self.tick()
            rest = interval - (time.perf_counter() - start)
            if rest > 0:
                time.sleep(rest)

    def _reset_full(self) -> None:
        high = self.high
        self.score = 0
        self.lives = 3
        self.level = 1
        self.extra_life = False
        self.high = high
        self._load_level()
        self.phase = "attract"

    def _load_level(self) -> None:
        self.maze = [list(row) for row in MAZE]
        self.pellets_left = sum(ch in ".o" for row in self.maze for ch in row)
        c, r = PAC_START
        if self.maze[r][c] in ".o":
            self.maze[r][c] = " "
            self.pellets_left -= 1
        self.pellets_start = self.pellets_left
        self.fruit_spawned = False
        self.fruit = None
        self.fright_timer = 0
        self.ghost_chain = 0
        self.ghost_mode = "scatter"
        self.mode_index = 0
        self.mode_timer = int(MODE_SCHEDULE[0][1] * TICK_RATE)
        self.popups.clear()
        self._reset_actors()

    def _reset_actors(self) -> None:
        c, r = PAC_START
        self.pacman = Actor(c, r, facing=(-1, 0))
        self.ghosts = []
        for spec in GHOST_SPECS:
            ghost = Actor(
                spec["col"],
                spec["row"],
                facing=(0, -1) if spec["house"] else (-1, 0),
                name=spec["name"],
                color=spec["color"],
                mode="scatter",
                in_house=spec["house"],
                release_timer=int(spec["release"] * TICK_RATE),
                scatter=spec["scatter"],
            )
            if not spec["house"]:
                ghost.dx, ghost.dy = -1, 0
            self.ghosts.append(ghost)
        self.fright_timer = 0
        self.ghost_chain = 0

    def _command(self, cmd: str) -> None:
        if cmd in DIR_NAMES:
            if self.phase in ("attract", "gameover"):
                self._reset_full()
                self.phase = "playing"
            elif self.phase in ("ready", "paused"):
                self.phase = "playing"
            if self.phase == "playing":
                self.pacman.queued = DIR_NAMES[cmd]
                self.pacman.facing = DIR_NAMES[cmd]
            return
        if cmd in ("start", "space"):
            if self.phase in ("attract", "gameover"):
                self._reset_full()
                self.phase = "ready"
                self.phase_timer = int(1.1 * TICK_RATE)
            elif self.phase == "ready":
                self.phase = "playing"
            elif self.phase == "playing":
                self.phase = "paused"
            elif self.phase == "paused":
                self.phase = "playing"
            return
        if cmd == "restart":
            self._reset_full()
            self.phase = "ready"
            self.phase_timer = int(1.0 * TICK_RATE)

    def _tick(self) -> None:
        self.anim += 1
        self.popups = [p for p in self.popups if p["life"] > 0]
        for popup in self.popups:
            popup["life"] -= 0.025

        if self.phase == "ready":
            self.phase_timer -= 1
            if self.phase_timer <= 0:
                self.phase = "playing"
            return
        if self.phase == "dying":
            self.phase_timer -= 1
            if self.phase_timer <= 0:
                if self.lives <= 0:
                    self.phase = "gameover"
                    self._event("over")
                else:
                    self._reset_actors()
                    self.ghost_mode = "scatter"
                    self.mode_index = 0
                    self.mode_timer = int(MODE_SCHEDULE[0][1] * TICK_RATE)
                    self.phase = "ready"
                    self.phase_timer = int(1.3 * TICK_RATE)
            return
        if self.phase == "levelclear":
            self.phase_timer -= 1
            if self.phase_timer <= 0:
                self.level += 1
                self._load_level()
                self.phase = "ready"
                self.phase_timer = int(1.4 * TICK_RATE)
            return
        if self.phase != "playing":
            return

        self._update_mode()
        self._step_actor(self.pacman, self._choose_pacman, self._speed(self.pacman))
        if self.pacman.dx or self.pacman.dy:
            self.pacman.facing = (self.pacman.dx, self.pacman.dy)
        self._eat_under_pacman()
        self._maybe_fruit()
        self._eat_fruit()

        cleared = self.pellets_left == 0
        for ghost in self.ghosts:
            self._tick_ghost(ghost)
        if self._collide():
            return
        if cleared:
            self.phase = "levelclear"
            self.phase_timer = int(1.8 * TICK_RATE)
            self._event("clear")

    def _update_mode(self) -> None:
        if self.fright_timer > 0:
            self.fright_timer -= 1
            if self.fright_timer == 0:
                self.ghost_chain = 0
                for ghost in self.ghosts:
                    if ghost.mode == "frightened":
                        ghost.mode = self.ghost_mode
            return
        self.mode_timer -= 1
        if self.mode_timer > 0:
            return
        self.mode_index = min(self.mode_index + 1, len(MODE_SCHEDULE) - 1)
        name, seconds = MODE_SCHEDULE[self.mode_index]
        self.mode_timer = int(seconds * TICK_RATE)
        if name != self.ghost_mode:
            self.ghost_mode = name
            for ghost in self.ghosts:
                if ghost.mode != "eaten" and not ghost.in_house:
                    self._reverse(ghost)
                    ghost.mode = name

    def _tick_ghost(self, ghost: Actor) -> None:
        if ghost.in_house and not ghost.exiting:
            if ghost.mode != "eaten":
                ghost.release_timer -= 1
                if ghost.release_timer <= 0:
                    ghost.exiting = True
            if not ghost.exiting:
                return
        choose = self._choose_exit if ghost.exiting else self._choose_ghost
        self._step_actor(ghost, choose, self._speed(ghost))
        if ghost.dx or ghost.dy:
            ghost.facing = (ghost.dx, ghost.dy)
        if ghost.mode == "eaten" and ghost.row >= 13 and 12 <= ghost.col <= 16:
            self._revive(ghost)

    def _revive(self, ghost: Actor) -> None:
        ghost.col, ghost.row = 14, 13
        ghost.dx = ghost.dy = 0
        ghost.progress = 0.0
        ghost.in_house = True
        ghost.exiting = False
        ghost.release_timer = int(0.8 * TICK_RATE)
        ghost.mode = "frightened" if self.fright_timer > 0 else self.ghost_mode

    def _speed(self, actor: Actor) -> float:
        mult = min(1.28, 1 + (self.level - 1) * 0.05)
        if actor is self.pacman:
            return PAC_SPEED * mult / TICK_RATE
        if actor.mode == "eaten":
            return EATEN_SPEED / TICK_RATE
        if actor.mode == "frightened":
            return FRIGHT_SPEED / TICK_RATE
        speed = GHOST_SPEED * mult
        if actor.name == "blinky" and self.pellets_left < 30:
            speed = max(speed, PAC_SPEED * mult)
        return speed / TICK_RATE

    def _step_actor(self, actor: Actor, choose, speed: float) -> None:
        if actor.queued and (actor.dx or actor.dy) and actor.queued == (-actor.dx, -actor.dy):
            self._reverse(actor)
            actor.queued = None

        if actor.dx == 0 and actor.dy == 0:
            nxt = choose(actor)
            if not nxt or not self.can_enter(actor.col + nxt[0], actor.row + nxt[1], actor):
                return
            actor.dx, actor.dy = nxt

        if (
            actor.queued
            and actor.queued != (actor.dx, actor.dy)
            and actor.progress >= 0.62
        ):
            nxt_c, nxt_r = self.wrap(actor.col + actor.dx, actor.row + actor.dy)
            turn_c = nxt_c + actor.queued[0]
            turn_r = nxt_r + actor.queued[1]
            if self.can_enter(actor.col + actor.dx, actor.row + actor.dy, actor) and self.can_enter(turn_c, turn_r, actor):
                actor.col, actor.row = nxt_c, nxt_r
                actor.dx, actor.dy = actor.queued
                actor.queued = None
                actor.progress = 0.0

        actor.progress += speed
        if actor.progress < 1:
            return
        extra = actor.progress - 1
        actor.col, actor.row = self.wrap(actor.col + actor.dx, actor.row + actor.dy)
        actor.progress = 0.0
        nxt = choose(actor)
        if not nxt or not self.can_enter(actor.col + nxt[0], actor.row + nxt[1], actor):
            actor.dx = actor.dy = 0
            return
        actor.dx, actor.dy = nxt
        actor.progress = extra

    def _reverse(self, actor: Actor) -> None:
        if actor.dx == 0 and actor.dy == 0:
            return
        back = (-actor.dx, -actor.dy)
        if actor.progress == 0:
            actor.dx, actor.dy = back
            return
        actor.col, actor.row = self.wrap(actor.col + actor.dx, actor.row + actor.dy)
        actor.progress = 1 - actor.progress
        actor.dx, actor.dy = back

    def _choose_pacman(self, actor: Actor):
        if actor.queued and self.can_enter(actor.col + actor.queued[0], actor.row + actor.queued[1], actor):
            chosen = actor.queued
            actor.queued = None
            return chosen
        if (actor.dx or actor.dy) and self.can_enter(actor.col + actor.dx, actor.row + actor.dy, actor):
            return (actor.dx, actor.dy)
        return None

    def _choose_exit(self, ghost: Actor):
        if ghost.col > 14:
            return (-1, 0)
        if ghost.col < 13:
            return (1, 0)
        if ghost.row > 11:
            return (0, -1)
        ghost.exiting = False
        ghost.in_house = False
        return self._choose_ghost(ghost)

    def _choose_ghost(self, ghost: Actor):
        options = self._options(ghost, allow_reverse=False)
        if not options:
            options = self._options(ghost, allow_reverse=True)
        if not options:
            return None
        if len(options) == 1:
            return options[0]
        if ghost.mode == "frightened":
            return random.choice(options)
        target = self._target(ghost)

        def rank(direction):
            nc, nr = self.wrap(ghost.col + direction[0], ghost.row + direction[1])
            dist = (nc - target[0]) ** 2 + (nr - target[1]) ** 2
            return (dist, PREF[direction])

        return min(options, key=rank)

    def _options(self, ghost: Actor, allow_reverse: bool) -> list[tuple[int, int]]:
        blocked = (-ghost.dx, -ghost.dy) if (ghost.dx or ghost.dy) and not allow_reverse else None
        found = []
        for direction in DIRS:
            if direction == blocked:
                continue
            if self.can_enter(ghost.col + direction[0], ghost.row + direction[1], ghost):
                found.append(direction)
        return found

    def _target(self, ghost: Actor) -> tuple[int, int]:
        if ghost.mode == "eaten":
            return (13, 13)
        if ghost.mode != "chase":
            return ghost.scatter
        px, py = self.pacman.col, self.pacman.row
        dx, dy = self.pacman.facing
        if ghost.name == "blinky":
            return (px, py)
        if ghost.name == "pinky":
            tx, ty = px + dx * 4, py + dy * 4
            if (dx, dy) == (0, -1):
                tx -= 4
            return (tx, ty)
        if ghost.name == "inky":
            bx, by = self.ghosts[0].col, self.ghosts[0].row
            ax, ay = px + dx * 2, py + dy * 2
            return (ax + (ax - bx), ay + (ay - by))
        if math.hypot(ghost.col - px, ghost.row - py) > 8:
            return (px, py)
        return ghost.scatter

    def can_enter(self, col: int, row: int, actor: Actor) -> bool:
        if row < 0 or row >= self.rows:
            return False
        if col < 0 or col >= self.cols:
            return self.is_tunnel_row(row)
        cell = self.maze[row][col]
        if cell == "#":
            return False
        if cell == "-":
            if actor is self.pacman:
                return False
            return actor.mode == "eaten" or actor.exiting or actor.in_house
        return True

    def is_tunnel_row(self, row: int) -> bool:
        return self.maze[row][0] != "#"

    def wrap(self, col: int, row: int) -> tuple[int, int]:
        if 0 <= row < self.rows and (col < 0 or col >= self.cols) and self.is_tunnel_row(row):
            return col % self.cols, row
        return col, row

    def _eat_under_pacman(self) -> None:
        self._eat_cell(self.pacman.col, self.pacman.row)
        if self.pacman.progress >= 0.42 and (self.pacman.dx or self.pacman.dy):
            nc, nr = self.wrap(self.pacman.col + self.pacman.dx, self.pacman.row + self.pacman.dy)
            self._eat_cell(nc, nr)

    def _eat_cell(self, col: int, row: int) -> None:
        if not (0 <= row < self.rows and 0 <= col < self.cols):
            return
        cell = self.maze[row][col]
        if cell == ".":
            self.maze[row][col] = " "
            self.pellets_left -= 1
            self.score += 10
            self._event("waka")
        elif cell == "o":
            self.maze[row][col] = " "
            self.pellets_left -= 1
            self.score += 50
            self._start_fright()
            self._event("power")
        else:
            return
        if not self.extra_life and self.score >= 10000:
            self.extra_life = True
            self.lives += 1
            self._event("extra")
        if self.score > self.high:
            self.high = self.score

    def _start_fright(self) -> None:
        seconds = max(2.4, 6.2 - (self.level - 1) * 0.45)
        self.fright_timer = int(seconds * TICK_RATE)
        self.ghost_chain = 0
        for ghost in self.ghosts:
            if ghost.mode == "eaten":
                continue
            if not ghost.in_house:
                self._reverse(ghost)
            ghost.mode = "frightened"

    def _maybe_fruit(self) -> None:
        eaten = self.pellets_start - self.pellets_left
        if not self.fruit_spawned and eaten >= 70:
            self.fruit_spawned = True
            col, row = FRUIT_TILE
            if self.can_enter(col, row, self.pacman):
                self.fruit = {
                    "c": col,
                    "r": row,
                    "t": int(9 * TICK_RATE),
                    "pts": 100 * min(self.level, 5),
                }
        if self.fruit:
            self.fruit["t"] -= 1
            if self.fruit["t"] <= 0:
                self.fruit = None

    def _eat_fruit(self) -> None:
        if not self.fruit:
            return
        fx, fy = self._pos(self.pacman)
        if math.hypot(fx - self.fruit["c"], fy - self.fruit["r"]) < 0.55:
            pts = self.fruit["pts"]
            self.score += pts
            if self.score > self.high:
                self.high = self.score
            self._popup(str(pts), self.fruit["c"], self.fruit["r"])
            self.fruit = None
            self._event("fruit")

    def _collide(self) -> bool:
        px, py = self._pos(self.pacman)
        for ghost in self.ghosts:
            if ghost.mode == "eaten":
                continue
            gx, gy = self._pos(ghost)
            if math.hypot(px - gx, py - gy) >= CATCH_DISTANCE:
                continue
            if ghost.mode == "frightened":
                ghost.mode = "eaten"
                ghost.exiting = False
                self.ghost_chain += 1
                pts = 200 * (2 ** (self.ghost_chain - 1))
                self.score += pts
                if self.score > self.high:
                    self.high = self.score
                self._popup(str(pts), gx, gy)
                self._event("eat")
                continue
            self.lives -= 1
            self.phase = "dying"
            self.phase_timer = int(1.35 * TICK_RATE)
            self._event("death")
            return True
        return False

    def _popup(self, text: str, x: float, y: float) -> None:
        self.popups.append({"text": text, "x": round(x, 2), "y": round(y, 2), "life": 1.0})
        self.popups = self.popups[-6:]

    def _event(self, kind: str) -> None:
        self.events.append({"id": self.event_id, "type": kind})
        self.event_id += 1
        self.events = self.events[-10:]

    def _pos(self, actor: Actor) -> tuple[float, float]:
        return (actor.col + actor.dx * actor.progress, actor.row + actor.dy * actor.progress)

    def _snapshot(self) -> dict:
        px, py = self._pos(self.pacman)
        status = {
            "attract": "PRESS ARROWS OR SPACE",
            "ready": "READY!",
            "playing": "",
            "paused": "PAUSED",
            "dying": "",
            "levelclear": "LEVEL CLEAR",
            "gameover": "GAME OVER",
        }[self.phase]
        death = None
        if self.phase == "dying":
            death = 1 - max(0, self.phase_timer) / (1.35 * TICK_RATE)
        return {
            "maze": ["".join(row) for row in self.maze],
            "pacman": {
                "x": round(px, 3),
                "y": round(py, 3),
                "dx": self.pacman.facing[0],
                "dy": self.pacman.facing[1],
                "moving": bool(self.pacman.dx or self.pacman.dy) and self.phase == "playing",
                "death": None if death is None else round(death, 3),
            },
            "ghosts": [
                {
                    "name": g.name,
                    "color": g.color,
                    "x": round(self._pos(g)[0], 3),
                    "y": round(self._pos(g)[1], 3),
                    "dx": g.facing[0],
                    "dy": g.facing[1],
                    "mode": g.mode,
                }
                for g in self.ghosts
            ],
            "fruit": None
            if not self.fruit
            else {"x": self.fruit["c"], "y": self.fruit["r"], "pts": self.fruit["pts"]},
            "score": self.score,
            "high": self.high,
            "lives": self.lives,
            "level": self.level,
            "pellets": self.pellets_left,
            "phase": self.phase,
            "status": status,
            "fright": round(self.fright_timer / TICK_RATE, 2),
            "popups": [dict(p) for p in self.popups],
            "events": list(self.events),
        }


def self_test() -> None:
    width = len(MAZE[0])
    assert all(len(row) == width and row == row[::-1] for row in MAZE), "maze must be rectangular and symmetric"
    game = Game()
    assert game.pellets_left > 200
    seen = _reachable(game)
    missed = [
        (c, r)
        for r, row in enumerate(game.maze)
        for c, ch in enumerate(row)
        if ch in ".o" and (c, r) not in seen
    ]
    assert not missed, f"unreachable pellets: {missed[:8]}"
    assert (13, 13) not in seen, "pac-man should not walk into the ghost house"

    game.command("right")
    assert game.phase == "playing"
    start_col = game.pacman.col
    for _ in range(40):
        game.tick()
    assert game.pacman.col > start_col
    assert game.score >= 10

    blocked = Game()
    blocked.phase = "playing"
    blocked.pacman.col, blocked.pacman.row = 1, 1
    blocked.pacman.queued = (0, -1)
    for _ in range(20):
        blocked.tick()
    assert blocked.pacman.row == 1, "pac-man walked through a wall"

    door = Game()
    door.phase = "playing"
    door.pacman.col, door.pacman.row = 13, 11
    door.pacman.queued = (0, 1)
    for _ in range(30):
        door.tick()
    assert door.maze[door.pacman.row][door.pacman.col] != "-"
    assert door.pacman.row < 12

    leave = Game()
    leave.phase = "playing"
    pinky = leave.ghosts[1]
    pinky.exiting = True
    pinky.release_timer = 0
    pinky.col, pinky.row = 15, 13
    for _ in range(50):
        leave.tick()
    assert pinky.row <= 11 and not pinky.in_house, (pinky.col, pinky.row, pinky.in_house)

    soak = Game()
    soak.command("left")
    for i in range(1800):
        soak.tick()
        if i % 40 == 0:
            soak.command(random.choice(("left", "right", "up", "down")))
        for actor in [soak.pacman, *soak.ghosts]:
            if 0 <= actor.col < soak.cols and 0 <= actor.row < soak.rows:
                assert soak.maze[actor.row][actor.col] != "#", actor
        assert soak.maze[soak.pacman.row][soak.pacman.col] != "-"
        counted = sum(ch in ".o" for row in soak.maze for ch in row)
        assert counted == soak.pellets_left
    assert soak.score > 10
    print(f"self-test ok: score={soak.score} pellets_left={soak.pellets_left} phase={soak.phase}")


def _reachable(game: Game) -> set[tuple[int, int]]:
    start = (game.pacman.col, game.pacman.row)
    seen = {start}
    stack = [start]
    while stack:
        col, row = stack.pop()
        for dc, dr in DIRS:
            nc, nr = col + dc, row + dr
            if nr < 0 or nr >= game.rows:
                continue
            if nc < 0 or nc >= game.cols:
                if not game.is_tunnel_row(nr):
                    continue
                nc %= game.cols
            if (nc, nr) in seen or not game.can_enter(nc, nr, game.pacman):
                continue
            seen.add((nc, nr))
            stack.append((nc, nr))
    return seen
