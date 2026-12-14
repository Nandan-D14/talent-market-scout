from unittest import TestCase
from unittest.mock import MagicMock, patch

import httpx

from backend.adzuna import AdzunaError, fetch_page, search_postings


def _mock_response(status_code: int, payload: object = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    if isinstance(payload, Exception):
        response.json.side_effect = payload
    else:
        response.json.return_value = payload
    return response


class AdzunaClientTest(TestCase):
    def test_fetch_page_retries_transient_503_and_timeout_then_succeeds(self) -> None:
        ok = _mock_response(200, {"count": 42, "results": [{"id": "1", "title": "Data Analyst"}]})
        with (
            patch("backend.adzuna.httpx.get") as mock_get,
            patch("backend.adzuna.time.sleep") as mock_sleep,
        ):
            mock_get.side_effect = [
                _mock_response(503),
                httpx.TimeoutException("timed out"),
                ok,
            ]
            page = fetch_page("us", 1, {"what": "Data Analyst"})

        self.assertEqual(page.count, 42)
        self.assertEqual(len(page.results), 1)
        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)

    def test_fetch_page_exhausts_retries_on_timeout_and_network_errors(self) -> None:
        with (
            patch("backend.adzuna.httpx.get", side_effect=httpx.TimeoutException("slow")) as mock_get,
            patch("backend.adzuna.time.sleep") as mock_sleep,
        ):
            with self.assertRaises(AdzunaError) as ctx:
                fetch_page("us", 1, {"what": "Data Analyst"})
        self.assertEqual(ctx.exception.status_code, 504)
        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)

        with (
            patch("backend.adzuna.httpx.get", side_effect=httpx.ConnectError("down")) as mock_get,
            patch("backend.adzuna.time.sleep") as mock_sleep,
        ):
            with self.assertRaises(AdzunaError) as ctx:
                fetch_page("us", 1, {"what": "Data Analyst"})
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)

    def test_fetch_page_fails_fast_on_429_401_and_invalid_json(self) -> None:
        cases = [
            (_mock_response(429), 503, "rate limit"),
            (_mock_response(401), 502, "credentials"),
            (_mock_response(200, ValueError("bad json")), 502, "invalid search response"),
        ]
        for response, expected_code, expected_msg in cases:
            with (
                patch("backend.adzuna.httpx.get", return_value=response) as mock_get,
                patch("backend.adzuna.time.sleep") as mock_sleep,
            ):
                with self.assertRaises(AdzunaError) as ctx:
                    fetch_page("gb", 1, {"what": "Data Analyst"})
                self.assertEqual(ctx.exception.status_code, expected_code)
                self.assertIn(expected_msg, str(ctx.exception))
                self.assertEqual(mock_get.call_count, 1)
                mock_sleep.assert_not_called()

    def test_search_postings_captures_api_total_count_distinct_from_relevant_matches(self) -> None:
        payload = {
            "count": 1250,
            "results": [
                {"id": "1", "title": "Data Analyst"},
                {"id": "2", "title": "Marketing Coordinator"},
            ],
        }
        with (
            patch.dict("os.environ", {"ADZUNA_APP_ID": "id", "ADZUNA_APP_KEY": "key"}),
            patch("backend.adzuna.httpx.get", return_value=_mock_response(200, payload)),
        ):
            results = search_postings("us", "Data Analyst", "Austin", 30, 200, set())

        self.assertIsNone(results.error)
        self.assertEqual(results.api_total_count, 1250)
        self.assertEqual(list(results.postings.keys()), ["1"])
