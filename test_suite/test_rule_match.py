"""规则页关键词匹配：链接/单词内部不误命中。"""
import unittest

from app import rule_match
def hit(text, keywords="snow,epx,eplayerx,雪佬", regex=0):
    return rule_match.match_rule({"keywords": keywords, "regex": regex}, text)


class RuleMatchTests(unittest.TestCase):
    def test_link_and_word_internal_do_not_hit(self):
        for text in (
            "xxx.com/hdjsjdjepxqwsx",
            "https://example.com/epx",
            "https://example.com/a?epx=1",
            "snowman",
            "epx_bot",
            "@epx_bot 你好",
        ):
            with self.subTest(text=text):
                self.assertFalse(hit(text))

    def test_standalone_word_still_hits(self):
        for text in (
            "epx",
            "今天 epx 一下",
            "看看 eplayerx 这个",
            "雪佬说的",
            "snow man",
            "epx，来",
        ):
            with self.subTest(text=text):
                self.assertTrue(hit(text))

    def test_link_plus_standalone_still_hits(self):
        self.assertTrue(hit("https://example.com/epx 另外 epx"))

    def test_regex_mode_keeps_user_expression(self):
        pattern = r"(?i)(?<![A-Za-z0-9_@./?&=#%+\-])(?:snow|epx|eplayerx|雪佬)(?![A-Za-z0-9_@./?&=#%+\-])"
        self.assertFalse(hit("xxx.com/hdjsjdjepxqwsx", pattern, 1))
        self.assertFalse(hit("https://example.com/epx", pattern, 1))
        self.assertFalse(hit("snowman", pattern, 1))
        self.assertTrue(hit("今天 epx 一下", pattern, 1))
        self.assertTrue(hit("雪佬说的", pattern, 1))


if __name__ == "__main__":
    unittest.main()
