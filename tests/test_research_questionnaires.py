import re
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import research_questionnaires as questionnaire


class ResearchQuestionnaireTests(unittest.TestCase):
    def test_catalog_has_expected_phases_translations_and_storage_columns(self):
        before = questionnaire.sections_for("before")
        after = questionnaire.sections_for("after")
        self.assertEqual([s["id"] for s in after],
                         ["nrs", "bpi", "stai_state", "stai_trait", "pcs", "maia"])
        self.assertEqual(len(before), 8)
        for section in before:
            self.assertIn("title_en", section)
            self.assertEqual(len(section["instructions"]), len(section["instructions_en"]))
            for field in section["fields"]:
                self.assertIn("label_en", field)
                if "options" in field:
                    self.assertEqual(len(field["options"]), len(field["options_en"]))
        migration = Path("sql/008_research_questionnaires.sql").read_text()
        keys = [field["key"] for field in questionnaire._fields(before)]
        self.assertEqual(len(keys), len(set(keys)))
        for key in keys:
            self.assertRegex(migration, rf"(?m)^        {re.escape(key)} ")

    def test_zero_and_missing_distinct_and_hidden_answers_removed(self):
        _, saved = questionnaire.validate_answers("before", {
            "NrsPain": 0, "Dem11": 1, "Dem12": 2,
            "Srq40Applicable": 1, "Srq40": 0,
        }, 1, submit=False)
        self.assertEqual(saved, {"NrsPain": 0, "Dem11": 1, "Srq40Applicable": 1})
        with self.assertRaisesRegex(ValueError, "missing answer: NrsPain"):
            questionnaire.validate_answers("after", {}, 5, submit=True)
        with self.assertRaisesRegex(ValueError, "unknown questionnaire field"):
            questionnaire.validate_answers("after", {"Dem11": 0}, 0, submit=False)

    def test_save_draft_then_submit_updates_same_row_and_only_submit_completes_trial(self):
        connection = MagicMock()
        cursor = connection.__enter__.return_value.cursor.return_value
        trial = {"Status": "post_assessment", "ParticipantCode": "P001", "IsResearchAdmin": False}
        answers = {}
        for field in questionnaire._fields(questionnaire.sections_for("after")):
            if field["type"] == "scale":
                answers[field["key"]] = field["min"]
            elif field["key"] == "Bpi01":
                answers["Bpi01"] = 1
        with (
            patch.object(questionnaire, "get_connection", return_value=connection),
            patch.object(questionnaire, "_owned_trial", return_value=trial),
            patch.object(questionnaire, "_read_row", side_effect=[{}, {"QuestionnaireVersion": 1}]),
            patch.object(questionnaire, "_has_assessment", return_value=True),
        ):
            draft = questionnaire.save_questionnaire("install", 9, "after", 1, 2, answers, False)
            self.assertFalse(draft["submitted"])
            self.assertEqual(draft["section_index"], 2)
            self.assertEqual(cursor.execute.call_count, 1)
            self.assertIn("INSERT INTO dbo.ResearchQuestionnaires", cursor.execute.call_args.args[0])
            submitted = questionnaire.save_questionnaire(
                "install", 9, "after", 1, 5, answers, True,
            )
        self.assertTrue(submitted["submitted"])
        self.assertEqual(submitted["answers"]["NrsPain"], 0)
        self.assertIn("UPDATE dbo.ResearchQuestionnaires", cursor.execute.call_args_list[1].args[0])
        self.assertIn("Status = N'completed'", cursor.execute.call_args_list[2].args[0])

    def test_open_existing_prevents_retroactive_baseline(self):
        with (
            patch.object(questionnaire, "get_connection"),
            patch.object(questionnaire, "_owned_trial", return_value={
                "Status": "training", "ParticipantCode": "P001", "IsResearchAdmin": False,
            }),
            patch.object(questionnaire, "_read_row", return_value={}),
            patch.object(questionnaire, "_has_assessment", return_value=True),
        ):
            before = questionnaire.open_questionnaire("install", 9, "before")
            self.assertFalse(before["available"])
            self.assertFalse(before["submitted"])

    def test_manager_preview_returns_catalog_without_loading_saved_answers(self):
        trial = {"Status": "pre_assessment", "ParticipantCode": "P001", "IsResearchAdmin": True}
        with (
            patch.object(questionnaire, "get_connection"),
            patch.object(questionnaire, "_owned_trial", return_value=trial),
            patch.object(questionnaire, "_read_row") as read,
        ):
            result = questionnaire.open_questionnaire("install", 9, "after", preview=True)
            self.assertTrue(result["available"])
            self.assertEqual(result["answers"], {})
            self.assertEqual(len(result["sections"]), 6)
            read.assert_not_called()
            trial["IsResearchAdmin"] = False
            with self.assertRaises(LookupError):
                questionnaire.open_questionnaire("install", 9, "after", preview=True)

    def test_demographic_follow_up_stays_conditional(self):
        fields = {field["key"]: field for field in questionnaire._fields(
            questionnaire.sections_for("before")
        )}
        for key in ("Dem17", "Dem19"):
            self.assertEqual(fields[key]["options"][0], "כן")
            self.assertEqual(fields[key + "Detail"]["when"], {"field": key, "values": [0]})
            _, hidden = questionnaire.validate_answers(
                "before", {key: 1, key + "Detail": 3}, 0, submit=False,
            )
            self.assertNotIn(key + "Detail", hidden)
