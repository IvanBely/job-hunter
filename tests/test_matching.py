"""Reproduce near misses using synthetic listings without fetching any sources."""

import unittest

from matching import draft_and_score, is_unmatched_auto_record, relevance, salary_evidence, telegram_job


class RelevanceTest(unittest.TestCase):
    def test_java_mentioned_in_an_unrelated_role(self):
        for title in ("AQA Java Engineer (Mobile)", "QAA на Java", "Flutter-разработчик", "Java Card Developer",
                      "Инженер JavaCard", "Node.js Developer", "Инженер по нагрузочному тестированию",
                      "Инженер по автоматизированному тестированию (Java)", "Java разработчик/Java Developer (стажер)"):
            with self.subTest(title=title):
                self.assertFalse(relevance({
                    "title": title, "type": "employment", "source": "Хабр Карьера",
                    "skills": ["Java", "Docker", "PostgreSQL"],
                }))

    def test_backend_role_with_mobile_clients_and_qa_collaboration(self):
        for title in ("Java backend-разработчик для мобильного приложения",
                      "Senior Java Developer for Flutter apps", "Backend Engineer", "Бэкенд разработчик Java | Python | Go | C++"):
            with self.subTest(title=title):
                self.assertTrue(relevance({
                    "title": title, "type": "employment", "source": "HeadHunter",
                    "skills": ["Java", "Spring Boot"],
                    "source_excerpt": "Совместная работа с командами QA и Flutter.",
                }))

    def test_telegram_classifier_uses_the_same_role_scope(self):
        post = {"body": "", "url": "https://example.test/1", "username": "example",
                "published_at": "2026-01-05"}
        for title, expected in (("Ищем AQA Java Engineer", False),
                                ("Ищем Java backend-разработчика для мобильного приложения", True)):
            with self.subTest(title=title):
                result = telegram_job(post | {"body": title}, "2026-01-05")
                self.assertEqual(result is not None, expected)

    def test_bad_link_in_a_telegram_post_still_allows_the_vacancy_link(self):
        body = "Ищем Senior Java Developer\nПортал: https://[адрес]\nОтклик: https://hh.ru/vacancy/123"
        result = telegram_job({"body": body, "url": "https://example.test/1", "username": "example",
                               "published_at": "2026-01-05"}, "2026-01-05")
        self.assertEqual(result["url"], "https://hh.ru/vacancy/123")

    def test_projects_filtered_by_deliverable_and_stack(self):
        cases = [
            ("Разработать API", "Использовать Node.js, Express и PostgreSQL.", False),
            ("Настроить NodeJS и Docker", "Автоматизация тестового стенда.", False),
            ("Создать сайт обувного магазина", "Нужны каталог, API оплаты и доставка.", False),
            ("Интернет-магазин обуви", "Подключить API оплаты.", False),
            ("Миграция с Node.js на Java", "Перенести API и сверить результаты.", True),
            ("Интеграция каталога магазина", "Нужно связать склад и магазин по API.", True),
            ("Интеграция заказов для интернет-магазина", "Python и API на стороне поставщика.", True),
            ("Оптимизация отчёта PostgreSQL", "Ускорить запрос для каталога обувного магазина.", True),
            ("Восстановить и запустить Telegram-бота на новом VPS", "Бот перестал отвечать.", True),
            ("Парсер данных по сертификатам", "Собрать недостающие поля с сайтов.", True),
            ("Доработка 1С ERP", "Интеграция по API с маркетплейсом.", False),
            ("Лабораторная работа по ipv6", "Скрипт на Python.", False),
            ("Плагин для аренды аккаунтов", "Бот на Python.", False),
        ]
        for title, body, expected in cases:
            with self.subTest(title=title):
                for source in ("Connect", "FL.ru"):
                    self.assertEqual(relevance({"title": title, "source_excerpt": body,
                                                "type": "one_off", "source": source}), expected)

    def test_previous_automatic_results_and_manual_imports(self):
        legacy = {"title": "AQA Java Engineer", "score": 76, "source": "HeadHunter",
                  "availability": "listed", "type": "employment",
                  "origins": [{"source": "HeadHunter", "url": "https://example.test/job/1"}]}
        self.assertTrue(is_unmatched_auto_record(legacy))
        for changes in ({"score": None}, {"origins": []}, {"source": "Ручной подбор"},
                        {"availability": "hh_import_unverified"}, {"title": "Java backend-разработчик"}):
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

    def test_technology_versions_are_not_salary_evidence(self):
        self.assertEqual(salary_evidence("Java 17, Docker 2.4, команда из 10 человек. Зарплата по договорённости."), {})

    def test_bounds_in_different_currencies_are_not_one_range(self):
        self.assertEqual(salary_evidence("От 1000 USD до 2000 EUR в месяц"), {})

    def test_foreign_project_budget_is_not_compared_with_a_ruble_threshold(self):
        profile = {"skills": [], "reference_monthly_rub": 200_000, "reference_project_rub": 10_000}
        item = {"title": "Интеграция каталога", "type": "one_off", "pay_unit": "project",
                "pay_min": 2000, "currency": "USD"}
        ranked = draft_and_score(item, profile, "2026-01-05")
        self.assertEqual(ranked["score"], 52)


if __name__ == "__main__":
    unittest.main()
