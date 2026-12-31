"""The Import from Artisan page: choose a file, review it, save it as an ordinary roast."""

import copy
import io
import json
import re
import unittest
from unittest import mock

from artisan_samples import make_samples

import app
import calibration_report
from artisan_import import MAX_FILE_BYTES

OWNER = "owner@example.com"
ROASTERS = {
    "drum-c": {
        "name": "Drum C",
        "values": {
            "profile_grid_minutes": 6,  # shorter than the sample roast on purpose
            "green_weight_min_g": 100,
            "green_weight_max_g": 300,  # and lighter
            "has_temp_readout": True,
            "temp_unit": "C",
            "temp_min": 15,
            "temp_max": 260,
        },
    },
    "bullet": {
        "name": "Aillio Bullet R2",
        "values": {
            "profile_grid_minutes": 18,
            "has_temp_readout": True,
            "temp_unit": "C",
        },
    },
}
PROFILES = {
    "p-long": {
        "name": "Long drum",
        "roaster_id": "drum-c",
        "style": "espresso",
        "temps": [90, None, 130] + [None] * 11,
        "owner": OWNER,
    },
    "p-bullet": {
        "name": "Bullet plan",
        "roaster_id": "bullet",
        "temps": [100] * 18,
        "owner": OWNER,
    },
    "p-theirs": {
        "name": "Not mine",
        "roaster_id": "drum-c",
        "temps": [100] * 6,
        "owner": "someone@example.com",
    },
}
OLD_RECORD = {
    "date": "09/07/2026",
    "bean_name": "Mysore Nuggets",
    "green_weight": 202.3,
    "finished_weight": 175.2,
    "total_roast_time": 450,
    "time_of_first_crack": 375,
    "roast_profile_id": None,
    "roaster_id": "drum-c",
    "temp_unit": "F",
    "profile_style": "drip",
    "target_temps": [320] * 12,
    "actual_temps": [320] * 7 + [None] * 5,
    "owner": OWNER,
}


class ImportTestCase(unittest.TestCase):
    def setUp(self):
        self.records = {"old": copy.deepcopy(OLD_RECORD)}
        for name, value in (
            ("roast_records", self.records),
            ("roast_profiles", copy.deepcopy(PROFILES)),
            ("roasters", ROASTERS),
        ):
            patcher = mock.patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(app, "save_roast_records")
        self.save = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = app.app.test_client()
        self.log_in(OWNER)

    def log_in(self, email):
        with self.client.session_transaction() as sess:
            sess["user_email"] = email

    def upload(self, content, name="roast.alog"):
        response = self.client.post(
            "/roasts/import",
            data={"roast_file": (io.BytesIO(content), name)},
            content_type="multipart/form-data",
        )
        return response.get_data(as_text=True)

    def sample(self, name):
        return self.upload((make_samples.FOLDER / name).read_bytes())

    def changed(self, **overrides):
        """The complete sample with some of its fields replaced."""
        roast = make_samples.kaleido()
        roast.update(overrides)
        return self.upload(repr(roast).encode())

    def form(self, body, **overrides):
        """What a browser would send back for a review page."""
        fields = {}
        for tag in re.findall(r"<input[^>]*>", body):
            name = re.search(r'name="([^"]+)"', tag)
            if name:
                fields[name.group(1)] = re.search(r'value="([^"]*)"', tag).group(1)
        for name, options in re.findall(
            r'<select name="([^"]+)".*?>(.*?)</select>', body, re.DOTALL
        ):
            chosen = re.search(r'value="([^"]*)" selected', options)
            fields[name] = chosen.group(1) if chosen else ""
        fields.update(overrides)
        return fields

    def save_review(self, body, **overrides):
        return self.client.post("/roasts/import", data=self.form(body, **overrides))

    def imported(self):
        return [record for key, record in self.records.items() if key != "old"]

    def assert_refused(self, response, words):
        body = response if isinstance(response, str) else response.get_data(True)
        error = re.search(r'<p class="import-error"[^>]*>(.*?)</p>', body, re.DOTALL)
        self.assertIsNotNone(error, "no error shown")
        self.assertIn(words, error.group(1).replace("&#39;", "'"))
        self.assertEqual(self.imported(), [])
        self.save.assert_not_called()


