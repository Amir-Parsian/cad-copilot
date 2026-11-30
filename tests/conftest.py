import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class FakeHttp:
    """Stands in for HttpClient: records requests and replays canned responses."""

    def __init__(self, events=None, json_response=None, error=None):
        self.events = events or []
        self.json_response = json_response
        self.error = error
        self.requests = []

    def stream_sse(self, url, headers, body, cancel=None):
        self.requests.append({"url": url, "headers": headers, "body": json.loads(json.dumps(body))})
        if self.error is not None:
            raise self.error
        for ev in self.events:
            if isinstance(ev, tuple):
                yield ev
            else:
                yield None, json.dumps(ev) if not isinstance(ev, str) else ev

    def post_json(self, url, headers, body, cancel=None):
        self.requests.append({"url": url, "headers": headers, "body": json.loads(json.dumps(body))})
        if self.error is not None:
            raise self.error
        return self.json_response

    def get_json(self, url, headers, cancel=None):
        self.requests.append({"url": url, "headers": headers})
        return self.json_response


@pytest.fixture
def fake_http():
    return FakeHttp
