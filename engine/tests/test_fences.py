"""OSM barriers keep clear of the built carriageways."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from test_roads import FRAME, features, flat

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from scenery import fences


class OpenCarriagewayClearance(unittest.TestCase):
    def test_wall_keeps_clear_of_an_open_tunnel_section(self):
        road = features([[(70, 80), (170, 80)]], ["primary"], widths=[(0, 8.)],
                        flags=[(0, "is_tunnel", 0.1, 0.9)])
        wall = features([[(120, 45), (120, 115)]], ["wall"], subtypes=["barrier"])
        layers = {"roads": road, "infrastructure": wall}
        md = SimpleNamespace(cell=lambda *_args, **_kw: SimpleNamespace(layers=layers))
        axis = road.xy_in(FRAME)[0, 1]
        meadow = np.full((16, 16), "gc_meadow")
        spec, = fences.roadsmod.road_specs(road)
        lon, lat = road.parts(0)[0][0].T
        with patch.object(fences.roadsmod, "cells_of_tile", return_value=[None]), \
             patch.object(fences.groundcover, "materials", return_value=meadow):
            visible, collision = fences.build(FRAME, md, 0, 0, flat, open_tunnels=lambda *_: [(lat, lon, spec)])
        self.assertIsNotNone(visible)
        self.assertIsNotNone(collision)
        for points, _, triangles in (visible, collision):
            north = points[triangles, 1] - axis
            self.assertTrue((north < 0.).any() and (north > 0.).any(), "the adjoining wall still stands")
            clearance = fences.CLEAR_M + spec.width / 2
            self.assertTrue(((north <= -clearance).all(1) | (north >= clearance).all(1)).all())