class TestChoosingAFile(ImportTestCase):
    def test_it_is_linked_from_the_list_and_the_profile_picker(self):
        for url in ("/roasts", "/roasts/new"):
            with self.subTest(url=url):
                body = self.client.get(url).get_data(as_text=True)
                self.assertIn('href="/roasts/import"', body)

    def test_it_needs_a_login(self):
        response = app.app.test_client().get("/roasts/import")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_the_page_offers_a_file(self):
        body = self.client.get("/roasts/import").get_data(as_text=True)
        self.assertIn('type="file"', body)
        self.assertNotIn("Save roast", body)

    def test_no_file_or_a_wrong_one_says_so(self):
        self.assert_refused(self.client.post("/roasts/import", data={}), "Choose the")
        self.assert_refused(self.upload(b"", name=""), "Choose the")
        self.assert_refused(self.upload(b"\x89PNG"), "isn't a roast saved by Artisan")
        self.assert_refused(self.sample("no-drop-mark.alog"), "no DROP mark")

    def test_a_huge_upload_gets_a_message_not_a_crash(self):
        self.assert_refused(self.upload(b" " * (MAX_FILE_BYTES + 1)), "too big")
        self.assert_refused(self.upload(b" " * (MAX_FILE_BYTES * 2)), "too big")


class TestTheReview(ImportTestCase):
    def test_nothing_is_saved_until_it_is_reviewed(self):
        self.sample("kaleido-complete.alog")
        self.assertEqual(self.imported(), [])
        self.save.assert_not_called()

    def test_it_is_filled_in_from_the_file(self):
        body = self.sample("kaleido-complete.alog")
        fields = self.form(body)
        self.assertEqual(fields["bean_name"], "Sample: Café Aurora, natural")
        self.assertEqual(fields["date"], "12/06/2026")
        self.assertEqual(fields["green_weight"], "800")
        self.assertEqual(fields["finished_weight"], "681")
        self.assertRegex(fields["first_crack"], r"^8:\d\d$")
        self.assertIn("<td>10:08</td>", body)
        self.assertIn("Kaleido Serial", body)
        self.assertIn("Air (4), Drum (1), Burner (5)", body)
        self.assertIn("readings, in °C", body)
        self.assertNotIn("Not in the file", body)

    def test_it_says_what_the_file_lacks(self):
        body = self.sample("bullet-gaps.alog")
        fields = self.form(body)
        self.assertEqual((fields["finished_weight"], fields["first_crack"]), ("", ""))
        self.assertIn("Not in the file. Weigh the roasted beans", body)
        self.assertIn("Not marked in the file.", body)
        self.assertIn("readings, in °F", body)

    def test_an_untitled_roast_takes_its_beans_as_its_name(self):
        fields = self.form(self.sample("sr900-cold-start.alog"))
        self.assertEqual(
            fields["bean_name"], "Sample: Brazil Sul de Minas, pulped natural"
        )

    def test_a_roaster_with_the_same_name_is_preselected(self):
        self.assertEqual(
            self.form(self.sample("bullet-gaps.alog"))["roaster_id"], "bullet"
        )
        self.assertEqual(
            self.form(self.sample("kaleido-complete.alog"))["roaster_id"], ""
        )

    def test_only_profiles_that_could_be_compared_are_offered(self):
        celsius = self.sample("kaleido-complete.alog")
        self.assertIn("Long drum", celsius)
        self.assertNotIn("Not mine", celsius)
        self.assertNotIn("Long drum", self.sample("bullet-gaps.alog"))

    def test_text_from_the_file_is_shown_as_text(self):
        body = self.changed(
            title='<script>alert("x")</script>',
            roastertype="<img src=x>",
            beans="<b>beans</b>",
        )
        for raw in ('<script>alert("x")', "<img src=x>", "<b>beans</b>"):
            self.assertNotIn(raw, body)


