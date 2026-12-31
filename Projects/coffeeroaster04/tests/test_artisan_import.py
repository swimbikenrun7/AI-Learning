"""Reading Artisan's .alog files, against made-up roasts laid out the way Artisan saves them."""

import copy
import json
import unittest
from unittest import mock

from artisan_samples import make_samples

import artisan_import
from artisan_import import ArtisanFileError, read_artisan_roast


def as_file(data):
    return repr(data).encode("utf-8")


def tiny(**overrides):
    """A three-minute roast with a reading every 10 s, climbing 1 degree a second."""
    data = {
        "mode": "C",
        "timeindex": [2, 0, 14, 0, 0, 0, 20, 0],
        "title": "Tiny",
        "beans": "",
        "weight": [200, 170, "g"],
        "roastertype": "Test Drum",
        "roastisodate": "2026-12-01",
        "roastUUID": "tiny-1",
        "ambientTemp": 21,
        "specialevents": [],
        "specialeventstype": [],
        "specialeventsvalue": [],
        "etypes": ["Air", "Drum", "Damper", "Burner", "--"],
        "timex": [float(second) for second in range(0, 230, 10)],
        "temp1": [200.0] * 23,
        "temp2": [float(second) for second in range(0, 230, 10)],
    }
    data.update(overrides)
    return data


def read(**overrides):
    return read_artisan_roast(as_file(tiny(**overrides)))


class TestSampleFiles(unittest.TestCase):
    def test_the_files_are_what_the_generator_makes(self):
        for name, make in make_samples.SAMPLES.items():
            with self.subTest(file=name):
                saved = (make_samples.FOLDER / name).read_text(encoding="utf-8")
                self.assertEqual(saved, repr(make()))

    def sample(self, name):
        return read_artisan_roast((make_samples.FOLDER / name).read_bytes())

    def test_a_complete_drum_roast(self):
        roast = self.sample("kaleido-complete.alog")
        self.assertEqual(roast["title"], "Sample: Café Aurora, natural")
        self.assertEqual(roast["beans"], "Ethiopia Guji, natural process, 2026 crop")
        self.assertEqual(roast["roaster"], "Kaleido Serial")
        self.assertEqual(roast["date"], "12/06/2026")
        self.assertEqual(roast["temp_unit"], "C")
        self.assertEqual(roast["ambient_temp"], 14.5)
        self.assertEqual((roast["green_weight"], roast["finished_weight"]), (800, 681))
        self.assertEqual(roast["total_roast_time"], 608)
        self.assertLess(roast["dry_end"], roast["time_of_first_crack"])
        self.assertLess(roast["time_of_first_crack"], roast["total_roast_time"])
        self.assertEqual(len(roast["minute_temps"]), 10)
        self.assertEqual(
            [(c["name"], c["unit"], c["changes"]) for c in roast["controls"]],
            [
                ("Air", "%", [[0, 30], [240, 40], [430, 55], [520, 70]]),
                ("Drum", "%", [[0, 70]]),
                ("Burner", "%", [[0, 80], [60, 90], [330, 80], [450, 70], [530, 60]]),
            ],
        )

    def test_a_roast_with_gaps_reports_them_as_missing(self):
        roast = self.sample("bullet-gaps.alog")
        self.assertEqual(roast["temp_unit"], "F")
        self.assertEqual(roast["green_weight"], 500)
        self.assertIsNone(roast["finished_weight"])
        self.assertIsNone(roast["time_of_first_crack"])
        self.assertIsNone(roast["ambient_temp"])
        self.assertIn(None, roast["curve"]["bean"])
        self.assertNotIn(None, roast["curve"]["air"])
        self.assertNotIn(None, roast["minute_temps"])

    def test_an_air_roast_weighed_in_ounces(self):
        roast = self.sample("sr900-cold-start.alog")
        self.assertEqual(roast["title"], "")  # nobody named it
        self.assertEqual(
            (roast["green_weight"], roast["finished_weight"]), (226.8, 192.8)
        )

    def test_a_roast_that_never_ended_is_refused(self):
        with self.assertRaisesRegex(ArtisanFileError, "no DROP mark"):
            self.sample("no-drop-mark.alog")

    def test_every_sample_can_be_stored_as_json(self):
        for name in make_samples.SAMPLES:
            if name == "no-drop-mark.alog":
                continue
            with self.subTest(file=name):
                roast = self.sample(name)
                self.assertEqual(json.loads(json.dumps(roast)), roast)


