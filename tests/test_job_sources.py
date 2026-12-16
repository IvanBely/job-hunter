"""Public feeds and API responses, exercised without network access."""

from io import BytesIO
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from xml.etree import ElementTree

from job_sources import fl_jobs, habr_jobs, habr_opportunity, hh_opportunity
from matching import relevance, salary_evidence


class HabrFeedTests(unittest.TestCase):
    def test_reads_only_rss_and_collapses_overlapping_searches(self):
        document = """<rss version="2.0"><channel>
          <item><title>Senior CRM-маркетолог</title>
            <link>https://career.habr.com/vacancies/123?utm_source=rss</link>
            <pubDate>Mon, 07 Dec 2026 10:00:00 +0300</pubDate>
            <description><![CDATA[<p>CRM &amp; SMM</p><p>Зарплата 200 000 ₽</p>]]></description>
            <category>Яндекс Директ</category>
          </item>
          <item><title>Другое</title><link>https://example.org/vacancies/321</link></item>
        </channel></rss>""".encode()
        with patch("job_sources.urlopen", side_effect=lambda *args, **kwargs: BytesIO(document)) as fetch:
            jobs = list(habr_jobs("2026-12-07"))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["url"], "https://career.habr.com/vacancies/123")
        self.assertEqual(jobs[0]["published"], "2026-12-07T10:00:00+03:00")
        self.assertEqual(jobs[0]["source_excerpt"], "CRM & SMM\nЗарплата 200 000 ₽")
        self.assertEqual(jobs[0]["skills"], ["Яндекс Директ"])
        requests = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual([parse_qs(urlsplit(req.full_url).query)["q"] for req in requests], [["маркетолог"], ["менеджер по маркетингу"]])
        self.assertTrue(all(urlsplit(req.full_url).path == "/vacancies/rss" for req in requests))
        self.assertTrue(all(req.get_header("User-agent").startswith("JobHunter/") for req in requests))

    def test_normalizes_habr_role_and_preserves_salary_from_headline(self):
        listing = ElementTree.fromstring("""<item>
          <title>Требуется «Маркетолог в «Платформу»» (Москва, от 150 000 до 200 000 ₽)</title>
          <link>https://career.habr.com/vacancies/234</link><author>Компания 1</author>
          <description>Полный рабочий день. Можно удалённо. Требуемые навыки:
            #middle, #ЯндексМетрика, #ЯндексДирект, #УправлениеПроектами, #SMM.</description>
        </item>""")
        item = habr_opportunity(listing, "2026-12-07")
        self.assertEqual(item["title"], "Маркетолог в «Платформу»")
        self.assertEqual((item["company"], item["location"]), ("Компания 1", "Москва"))
        self.assertEqual((item["grade"], item["type"], item["work_format"]), ("middle", "employment", "remote"))
        self.assertEqual(item["skills"], ["Яндекс Метрика", "Яндекс Директ", "Управление проектами", "SMM"])
        self.assertTrue(relevance(item))
        salary = salary_evidence(item["pay_excerpt"])
        self.assertEqual((salary["pay_min"], salary["pay_max"], salary["currency"]), (150000, 200000, "RUB"))
        listing.find("title").text = "Требуется «Менеджер по продажам»"
        self.assertFalse(relevance(habr_opportunity(listing, "2026-12-07")))

    def test_unavailable_rss_does_not_fall_back_to_html(self):
        for body in (b"<html>not an RSS feed</html>", b"<rss"):
            with self.subTest(body=body), patch("job_sources.urlopen", return_value=BytesIO(body)) as fetch:
                with self.assertRaises(ValueError):
                    list(habr_jobs("2026-12-07"))
                self.assertEqual(fetch.call_count, 1)


class FlFeedTests(unittest.TestCase):
    FEED = """<rss version="2.0"><channel>
      <item><title>Аудит рекламных кампаний (Бюджет: 15 000  &amp;#8381;)</title>
        <link>https://www.fl.ru/projects/5531369/audit.html</link>
        <description>Сравнить расходы на рекламу с заявками из поиска.</description>
        <category>Реклама и Маркетинг / Аудит контекстной рекламы</category>
        <pubDate>Thu, 03 Dec 2026 13:46:00 GMT</pubDate></item>
      <item><title>Обзвон базы (для всех)</title>
        <link>https://www.fl.ru/projects/5531797/perenos.html</link>
        <description>Пригласить покупателей на встречу.</description>
        <category>Реклама и Маркетинг / Телемаркетинг</category></item>
      <item><title>Курсовая работа по маркетингу (Бюджет: 4 800  &amp;#8381;)</title>
        <link>https://www.fl.ru/projects/5531782/model.html</link>
        <description>Исследование рынка рюкзаков.</description></item>
      <item><title>Чужая ссылка</title><link>https://example.org/projects/1/x.html</link></item>
    </channel></rss>""".encode()

    def test_reads_orders_with_budget_and_keeps_only_relevant_projects(self):
        with patch("job_sources.urlopen", return_value=BytesIO(self.FEED)) as fetch:
            orders = list(fl_jobs("2026-12-09", category=12))
        self.assertEqual(fetch.call_args.args[0].get_header("User-agent"), "JobHunter/1.1")
        self.assertEqual(fetch.call_args.args[0].full_url, "https://www.fl.ru/rss/all.xml?category=12")
        self.assertEqual(len(orders), 3)
        audit = orders[0]
        self.assertEqual((audit["url"], audit["title"]), ("https://www.fl.ru/projects/5531369/", "Аудит рекламных кампаний"))
        self.assertEqual((audit["source"], audit["type"], audit["work_format"]), ("FL.ru", "one_off", "remote"))
        self.assertEqual(audit["published"], "2026-12-03T13:46:00+00:00")
        self.assertTrue(audit["source_excerpt"].startswith("Раздел: Реклама и Маркетинг / Аудит контекстной рекламы\n"))
        salary = salary_evidence(audit["pay_excerpt"], one_off=True)
        self.assertEqual((salary["pay_min"] or salary["pay_max"], salary["pay_unit"]), (15000, "project"))
        self.assertEqual(orders[1]["title"], "Обзвон базы")
        self.assertEqual([relevance(order) for order in orders], [True, False, False])

    def test_unavailable_feed_raises_for_the_source_status(self):
        with patch("job_sources.urlopen", return_value=BytesIO(b"<html></html>")):
            with self.assertRaises(ValueError):
                list(fl_jobs("2026-12-09", category=12))


class HeadHunterApiTests(unittest.TestCase):
    def test_hourly_salary_keeps_its_unit_and_tax(self):
        job = hh_opportunity({
            "alternate_url": "https://hh.ru/vacancy/123", "name": "Маркетолог",
            "salary_range": {"from": "3000", "to": 4500, "currency": "RUR", "gross": False, "mode": {"id": "HOUR"}},
        }, "2026-12-07")
        self.assertEqual((job["pay_min"], job["pay_max"], job["currency"]), (3000, 4500, "RUB"))
        self.assertEqual((job["pay_unit"], job["tax"]), ("hour", "net"))
