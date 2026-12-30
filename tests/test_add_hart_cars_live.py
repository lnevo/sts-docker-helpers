"""Which cars a run posts to the running STS, and the ids it takes. STS is faked."""

import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import add_hart_cars  # noqa: E402

SEED = """insert into `car_codes` values("7","XM","Boxcar");
insert into `cars` values("1","AA1","7","4","","Empty","0","Boxcar 40ft","0","4","","","0");
insert into `pool` values("9","1");
"""
ROSTER = """<r><cars>
<car id="AA1" roadName="AA" roadNumber="1" type="Boxcar" length="40"/>
<car id="BB2" roadName="BB" roadNumber="2" type="Boxcar" length="40"/>
</cars></r>"""


class FakeSts:
    def __init__(self, cars, next_id):
        self.cars, self.next_id, self.up, self.posted = dict(cars), next_id, True, []

    def get(self, path):
        if not self.up:
            raise add_hart_cars.sts_api.ApiError(0, "unreachable", "down")
        return {"/health": {"db": "ok"}, "/shipments": [{"id": 9}]}[path]

    def get_all(self, path):
        assert path == "/cars"
        return [{"id": i, "reporting_marks": m} for m, i in self.cars.items()]

    def post(self, path, body):
        assert path == "/cars"
        self.posted.append(body["reporting_marks"])
        self.cars[body["reporting_marks"]] = self.next_id
        return {"id": self.next_id}


class LivePosts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.seed = self.dir / "hart_seed"
        self.seed.write_text(SEED)
        (self.dir / "HART_MergedCarRoster.xml").write_text(ROSTER)
        (self.dir / "image_metadata.csv").write_text("roster_id,source_image\n")
        self.live_photos = self.dir / "live"
        self.live_photos.mkdir()
        self.photo = mock.Mock()
        self.patch(add_hart_cars, INPUTS=self.dir, ADDED=self.dir / "added.csv", BACKUPS=self.dir,
                   LIVE_PHOTOS=self.live_photos, save_photo=self.photo)
        self.patch(add_hart_cars.seed, aar_code_for_roster_car=lambda *a, **k: "XM")

    def patch(self, target, **names):
        patcher = mock.patch.multiple(target, **names)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_tool(self, sts, *ids):
        with mock.patch.multiple(add_hart_cars.sts_api, get=sts.get, get_all=sts.get_all, post=sts.post), \
                mock.patch.object(sys, "argv", ["add_hart_cars.py", *ids]), redirect_stdout(StringIO()):
            return add_hart_cars.main()

    def seed_cars(self):
        return {marks: cid for cid, (marks, _) in add_hart_cars.car_rows(self.seed.read_text()).items()}

    def test_car_seeded_while_sts_was_stopped_is_posted_by_the_next_run(self):
        sts = FakeSts({"AA1": 1}, next_id=30)
        sts.up = False
        self.assertEqual(self.run_tool(sts, "BB2"), 0)
        self.assertEqual((sts.posted, self.seed_cars()), ([], {"AA1": "1", "BB2": "2"}))
        sts.up = True
        self.assertEqual(self.run_tool(sts, "AA1", "BB2"), 0)
        self.assertEqual(sts.posted, ["BB2"])
        self.photo.assert_called_with("30", "BB2", self.live_photos)
        self.assertEqual(self.run_tool(sts, "BB2"), 0)
        self.assertEqual(sts.posted, ["BB2"])
        self.assertEqual(self.seed_cars(), {"AA1": "1", "BB2": "2"})

    def test_a_different_id_from_sts_is_taken(self):
        sts = FakeSts({"AA1": 1}, next_id=30)
        self.assertEqual(self.run_tool(sts, "BB2"), 0)
        self.assertEqual(self.seed_cars(), {"AA1": "1", "BB2": "30"})
        self.assertEqual([r["sts_car_id"] for r in add_hart_cars.read_added()], ["30"])

    def test_an_id_another_seed_car_has_is_not_reused_in_the_seed(self):
        sts = FakeSts({}, next_id=1)
        self.assertEqual(self.run_tool(sts, "BB2"), 0)
        self.assertEqual(self.seed_cars(), {"AA1": "1", "BB2": "2"})
        self.photo.assert_any_call("1", "BB2", self.live_photos)

    def test_a_car_posted_to_another_sts_leaves_this_macs_photo_folder_alone(self):
        sts = FakeSts({}, next_id=1)
        with mock.patch.dict("os.environ", {"STS_EXPECT_STACK": "live"}):
            self.assertEqual(self.run_tool(sts, "BB2"), 0)
        self.assertEqual(sts.posted, ["BB2"])
        self.assertNotIn(self.live_photos, [c.args[2] for c in self.photo.call_args_list])


if __name__ == "__main__":
    unittest.main()