class TestTimes(unittest.TestCase):
    def test_everything_is_timed_from_the_charge(self):
        roast = read()
        self.assertEqual(roast["total_roast_time"], 180)
        self.assertEqual(roast["time_of_first_crack"], 120)
        self.assertIsNone(roast["dry_end"])
        # The charge was at 20 s, where the reading was 20 degrees.
        self.assertEqual(roast["minute_temps"], [80, 140, 200])
        self.assertEqual(roast["curve"]["times"][0], 0)
        self.assertEqual(roast["curve"]["times"][-1], 180)
        self.assertEqual(roast["curve"]["bean"][0], 20)

    def test_a_charge_on_the_very_first_reading_counts(self):
        self.assertEqual(
            read(timeindex=[0, 0, 14, 0, 0, 0, 20, 0])["total_roast_time"], 200
        )

    def test_a_missing_charge_or_drop_is_explained(self):
        for timeindex, words in (
            ([-1, 0, 14, 0, 0, 0, 20, 0], "no CHARGE mark"),
            ([2, 0, 14, 0, 0, 0, 0, 0], "no DROP mark"),
            ([2, 0, 14, 0, 0, 0, 99, 0], "no DROP mark"),
            ([20, 0, 14, 0, 0, 0, 2, 0], "no DROP mark"),
            ([], "no CHARGE mark"),
            ([2], "no DROP mark"),
            ([2, 0, 0, 0, 0, 0, 4, 0], "less than a minute"),
        ):
            with (
                self.subTest(timeindex=timeindex),
                self.assertRaisesRegex(ArtisanFileError, words),
            ):
                read(timeindex=timeindex)

    def test_a_first_crack_outside_the_roast_is_missing(self):
        for index in (0, 1, 2, 20, 22, 99, None, "14"):
            with self.subTest(index=index):
                roast = read(timeindex=[2, 0, index, 0, 0, 0, 20, 0])
                self.assertIsNone(roast["time_of_first_crack"])

    def test_the_curve_keeps_about_one_reading_in_five_seconds(self):
        times = [second + 0.02 for second in range(301)]
        roast = read(
            timex=times,
            temp1=[200.0] * 301,
            temp2=[100.0] * 301,
            timeindex=[0, 0, 0, 0, 0, 0, 298, 0],
        )
        self.assertEqual(roast["curve"]["times"], [*range(0, 296, 5), 298])


class TestTemperatures(unittest.TestCase):
    def test_a_missed_reading_is_a_gap_and_minutes_bridge_it(self):
        bean = [float(second) for second in range(0, 230, 10)]
        bean[8] = -1  # 80 s into the file, exactly one minute into the roast
        roast = read(temp2=bean)
        self.assertIsNone(roast["curve"]["bean"][6])
        self.assertEqual(roast["minute_temps"][0], 80)

    def test_readings_that_are_not_numbers_are_gaps(self):
        bean = [float(second) for second in range(0, 230, 10)]
        bean[8], bean[9] = None, float("inf")
        text = repr(tiny(temp2=bean)).replace("inf", "1e999")
        roast = read_artisan_roast(text.encode())
        self.assertEqual(roast["curve"]["bean"].count(None), 2)

    def test_a_file_with_no_bean_temperatures_is_refused(self):
        with self.assertRaisesRegex(ArtisanFileError, "no bean temperatures"):
            read(temp2=[-1] * 23)

    def test_a_missing_air_probe_is_fine(self):
        self.assertEqual(set(read(temp1=[])["curve"]["air"]), {None})

    def test_readings_that_do_not_line_up_are_refused(self):
        for overrides in (
            {"timex": []},
            {"temp2": [1.0, 2.0]},
            {"timex": [0.0] * 22 + [float("nan")]},
            {"timex": list(reversed(tiny()["timex"]))},
            {"timex": "abc"},
        ):
            data = tiny(**overrides)
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(ArtisanFileError),
            ):
                read_artisan_roast(repr(data).replace("nan", "None").encode())


