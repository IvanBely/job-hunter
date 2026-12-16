"""Reproduce near misses using synthetic listings without fetching any sources."""

import unittest

from matching import draft_and_score, is_unmatched_auto_record, relevance, salary_evidence, telegram_job


class RelevanceTest(unittest.TestCase):
    def test_unrelated_roles_despite_marketing_context(self):
        for title in ("Менеджер по продажам рекламы", "Ассистент маркетолога", "Рекрутер для маркетологов",
                      "Менеджер проектов", "Специалист по учёту", "Управляющий магазином"):
            with self.subTest(title=title):
                self.assertFalse(relevance({"title": title, "skills": ["CRM", "SMM"],
                                            "source_excerpt": "В одной команде с маркетологом."}))

    def test_related_roles_and_variants(self):
        for title in ("Менеджер по маркетингу", "Руководитель маркетинговых проектов",
                      "CRM-маркетолог", "Бренд-менеджер", "SMM - менеджер", "Product Marketing Manager",
                      "Менеджер по продвижению", "Ведущий маркетолог для сети магазинов"):
            with self.subTest(title=title):
                self.assertTrue(relevance({"title": title}))

    def test_telegram_classifier_uses_the_same_role_scope(self):
        post = {"body": "", "url": "https://example.test/1", "username": "example",
                "published_at": "2026-01-05"}
        for title, expected in (("Ищем менеджера по продажам", False),
                                ("Ищем маркетолога для бренда одежды", True)):
            with self.subTest(title=title):
                result = telegram_job(post | {"body": title}, "2026-01-05")
                self.assertEqual(result is not None, expected)

    def test_bad_link_in_a_telegram_post_still_allows_the_vacancy_link(self):
        body = "Ищем CRM-маркетолога\nПортал: https://[адрес]\nОтклик: https://hh.ru/vacancy/123"
        result = telegram_job({"body": body, "url": "https://example.test/1", "username": "example",
                               "published_at": "2026-01-05"}, "2026-01-05")
        self.assertEqual(result["url"], "https://hh.ru/vacancy/123")

    def test_project_labels_alone_do_not_establish_relevance(self):
        cases = [
            ("Аудит рекламы", "Сравнить объявления по CPL.", True),
            ("Создать сайт для маркетолога", "Лендинг для рекламы.", False),
            ("Нужна помощь", "Раздел: Реклама и Маркетинг / Исследования", False),
            ("Подготовить запуск", "Нужен медиаплан на месяц.", True),
            ("Обзвон базы", "Работа с рекламными заявками.", False),
            ("Серия писем для магазина", "Собрать триггерный сценарий.", True),
            ("Накрутка подписчиков", "Продвижение в соцсетях.", False),
            ("Опрос", "Анализ конкурентов и исследование рынка.", True),
            ("Курсовая работа", "Нужна маркетинговая стратегия.", False),
        ]
        for title, body, expected in cases:
            with self.subTest(title=title):
                for source in ("Connect", "FL.ru"):
                    self.assertEqual(relevance({"title": title, "source_excerpt": body,
                                                "type": "one_off", "source": source}), expected)

    def test_previous_automatic_results_and_manual_imports(self):
        legacy = {"title": "Менеджер по продажам", "score": 76, "source": "HeadHunter",
                  "availability": "listed", "type": "employment",
                  "origins": [{"source": "HeadHunter", "url": "https://example.test/job/1"}]}
        self.assertTrue(is_unmatched_auto_record(legacy))
        for changes in ({"score": None}, {"origins": []}, {"source": "Ручной подбор"},
                        {"availability": "hh_import_unverified"}, {"title": "Менеджер по маркетингу"}):
            with self.subTest(changes=changes):
                self.assertFalse(is_unmatched_auto_record(legacy | changes))


class SalaryEvidenceTest(unittest.TestCase):
    def test_salary_ranges_and_bounds_preserve_units_currency_and_tax(self):
        cases = [
            ("Вилка: 250–350 тыс. ₽ в месяц на руки", (250_000, 350_000, "RUB", "month", "net")),
            ("Зарплата от 250 до 350 тыс. ₽ в месяц до вычета налогов", (250_000, 350_000, "RUB", "month", "gross")),
            ("От 150 000 ₽ до 200 000 ₽.", (150_000, 200_000, "RUB", None, None)),
            ("Salary from 3000 to 4000 USD monthly gross", (3000, 4000, "USD", "month", "gross")),
            ("Salary: $3,000–$4,000 per month", (3000, 4000, "USD", "month", None)),
            ("Зарплата до 380 000 ₽ в месяц", (None, 380_000, "RUB", "month", None)),
            ("Зарплата от 250 000 ₽ в месяц", (250_000, None, "RUB", "month", None)),
            ("Ставка: 4 500 ₽ в час", (4500, 4500, "RUB", "hour", None)),
            ("Budget: $1200", (1200, 1200, "USD", "project", None)),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                result = salary_evidence(text, one_off=text.startswith("Budget"))
                self.assertEqual(tuple(result[k] for k in ("pay_min", "pay_max", "currency", "pay_unit", "tax")), expected)

    def test_ad_spend_is_not_compensation(self):
        self.assertEqual(salary_evidence("Бюджет на рекламу 500 000 ₽ в месяц. CPL до 800 ₽"), {})
        self.assertEqual(salary_evidence("Рекламный бюджет 700 000 ₽\nЗарплата 130 000 ₽ в месяц")["pay_min"], 130000)

        self.assertEqual(salary_evidence("Бюджет на рекламу 500 000 ₽, зарплата 170 000 ₽")["pay_min"], 170000)

    def test_bounds_in_different_currencies_are_not_one_range(self):
        self.assertEqual(salary_evidence("От 1000 USD до 2000 EUR в месяц"), {})

    def test_foreign_project_budget_is_not_compared_with_a_ruble_threshold(self):
        profile = {"skills": [], "reference_monthly_rub": 200_000, "reference_project_rub": 10_000}
        item = {"title": "Аудит рекламы", "type": "one_off", "pay_unit": "project",
                "pay_min": 2000, "currency": "USD"}
        ranked = draft_and_score(item, profile, "2026-01-05")
        self.assertEqual(ranked["score"], 52)


if __name__ == "__main__":
    unittest.main()
