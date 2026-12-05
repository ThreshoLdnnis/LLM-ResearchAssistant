import unittest
from unittest.mock import Mock, patch

import open_desktop
from finrag import web


class LiveNewsRouteTests(unittest.TestCase):
    def test_incremental_endpoint_uses_background_snapshot_and_disables_caching(self):
        state = {"items": [], "cursor": 37, "status": "idle", "sources_failed": [], "has_more": False}
        with patch.object(web.NEWS_STREAM, "snapshot", return_value=state) as snapshot, web.app.test_client() as client:
            response = client.get("/api/news/live?after=37&limit=12")
            self.assertEqual(response.get_json(), state)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            snapshot.assert_called_once_with(after=37, limit=12)
            for suffix in ("after=-1", "after=apple", "limit=0", "limit=101"):
                self.assertEqual(client.get("/api/news/live?" + suffix).status_code, 400)
            self.assertEqual(snapshot.call_count, 1)

    def test_desktop_server_starts_worker_before_accepting_any_browser_request(self):
        events = []
        stream = Mock()
        stream.start.side_effect = lambda: events.append("start")
        stream.stop.side_effect = lambda: events.append("stop")
        server = Mock()
        server.serve_forever.side_effect = lambda: events.append("serve")
        with patch.object(open_desktop, "NEWS_STREAM", stream), patch.object(open_desktop, "make_server") as make:
            make.return_value.__enter__.return_value = server
            open_desktop.serve_desktop()
        self.assertEqual(events, ["start", "serve", "stop"])
