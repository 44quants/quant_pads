"""Browser-hosted agent classification: webapp class -> host map, and
structural title matching that a chat *about* an agent can't fake."""
import unittest

from quant_pads import app

NAMES = {"devin", "opencode", "claude", "aider", "codex", "gemini",
         "chatgpt", "perplexity", "copilot", "grok"}
BROWSER = app.DEFAULTS["browser_classes"]
HOSTS = app.DEFAULTS["browser_agent_hosts"]


class WebappAgentTest(unittest.TestCase):
    def test_app_window_class_maps_host(self):
        self.assertEqual(
            app._webapp_agent("chrome-gemini.google.com__-Default", HOSTS),
            "gemini")
        self.assertEqual(
            app._webapp_agent("chrome-claude.ai", HOSTS), "claude")
        self.assertEqual(
            app._webapp_agent("chromium-chatgpt.com", HOSTS), "chatgpt")
        self.assertEqual(
            app._webapp_agent("chrome-app.devin.ai__-Default", HOSTS),
            "devin")

    def test_plain_browser_class_is_not_an_app(self):
        self.assertIsNone(app._webapp_agent("google-chrome", HOSTS))
        self.assertIsNone(app._webapp_agent("firefox", HOSTS))
        self.assertIsNone(app._webapp_agent("foot", HOSTS))

    def test_unknown_host(self):
        self.assertIsNone(
            app._webapp_agent("chrome-github.com__-Default", HOSTS))


class TitleAgentTest(unittest.TestCase):
    def test_site_suffix_wins_over_chat_topic(self):
        # the actual bug: a Gemini chat titled "Codex Pricing and
        # Access" classified the ws as codex AND gemini
        self.assertEqual(
            app._title_agent(
                "Codex Pricing and Access - Google Gemini", NAMES),
            "gemini")
        self.assertEqual(
            app._title_agent("Codex - Google Gemini", NAMES), "gemini")

    def test_bare_brand_prefix(self):
        self.assertEqual(
            app._title_agent("Claude - why is the sky blue", NAMES),
            "claude")
        self.assertEqual(app._title_agent("ChatGPT", NAMES), "chatgpt")

    def test_mid_title_mention_is_content_not_app(self):
        self.assertIsNone(
            app._title_agent(
                "I like codex - YouTube - Google Chrome", NAMES))
        self.assertIsNone(
            app._title_agent(
                "Codex Pricing Explained - Google Chrome", NAMES))
        self.assertIsNone(app._title_agent("", NAMES))


class BrowserKlassTest(unittest.TestCase):
    def test_browser_and_app_classes(self):
        self.assertTrue(app._is_browser_klass("google-chrome", BROWSER))
        self.assertTrue(app._is_browser_klass(
            "chrome-gemini.google.com__-Default", BROWSER))
        self.assertFalse(app._is_browser_klass("foot", BROWSER))
        self.assertFalse(app._is_browser_klass("steam", BROWSER))


class MprisBrowserTest(unittest.TestCase):
    def test_browser_player_names(self):
        self.assertTrue(app._mpris_browser(
            "org.mpris.MediaPlayer2.chromium.instance2368", BROWSER))
        self.assertTrue(app._mpris_browser(
            "org.mpris.MediaPlayer2.firefox", BROWSER))
        self.assertFalse(app._mpris_browser(
            "org.mpris.MediaPlayer2.spotify", BROWSER))
        self.assertFalse(app._mpris_browser(
            "org.mpris.MediaPlayer2.vlc", BROWSER))


if __name__ == "__main__":
    unittest.main()
