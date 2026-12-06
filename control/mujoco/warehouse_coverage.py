"""Conservative floor cells visible in the fixed CCTV views used for worker detection."""
from itertools import groupby
from math import radians, tan

import mujoco
import numpy as np

from warehouse import build_warehouse

OBSERVATION_CAMERAS = ("cctv_2", "cctv_3", "cctv_5")
CELL_M = 0.5
SAMPLE_HEIGHTS_M = (0.05, 0.8, 1.6)
SAMPLE_OFFSETS = ((0.02, 0.02), (0.98, 0.02), (0.02, 0.98), (0.98, 0.98), (0.5, 0.5))


def camera_coverage(bounds):
    """Yield rectangles made of adjacent cells whose corners and centers are visible."""
    model, data = build_warehouse()
    left, bottom, right, top = bounds
    xs = np.arange(left, right - CELL_M + 1e-9, CELL_M)
    ys = np.arange(bottom, top - CELL_M + 1e-9, CELL_M)
    geom = np.zeros(1, dtype=np.int32)
    for name in OBSERVATION_CAMERAS:
        camera = model.camera(name)
        origin = data.cam_xpos[camera.id]
        rotation = data.cam_xmat[camera.id].reshape(3, 3)
        extent = tan(radians(camera.fovy.item() / 2))

        def visible(x, y):
            for dx, dy in SAMPLE_OFFSETS:
                for z in SAMPLE_HEIGHTS_M:
                    ray = np.array([x + dx * CELL_M, y + dy * CELL_M, z]) - origin
                    u, v, depth = ray @ rotation
                    if depth >= 0 or abs(u) >= -depth * extent * 4 / 3 or abs(v) >= -depth * extent:
                        return False
                    length = np.linalg.norm(ray)
                    hit = mujoco.mj_ray(model, data, origin, ray / length, None, 1, -1, geom)
                    if 0 <= hit < length - 0.02:
                        return False
            return True

        # Merge matching runs from adjacent rows to keep the zone list compact.
        active = {}
        for row, y in enumerate(ys):
            visible_columns = (i for i, x in enumerate(xs) if visible(x, y))
            runs = set()
            for _, group in groupby(enumerate(visible_columns), key=lambda entry: entry[1] - entry[0]):
                columns = [i for _, i in group]
                runs.add((columns[0], columns[-1]))
            for start, end in sorted(active.keys() - runs):
                yield name, (float(xs[start]), float(ys[active.pop((start, end))]),
                             float(xs[end] + CELL_M), float(y))
            for run in runs:
                active.setdefault(run, row)
        for (start, end), row in sorted(active.items()):
            yield name, (float(xs[start]), float(ys[row]), float(xs[end] + CELL_M), float(ys[-1] + CELL_M))
