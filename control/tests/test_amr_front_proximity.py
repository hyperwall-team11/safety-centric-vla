import mujoco
import pytest

from amr_front_proximity import FrontProximity

SCENE = """
<mujoco>
  <worldbody>
    <geom name="floor" type="plane" size="2 2 .1"/>
    <body name="amr">
      <geom name="chassis" type="box" size=".2 .2 .2" pos=".2 0 .3"/>
      <camera name="amr_camera" pos="0 0 .5" xyaxes="0 -1 0 0 0 1" fovy="60"/>
    </body>
    {obstacle}
  </worldbody>
</mujoco>
"""


@pytest.mark.parametrize(("obstacle", "expected"), [
    ("", None),
    ('<geom name="crate" type="box" pos=".4 0 .5" size=".08 .12 .20"/>', .32),
    ('<geom name="worker" type="capsule" pos=".5 0 .5" size=".12 .4"/>', .38),
    ('<geom name="side-crate" type="box" pos=".2 .7 .5" size=".08 .12 .20"/>', None),
])
def test_front_proximity_observes_only_external_geometry_in_camera_view(obstacle, expected):
    model = mujoco.MjModel.from_xml_string(SCENE.format(obstacle=obstacle))
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    result = FrontProximity(model, "amr_camera", aspect=4/3).nearest(model, data, half_width=.33)
    assert result == pytest.approx(expected) if expected is not None else result is None


def test_side_stand_in_camera_view_only_stops_when_it_overlaps_payload_width():
    obstacle = '<geom name="side-stand" type="box" pos=".50 .365 .5" size=".05 .02 .18"/>'
    model = mujoco.MjModel.from_xml_string(SCENE.format(obstacle=obstacle))
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    sensor = FrontProximity(model, "amr_camera", aspect=4/3)
    assert sensor.nearest(model, data, half_width=.33) is None
    assert sensor.nearest(model, data, half_width=.42) is not None
