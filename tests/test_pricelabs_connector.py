import unittest

from ratelette.connectors.pricelabs import (
    PriceLabsClient,
    PriceLabsCredentials,
    UnsafePriceLabsRoute,
    assert_read_only_route,
)


class RecordingPriceLabsClient(PriceLabsClient):
    def __init__(self):
        super().__init__(PriceLabsCredentials(credential="placeholder"))
        self.calls = []

    def request(self, method, path, *, query=None, body=None):
        assert_read_only_route(method, path)
        self.calls.append({"method": method, "path": path, "query": query, "body": body})
        return {"ok": True, "path": path}


class PriceLabsConnectorTests(unittest.TestCase):
    def test_allowlist_accepts_read_only_routes(self):
        allowed = [
            ("GET", "/listings"),
            ("GET", "/listings/demo-listing"),
            ("GET", "/listings/demo-listing/overrides"),
            ("POST", "/listing_prices"),
            ("GET", "/neighborhood_data"),
        ]

        for method, path in allowed:
            with self.subTest(method=method, path=path):
                assert_read_only_route(method, path)

    def test_allowlist_rejects_write_like_routes(self):
        rejected = [
            ("POST", "/listings"),
            ("PUT", "/listings/demo-listing"),
            ("POST", "/listings/demo-listing/overrides"),
            ("DELETE", "/listings/demo-listing/overrides"),
        ]

        for method, path in rejected:
            with self.subTest(method=method, path=path):
                with self.assertRaises(UnsafePriceLabsRoute):
                    assert_read_only_route(method, path)

    def test_snapshot_uses_only_read_only_calls(self):
        client = RecordingPriceLabsClient()

        snapshot = client.snapshot(
            pms="channex",
            listing_id="demo-listing",
            reason=True,
            include_neighborhood=True,
        )

        self.assertEqual(snapshot["source"], "pricelabs")
        self.assertEqual(snapshot["schema_version"], "ratelette.pricelabs.snapshot/v1")
        self.assertEqual(
            [call["path"] for call in client.calls],
            [
                "/listings/demo-listing",
                "/listings/demo-listing/overrides",
                "/listing_prices",
                "/neighborhood_data",
            ],
        )
        self.assertEqual(client.calls[2]["body"]["listings"], [{"pms": "channex", "id": "demo-listing"}])
        self.assertTrue(client.calls[2]["body"]["reason"])


if __name__ == "__main__":
    unittest.main()
