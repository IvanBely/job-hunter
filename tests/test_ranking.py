"""Regression cases for explaining the existing matching rules."""

import unittest

from matching import draft_and_score


class RankingTest(unittest.TestCase):
    profile = {
        "skills": ["CRM", "SMM", "Медиапланирование", "Позиционирование", "ROMI", "CPL", "Аналитика"],
        "reference_monthly_rub": 200_000,
        "reference_project_rub": 10_000,
    }

    def rank(self, title="Маркетолог", **fields):
        record = draft_and_score({"title": title, **fields}, self.profile, "2026-12-07")
        parts = record["score_breakdown"]
        self.assertEqual(sum(part["points"] for part in parts), record["score"])
        return record, [part["points"] for part in parts]

    def test_six_skills_count_and_maximum_score(self):
        record, points = self.rank("Senior CRM-маркетолог", skills=self.profile["skills"], type="part_time",
                                   work_format="remote", currency="RUB", pay_unit="month", pay_max=200_000)
        self.assertEqual(record["matches"], self.profile["skills"])
        self.assertEqual(points, [44, 24, 12, 8, 8, 7, -3])
        self.assertEqual((record["score"], record["priority"]), (100, "A"))

    def test_stale_underbudget_project_and_office(self):
        record, points = self.rank(type="one_off", work_format="office", currency="RUB",
                                   pay_unit="project", pay_max=9_999, published="2026-11-22")
        self.assertEqual(points, [44, 0, 8, -5, -9, -9])
        self.assertEqual((record["score"], record["priority"]), (29, "C"))

    def test_middle_low_monthly_pay_and_fourteen_day_boundary(self):
        record, points = self.rank("Middle CRM-маркетолог", type="employment", work_format="hybrid",
                                   currency="RUB", pay_unit="month", pay_max=199_999, published="2026-11-23")
        self.assertEqual(points, [44, 4, 6, -4])
        self.assertEqual(record["score"], 50)

    def test_missing_pay_is_a_question_and_no_penalty(self):
        record, points = self.rank(type="employment", work_format="hybrid")
        self.assertEqual(points, [44, 0])
        self.assertIn("зарплатную вилку", record["letter"])


if __name__ == "__main__":
    unittest.main()