class TestSaving(ImportTestCase):
    def test_a_complete_file_needs_only_the_roaster(self):
        body = self.sample("kaleido-complete.alog")
        response = self.save_review(body, roaster_id="drum-c")
        self.assertEqual(response.status_code, 302)
        self.save.assert_called_once_with(self.records)
        (record,) = self.imported()
        self.assertEqual(record["bean_name"], "Sample: Café Aurora, natural")
        self.assertEqual(record["owner"], OWNER)
        self.assertEqual(record["roaster_id"], "drum-c")
        self.assertEqual(record["temp_unit"], "C")
        self.assertEqual(record["total_roast_time"], 608)
        self.assertEqual(record["ambient_temp"], 14.5)
        self.assertEqual(record["profile_style"], "drip")
        self.assertIsNone(record["roast_profile_id"])
        self.assertEqual(len(record["actual_temps"]), 10)
        self.assertEqual(record["target_temps"], [None] * 10)
        self.assertEqual(
            sorted(record["artisan"]),
            ["beans", "controls", "curve", "dry_end", "id", "notes", "roaster"],
        )
        self.assertEqual(json.loads(json.dumps(record)), record)

    def test_it_has_every_field_a_typed_in_roast_has(self):
        self.save_review(self.sample("kaleido-complete.alog"), roaster_id="drum-c")
        self.client.post(
            "/roasts/new/p-long",
            data={
                "date": "12/01/2026",
                "bean_name": "Typed in",
                "green_weight": "200",
                "finished_weight": "170",
                "roast_time": "10:00",
                "first_crack": "8:00",
            },
        )
        imported, typed = self.imported()
        self.assertEqual(set(imported) - {"artisan"}, set(typed))

    def test_existing_roasts_are_not_touched(self):
        self.save_review(self.sample("kaleido-complete.alog"), roaster_id="drum-c")
        self.assertEqual(self.records["old"], OLD_RECORD)

    def test_the_gaps_are_filled_by_the_user(self):
        body = self.sample("bullet-gaps.alog")
        self.save_review(body, finished_weight="428.5", first_crack="9:10")
        (record,) = self.imported()
        self.assertEqual(record["finished_weight"], 428.5)
        self.assertEqual(record["time_of_first_crack"], 550)
        self.assertEqual(record["temp_unit"], "F")  # the file's, not the roaster's

    def test_a_profile_supplies_the_targets_and_the_style(self):
        body = self.sample("kaleido-complete.alog")
        self.save_review(body, roaster_id="drum-c", profile_id="p-long")
        (record,) = self.imported()
        self.assertEqual(record["roast_profile_id"], "p-long")
        self.assertEqual(record["profile_style"], "espresso")
        self.assertEqual(record["target_temps"], [90, 90] + [130] * 12)
        self.assertEqual(record["actual_temps"][10:], [None] * 4)

    def test_a_style_can_be_chosen_without_a_profile(self):
        body = self.sample("kaleido-complete.alog")
        self.save_review(body, roaster_id="drum-c", style="espresso")
        self.assertEqual(self.imported()[0]["profile_style"], "espresso")

    def test_bad_answers_are_explained_and_kept(self):
        body = self.sample("kaleido-complete.alog")
        for overrides, words in (
            ({"roaster_id": ""}, "Choose a roaster"),
            ({"roaster_id": "nope"}, "Choose a roaster"),
            ({"bean_name": ""}, "Bean name is required"),
            ({"date": "12/06/2999"}, "future"),
            ({"green_weight": "0"}, "between 1 and"),
            ({"finished_weight": "801"}, "the green weight (800 g)"),
            ({"finished_weight": "nan"}, "numeric value"),
            ({"first_crack": ""}, "MM:SS"),
            ({"first_crack": "10:08"}, "total roast time"),
            ({"style": "tea"}, "profile style"),
            ({"profile_id": "p-bullet"}, "for another roaster"),
            ({"profile_id": "p-theirs"}, "from the list, or none"),
            ({"profile_id": "gone"}, "from the list, or none"),
        ):
            with self.subTest(overrides=overrides):
                answers = {"roaster_id": "drum-c", "bean_name": "Kept", **overrides}
                response = self.save_review(body, **answers)
                self.assert_refused(response, words)
                again = self.form(response.get_data(as_text=True))
                self.assertEqual(again["bean_name"], answers["bean_name"])
                self.assertTrue(again["roast"])

    def test_an_altered_roast_is_refused(self):
        body = self.sample("kaleido-complete.alog")
        roast = self.form(body)["roast"]
        for altered in ("", "nonsense", roast[:-1], "A" + roast):
            with self.subTest(altered=altered[:10]):
                self.assert_refused(
                    self.save_review(body, roaster_id="drum-c", roast=altered),
                    "Choose the file again",
                )

    def test_an_impossible_ambient_temperature_is_dropped(self):
        body = self.changed(ambientTemp=451)
        self.save_review(body, roaster_id="drum-c")
        self.assertIsNone(self.imported()[0]["ambient_temp"])

    def test_the_roaster_is_remembered_for_the_same_machine(self):
        self.save_review(self.sample("kaleido-complete.alog"), roaster_id="drum-c")
        self.assertEqual(self.form(self.changed(roastUUID="b"))["roaster_id"], "drum-c")
        self.log_in("someone@example.com")
        self.assertEqual(self.form(self.changed(roastUUID="b"))["roaster_id"], "")