class TestWeightsAndTexts(unittest.TestCase):
    def test_weights_become_grams(self):
        for weight, expected in (
            ([1.2, 1.0, "Kg"], (1200, 1000)),
            ([1, 0.85, "lb"], (453.6, 385.6)),
            ([8, 7, "oz"], (226.8, 198.4)),
            ([200, 0, "g"], (200, None)),
            ([0, 0, "g"], (None, None)),
            ([200, 170, "stone"], (None, None)),
            ([], (None, None)),
            (None, (None, None)),
        ):
            with self.subTest(weight=weight):
                roast = read(weight=weight)
                self.assertEqual(
                    (roast["green_weight"], roast["finished_weight"]), expected
                )

    def test_escaped_and_plain_accents_both_read(self):
        self.assertEqual(read(title="Para\\xedso")["title"], "Paraíso")
        self.assertEqual(read(title="Paraíso")["title"], "Paraíso")
        self.assertEqual(read(title="100\\% \\q")["title"], "100\\% \\q")
        # Half of a pair of characters can't be stored, so it must not get through.
        json.dumps(read(title="odd \\ud83d")["title"]).encode()
        read(title="odd \\ud83d")["title"].encode("utf-8")

    def test_the_date_is_missing_when_it_is_not_one(self):
        for value in (None, "", "12/01/2026", 20261201):
            with self.subTest(value=value):
                self.assertIsNone(read(roastisodate=value)["date"])

    def test_a_file_without_an_id_is_known_by_its_contents(self):
        first, again, other = (
            read(roastUUID=None),
            read(roastUUID=None),
            read(roastUUID=None, title="Other"),
        )
        self.assertEqual(first["id"], again["id"])
        self.assertNotEqual(first["id"], other["id"])


class TestControls(unittest.TestCase):
    def controls(self, events, **overrides):
        roast = read(
            specialevents=[event[0] for event in events],
            specialeventstype=[event[1] for event in events],
            specialeventsvalue=[event[2] for event in events],
            **overrides,
        )
        return {c["name"]: c["changes"] for c in roast["controls"]}

    def test_settings_are_what_the_user_saw(self):
        # Artisan's own examples: 11.0 is 100, 10.1 is 91, 1.1 is 1, and 1.0 and 0 are 0.
        for stored, shown in ((11.0, 100), (10.1, 91), (1.1, 1), (1.0, 0), (0, 0)):
            with self.subTest(stored=stored):
                self.assertEqual(
                    self.controls([(5, 3, stored)]), {"Burner": [[30, shown]]}
                )

    def test_the_last_setting_before_the_charge_is_the_starting_one(self):
        self.assertEqual(
            self.controls([(0, 3, 6.0), (1, 3, 9.0), (8, 3, 8.0)]),
            {"Burner": [[0, 80], [60, 70]]},
        )

    def test_repeats_notes_and_changes_after_the_drop_are_left_out(self):
        self.assertEqual(
            self.controls(
                [(4, 0, 5.0), (6, 0, 5.0), (7, 4, 0.0), (20, 0, 9.0), (21, 0, 11.0)]
            ),
            {"Air": [[20, 40]]},
        )

    def test_events_out_of_order_or_broken_do_no_harm(self):
        self.assertEqual(
            self.controls(
                [(8, 3, 6.0), (4, 3, 9.0), (99, 3, 2.0), (9, 77, 2.0), (9, 3, None)]
            ),
            {"Burner": [[20, 80], [60, 50]]},
        )

    def test_a_renamed_or_unnamed_control(self):
        self.assertEqual(
            self.controls([(4, 0, 5.0), (4, 1, 5.0)], etypes=["Ventilaci\\xf3n", ""]),
            {"Ventilación": [[20, 40]], "Control 2": [[20, 40]]},
        )


class TestFilesThatAreNotRoasts(unittest.TestCase):
    def test_other_files_are_refused_with_a_reason(self):
        for content in (
            b"",
            b"hello",
            b"\x89PNG\r\n\x1a\n\x00\x00",
            b"[1, 2, 3]",
            b"{'a': 1}",
            b"{[]: 1}",
            as_file(tiny())[:-40],
            b"__import__('os').system('true')",
            b"{'timex': open('/etc/passwd').read(), 'timeindex': []}",
            b"[" * 5000,
        ):
            with (
                self.subTest(content=content[:30]),
                self.assertRaisesRegex(ArtisanFileError, "isn't a roast saved by"),
            ):
                read_artisan_roast(content)

    def test_a_huge_file_is_refused_before_it_is_read(self):
        with (
            mock.patch.object(artisan_import.ast, "literal_eval") as literal_eval,
            self.assertRaisesRegex(ArtisanFileError, "too big"),
        ):
            read_artisan_roast(b" " * (artisan_import.MAX_FILE_BYTES + 1))
        literal_eval.assert_not_called()

    def test_values_of_the_wrong_kind_never_crash_it(self):
        # Every field in turn replaced with something Artisan would never write.
        for field in tiny():
            for value in (None, "x", 7, [], {}, [None], [[1]], ["a", "b", "c"], True):
                data = copy.deepcopy(tiny())
                data[field] = value
                with self.subTest(field=field, value=value):
                    try:
                        json.dumps(read_artisan_roast(as_file(data)))
                    except ArtisanFileError:
                        pass


if __name__ == "__main__":
    unittest.main()
