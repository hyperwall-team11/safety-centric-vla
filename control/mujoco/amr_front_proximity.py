"""Depth samples inside the simulated AMR front camera's field of view."""
from math import radians, tan

import mujoco
import numpy as np

# 창고 Zone의 기본 E-Stop 거리와 같은 값.
STOP_DISTANCE_M = 0.6
MIN_OBSTACLE_HEIGHT_M = 0.08  # 바닥과 낮은 차선 표식을 제외한다.


class FrontProximity:
    def __init__(self, model, camera_name, *, aspect):
        camera = model.camera(camera_name)
        self.camera_id = camera.id
        self.body_id = int(model.cam_bodyid[camera.id])
        half_height = tan(radians(camera.fovy.item() / 2))
        rays = np.array([(x * half_height * aspect, y * half_height, -1.0)
                         for x in np.linspace(-1, 1, 17) for y in np.linspace(-1, 1, 13)])
        self.camera_rays = rays / np.linalg.norm(rays, axis=1, keepdims=True)
        self.geom_id = np.empty(1, dtype=np.int32)

    def nearest(self, model, data, *, half_width):
        origin = data.cam_xpos[self.camera_id]
        rotation = data.cam_xmat[self.camera_id].reshape(3, 3)
        body_origin = data.xpos[self.body_id]
        body_rotation = data.xmat[self.body_id].reshape(3, 3)
        nearest = None
        for direction in self.camera_rays @ rotation.T:
            distance = mujoco.mj_ray(model, data, origin, direction, None, 1, self.body_id, self.geom_id)
            if not (0 <= distance <= STOP_DISTANCE_M):
                continue
            hit = origin + distance * direction
            forward, lateral, height = (hit - body_origin) @ body_rotation
            if forward <= 0 or abs(lateral) > half_width or height < MIN_OBSTACLE_HEIGHT_M:
                continue
            if nearest is None or distance < nearest:
                nearest = distance
        return nearest