class TestImportingTwice(ImportTestCase):
    def test_the_same_roast_is_not_saved_twice(self):
        body = self.sample("kaleido-complete.alog")
        self.save_review(body, roaster_id="drum-c")
        (record_id,) = set(self.records) - {"old"}
        for again in (
            self.sample("kaleido-complete.alog"),
            self.save_review(body, roaster_id="drum-c").get_data(as_text=True),
        ):
            self.assertIn("already imported this roast", again)
            self.assertIn(f'href="/roasts/{record_id}"', again)
        self.assertEqual(len(self.imported()), 1)

    def test_another_account_can_import_it(self):
        self.save_review(self.sample("kaleido-complete.alog"), roaster_id="drum-c")
        self.log_in("someone@example.com")
        self.assertIn("Save roast", self.sample("kaleido-complete.alog"))

    def test_after_deleting_it_can_be_imported_again(self):
        self.save_review(self.sample("kaleido-complete.alog"), roaster_id="drum-c")
        (record_id,) = set(self.records) - {"old"}
        self.client.post(f"/roasts/{record_id}/delete")
        self.assertIn("Save roast", self.sample("kaleido-complete.alog"))


class TestTheRoastPage(ImportTestCase):
    def page(self, record_id):
        return self.client.get(f"/roasts/{record_id}").get_data(as_text=True)

    def config(self, body):
        found = re.search(
            r'<script id="roast-curve-config" type="application/json">(.*?)</script>',
            body,
            re.DOTALL,
        )
        return json.loads(found.group(1)) if found else None

    def import_sample(self, name, **answers):
        self.save_review(self.sample(name), **answers)
        return next(key for key in self.records if key != "old")

    def test_it_draws_the_curve_the_controls_and_the_marks(self):
        record_id = self.import_sample("kaleido-complete.alog", roaster_id="drum-c")
        body = self.page(record_id)
        config = self.config(body)
        artisan = self.records[record_id]["artisan"]
        self.assertEqual(config["curve"], artisan["curve"])
        self.assertEqual(config["controls"], artisan["controls"])
        self.assertEqual(config["totalSeconds"], 608)
        self.assertEqual(
            [mark["name"] for mark in config["marks"]], ["Dry end", "First crack"]
        )
        self.assertIn('id="curve-chart"', body)
        self.assertIn('id="controls-chart"', body)
        self.assertNotIn('id="temp-chart"', body)
        self.assertIn("Imported from Artisan (Kaleido Serial)", body)
        self.assertIn("Beans: Ethiopia Guji", body)
        self.assertIn("Eased the burner off", body)

    def test_first_crack_is_marked_where_the_user_put_it(self):
        record_id = self.import_sample(
            "bullet-gaps.alog", finished_weight="428", first_crack="9:10"
        )
        marks = self.config(self.page(record_id))["marks"]
        self.assertIn({"name": "First crack", "at": 550}, marks)

    def test_a_chosen_profile_is_drawn_too(self):
        record_id = self.import_sample(
            "kaleido-complete.alog", roaster_id="drum-c", profile_id="p-long"
        )
        config = self.config(self.page(record_id))
        self.assertEqual(config["targetTemps"][:3], [90, 90, 130])

    def test_a_roast_with_no_control_changes_has_no_empty_chart(self):
        body = self.changed(specialevents=[])
        self.save_review(body, roaster_id="drum-c")
        record_id = next(key for key in self.records if key != "old")
        page = self.page(record_id)
        self.assertIn('id="curve-chart"', page)
        self.assertNotIn('id="controls-chart"', page)

    def test_any_other_roast_keeps_its_page(self):
        body = self.page("old")
        self.assertIsNone(self.config(body))
        self.assertIn('id="temp-chart"', body)
        self.assertNotIn("Imported from Artisan", body)
        self.assertNotIn("roast_curve.js", body)


class TestTheRestOfTheApp(ImportTestCase):
    def setUp(self):
        super().setUp()
        self.save_review(self.sample("kaleido-complete.alog"), roaster_id="drum-c")
        (self.record_id,) = set(self.records) - {"old"}

    def test_the_list_the_csv_and_the_roast_page_show_it(self):
        for url in ("/roasts", "/roasts/export", f"/roasts/{self.record_id}"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn("Café Aurora", response.get_data(as_text=True))

    def test_the_calibration_report_counts_it(self):
        report = calibration_report.build_report(self.records, ROASTERS, "test")
        self.assertIn("Drum C", report)

    def test_the_startup_migration_leaves_it_alone(self):
        before = copy.deepcopy(self.records[self.record_id])
        app.migrate_roaster_ids(ROASTERS, {}, self.records, "drum-c")
        app.migrate_profile_styles({}, self.records)
        self.assertEqual(self.records[self.record_id], before)


if __name__ == "__main__":
    unittest.main()
