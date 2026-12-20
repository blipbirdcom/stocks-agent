import os
import unittest
from unittest.mock import Mock, patch


class SocialTimelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = dict.fromkeys([
            "NEWS_API_QUERY", "NEWS_API_KEY", "REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET",
            "REDDIT_USER_AGENT", "REDDIT_SUBREDDIT",
        ], "unused")
        with patch.dict(os.environ, env, DB_PATH=":memory:", clear=True), patch("dotenv.load_dotenv"):
            from stocks_agent.data_acquisition import social_media

        cls.social = social_media
        # Never use a previously imported session factory for persistence tests.
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        engine = create_engine("sqlite:///:memory:")
        cls.addClassCleanup(engine.dispose)
        social_media.SocialPost.__table__.create(engine)
        sessions = patch.object(social_media, "SessionLocal", sessionmaker(bind=engine))
        sessions.start()
        cls.addClassCleanup(sessions.stop)

    @patch("requests.get")
    def test_pipeline_persists_only_valid_timeline_posts(self, get):
        page = Mock(status_code=200)
        post = {"id": "101", "text": "News", "createdAt": "Thu Apr 10 16:49:33 +0000 2025"}
        page.json.return_value = {
            "data": {
                "pin_tweet": dict(post, id="pin"),
                "tweets": [dict(post, id="bad", createdAt="invalid"), dict(post, author=None)],
            },
            "has_next_page": True, "next_cursor": "unused",
        }
        get.return_value = page
        with patch.multiple(self.social.config, TWITTERAPI_IO_KEY="old", BLIPBIRD_API_KEY="new"):
            self.social.run_social_pipeline(["source"])
            self.social.run_social_pipeline(["source"])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args.args, ("https://api.blipbird.com/twitter/user/last_tweets",))
        self.assertEqual(get.call_args.kwargs["headers"], {"X-API-Key": "new"})
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        with self.social.SessionLocal() as session:
            row = session.query(self.social.SocialPost).one()
            self.assertEqual((row.post_id, row.author, row.created_at.year), ("101", "source", 2025))

    @patch("requests.get")
    def test_disabled_and_legacy(self, get):
        self.assertEqual(self.social.fetch_twitter_posts(["source"]), [])
        get.assert_not_called()
        get.return_value = Mock(status_code=410)
        with patch.object(self.social.config, "TWITTERAPI_IO_KEY", "old"):
            self.assertEqual(self.social.fetch_twitter_posts(["source"]), [])
        self.assertTrue(get.call_args.args[0].startswith("https://api.twitterapi.io/"))
        self.assertEqual(get.call_args.kwargs["headers"]["X-API-Key"], "old")

    @patch("requests.get")
    def test_provider_error_does_not_switch_hosts(self, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = {"status": "error"}
        with patch.object(self.social.config, "BLIPBIRD_API_KEY", "new"):
            with self.assertLogs(self.social.logger, "ERROR"):
                self.assertEqual(self.social.fetch_twitter_posts(["source"]), [])
        get.assert_called_once()
