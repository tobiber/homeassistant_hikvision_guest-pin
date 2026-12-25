"""Tests for the event search of the client (no Home Assistant needed)."""

import logging
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from hikvision_userpin import client as client_module
from hikvision_userpin.client import HikvisionClient

START = datetime(2026, 1, 1)
END = datetime(2026, 1, 8)
PAGE_SIZE = 30
SECRET = "CARD12345678"


def _page(status, count, major=5, minor=75):
    acs = {
        "responseStatusStrg": status,
        "numOfMatches": count,
        "totalMatches": count,
    }
    if count:
        acs["InfoList"] = [
            {"major": major, "minor": minor, "employeeNoString": SECRET}
            for _ in range(count)
        ]
    return {"AcsEvent": acs}


def _client(*bodies):
    """Client answering with the given bodies; the last one repeats forever.

    ``client.conds`` records a copy of every AcsEventCond that was sent.
    """
    client = HikvisionClient("http://device", "admin", "secret")
    client.conds = []
    queue = list(bodies)

    def send(method, url, payload=None):
        client.conds.append(dict(payload["AcsEventCond"]))
        body = queue.pop(0) if len(queue) > 1 else queue[0]
        resp = MagicMock(status_code=200)
        if isinstance(body, dict):
            resp.json.return_value = body
            resp.text = str(body)
        else:
            resp.json.side_effect = ValueError("no json")
            resp.text = body
        return resp

    client._send = send
    return client


def test_pagination_more_then_ok():
    client = _client(_page("MORE", PAGE_SIZE), _page("MORE", PAGE_SIZE), _page("OK", 7))
    events = client.search_events(START, END, major=5, minor=75)

    assert len(events) == 67
    assert [c["searchResultPosition"] for c in client.conds] == [0, 30, 60]
    assert {(c["major"], c["minor"]) for c in client.conds} == {(5, 75)}


def test_default_search_is_unfiltered():
    client = _client(_page("OK", 1))
    client.search_events(START, END)
    assert (client.conds[0]["major"], client.conds[0]["minor"]) == (0, 0)


def test_search_id_is_constant_per_search_and_unique_between_searches():
    client = _client(_page("MORE", 30), _page("OK", 1), _page("MORE", 30), _page("OK", 1))
    client.search_events(START, END)
    client.search_events(START, END)
    ids = [c["searchID"] for c in client.conds]
    assert ids[0] == ids[1]
    assert ids[2] == ids[3]
    assert ids[0] != ids[2]


def test_no_match_is_an_empty_result(caplog):
    client = _client(_page("NO MATCH", 0))
    with caplog.at_level(logging.INFO):
        assert client.search_events(START, END, major=5, minor=8) == []
    assert len(client.conds) == 1
    assert not caplog.records


def test_page_limit_returns_partial_result_with_warning(caplog):
    client = _client(_page("MORE", PAGE_SIZE))
    events = client.search_events(START, END, major=5, minor=75, max_pages=3)
    assert len(events) == 90
    assert len(client.conds) == 3
    assert "page limit" in caplog.text
    assert SECRET not in caplog.text


def test_exactly_max_pages_is_not_reported_as_incomplete(caplog):
    client = _client(_page("MORE", PAGE_SIZE), _page("OK", 5))
    assert len(client.search_events(START, END, max_pages=2)) == 35
    assert not caplog.records


def test_deadline_returns_partial_result_with_warning(caplog, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(client_module, "time", MagicMock(monotonic=lambda: now[0]))
    client = _client(_page("MORE", PAGE_SIZE))
    send = client._send

    def slow_send(*args):
        now[0] += 10
        return send(*args)

    client._send = slow_send
    events = client.search_events(START, END, deadline=25)
    assert len(events) == 90
    assert "time limit" in caplog.text


def test_rejection_with_http_200_raises():
    client = _client({"statusCode": 6, "subStatusCode": "notSupport"})
    with pytest.raises(ConnectionError, match="notSupport"):
        client.search_events(START, END, major=5, minor=99)


def test_response_bodies_are_not_logged(caplog):
    with caplog.at_level(logging.DEBUG):
        _client(f"broken {SECRET}").search_events(START, END)
        _client({"AcsEvent": {"employeeNoString": SECRET}}).search_events(START, END)
    assert caplog.records
    assert SECRET not in caplog.text
