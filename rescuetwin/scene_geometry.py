"""Metric floor geometry for scene preparation and Gazebo's policy runtime."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

Cell = tuple[int, int]


@dataclass
class Scene:
    id: str = 'development-apartment'
    name: str = 'Synthetic development apartment'
    width: int = 32
    height: int = 24
    resolution: float = .5
    walls: set[Cell] = field(default_factory=set)
    exits: list[Cell] = field(default_factory=lambda: [(0, 6), (31, 18)])
    rooms: list = field(default_factory=list)
    source: str = 'synthetic'
    origin: tuple[float, float] = (0., 0.)
    robot_start: Cell | None = None
    time_limit: float = 240.
    meta: dict = field(default_factory=dict)
    bundle: Path | None = None
    default_material: str = "wood"
    materials: dict[Cell, str] = field(default_factory=dict)
    vents: set[Cell] = field(default_factory=set)

    def free(self, p):
        return 0 <= p[0] < self.width and 0 <= p[1] < self.height and tuple(p) not in self.walls

    def neighbors(self, p):
        return [q for q in [(p[0]+1,p[1]),(p[0]-1,p[1]),(p[0],p[1]+1),(p[0],p[1]-1)] if self.free(q)]

    def world(self, p):
        return (self.origin[0] + (p[0] + .5) * self.resolution, self.origin[1] + (p[1] + .5) * self.resolution)

    def cell(self, x, y):
        return (int((x - self.origin[0]) // self.resolution), int((y - self.origin[1]) // self.resolution))

    def free_mask(self):
        mask = np.ones((self.height, self.width), bool)
        for x, y in self.walls:
            if 0 <= x < self.width and 0 <= y < self.height:
                mask[y, x] = False
        return mask

    def summary(self):
        checks = self.meta.get('checks') or {}
        return dict(id=self.id, name=self.name, source=self.source, exits=len(self.exits), rooms=len(self.rooms),
                    checks_passed=checks.get('passed'), has_mesh=bool(self.meta.get('mesh')))

    def public(self):
        exterior = {tuple(p) for p in self.meta.get('exterior', [])}
        return dict(id=self.id, name=self.name, width=self.width, height=self.height, resolution=self.resolution,
                    origin=list(self.origin), walls=sorted(p for p in self.walls if p not in exterior),
                    exterior=sorted(exterior), exits=self.exits,
                    rooms=[{k: v for k, v in r.items()} for r in self.rooms], source=self.source,
                    robot_start=self.robot_start or self.exits[0], time_limit=self.time_limit,
                    **{k: v for k, v in self.meta.items() if k not in ('exterior',)})
