from datetime import date
import unittest
from unittest.mock import patch

import constants
from get_data.gather_news import list_news, parse_article, tag_backfill
from format_data.architect.patchones_suggestions_match import AI_request as judge
from format_data.separate_patchnotes import AI_request as cutter


class NewsLanguageTests(unittest.TestCase):
    def test_parser_preserves_source_language_and_reads_both_date_formats(self):
        for lang, raw_date in [("ru", "29 октября 2026"), ("en", "29 October 2026")]:
            with self.subTest(lang=lang):
                html = (
                    '<h1 class="en-article__title">Title</h1>'
                    f'<time class="en-article__date">{raw_date}</time>'
                    '<div class="en-news-item__content"><p>Source text</p></div>'
                )
                row = parse_article.parse(html, 10, lang=lang)
                self.assertEqual(row["lang"], lang)
                self.assertEqual(row["published_at"], date(2026, 10, 29))
                self.assertEqual(row["text"], "Source text")

    def test_listing_uses_requested_language_without_collecting_other_links(self):
        html = '<a href="/ru/news/show/10-test-ru/">RU</a><a href="/en/news/show/20-test-en/">EN</a>'
        for lang, expected in [("ru", [10]), ("en", [20])]:
            with self.subTest(lang=lang), patch.object(list_news.fetch, "get", side_effect=[html, None]) as fetch, \
                    patch.object(list_news.time, "sleep"):
                self.assertEqual(list_news.collect(lang=lang), expected)
                self.assertEqual([c.args[0] for c in fetch.call_args_list], [f"/{lang}/news/", f"/{lang}/news/page/2/"])

    def test_english_classification_never_reuses_russian_id_lists(self):
        plan, _ = tag_backfill.build_plan([(77, "Unrelated title"), (10, "Update 1.2"),
                                           (11, "Making Enlisted a Better Place №75")], lang="en")
        self.assertNotIn(77, plan)
        self.assertEqual(plan, {10: constants.PATCH_TAG, 11: constants.PATCH_TAG})

    def test_judge_sends_language_and_only_the_individual_change(self):
        candidate = {"id": 1, "type": "feature", "published_at": "2026-02-01", "patchnote": "Added a tank",
                     "scope": "UNWANTED_SCOPE", "proof": "UNWANTED_QUOTE"}
        for lang in ("ru", "en"):
            with self.subTest(lang=lang), patch.object(judge, "ask_or", return_value=[{"id": "1"}]) as ask:
                items, error = judge.judge("Add a tank", "2026-01-01", [candidate], constants.OR_MODEL, lang)
                self.assertIsNone(error)
                self.assertEqual(items, [{"id": "1"}])
                payload, sent_lang = ask.call_args.args
                self.assertEqual(sent_lang, lang)
                self.assertNotIn("UNWANTED", payload)
                self.assertTrue(payload.startswith(judge.system_prompt[lang]["suggestion"]))
                self.assertTrue(judge.get_system_instruction(lang).strip())

    def test_english_cut_keeps_english_output_without_changing_russian_prompt(self):
        with patch.object(cutter.AI_requests, "LLM_request", return_value="{}") as ask:
            cutter.separate(["English source"], lang="en")
            self.assertIn("in English", ask.call_args.kwargs["prompt"])
            cutter.separate(["Russian source"], lang="ru")
            self.assertEqual(ask.call_args.kwargs["prompt"], cutter.SYSTEM_INSTRUCTION)


if __name__ == "__main__":
    unittest.main()
