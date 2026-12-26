"""Who the request is from, once a reverse proxy stands in front of the bridge.

Login throttling and CAPTCHA count by address, and behind a proxy every visitor arrives wearing the proxy's. Read without
checking who delivered it, the forwarded chain would let anyone write who gets throttled.
"""
from __future__ import annotations

from php_runner import php


def _client_address(remote: str, forwarded: str | None, trusted: str) -> str:
    return php("out(TrustedProxy::clientAddress($data['remote'], $data['forwarded'], TrustedProxy::parseList($data['trusted'])));",
               remote=remote, forwarded=forwarded, trusted=trusted)


def test_with_no_proxy_configured_the_header_is_never_read() -> None:
    # The default. Anyone can send X-Forwarded-For; nobody asked us to believe it.
    assert _client_address("203.0.113.9", "1.2.3.4", "") == "203.0.113.9"


def test_a_header_from_an_untrusted_peer_is_ignored() -> None:
    assert _client_address("203.0.113.9", "1.2.3.4", "198.51.100.7") == "203.0.113.9"


def test_the_client_is_taken_from_a_trusted_proxy() -> None:
    assert _client_address("198.51.100.7", "203.0.113.9", "198.51.100.7") == "203.0.113.9"


def test_our_own_hops_are_skipped_from_the_right() -> None:
    """Two proxies of ours in the chain; the visitor is the first address to
    their left that nobody vouches for."""
    chain = "203.0.113.9, 198.51.100.7, 198.51.100.8"
    assert _client_address("198.51.100.8", chain, "198.51.100.7 198.51.100.8") == "203.0.113.9"


def test_an_address_written_as_a_range_of_one_is_that_address_and_a_slip_is_named() -> None:
    """Left out without a word, 203.0.113.10/32 would make everybody behind the proxy one visitor to the limits."""
    assert _client_address("198.51.100.7", "203.0.113.9", "198.51.100.7/32") == "203.0.113.9"
    assert _client_address("2001:db8::7", "203.0.113.9", "2001:db8::7/128") == "203.0.113.9"
    assert _client_address("2001:db8::7", "203.0.113.9", "2001:db8::/32") == "2001:db8::7", "a whole range is trusted by nobody"
    listed = "198.51.100.7/32, 203.0.113.l0 vps.example.org 10.0.0.0/8 ::1"
    assert php("out(TrustedProxy::unreadable($data['listed']));", listed=listed) == ["203.0.113.l0", "vps.example.org", "10.0.0.0/8"]


def test_a_spoofed_prefix_cannot_reach_past_a_hop_we_cannot_read() -> None:
    """Everything left of an unreadable hop could have been invented by the
    client, so the chain stops being evidence there."""
    assert _client_address("198.51.100.7", "1.2.3.4, nonsense", "198.51.100.7") == "198.51.100.7"


def test_an_empty_or_absent_header_leaves_the_peer() -> None:
    assert _client_address("198.51.100.7", None, "198.51.100.7") == "198.51.100.7"
    assert _client_address("198.51.100.7", "", "198.51.100.7") == "198.51.100.7"


def test_ipv6_is_compared_by_value_not_by_spelling() -> None:
    # ::1 and 0:0:0:0:0:0:0:1 are the same address written two ways.
    assert _client_address("0:0:0:0:0:0:0:1", "203.0.113.9", "::1") == "203.0.113.9"


def test_brackets_and_padding_a_proxy_adds_are_stripped() -> None:
    assert _client_address("198.51.100.7", " [2001:db8::5] ", "198.51.100.7") == "2001:db8::5"


def _is_https(remote: str, direct: bool, proto: str | None, trusted: str) -> bool:
    return php("out(TrustedProxy::isHttps($data['remote'], $data['direct'], $data['proto'], TrustedProxy::parseList($data['trusted'])));",
               remote=remote, direct=direct, proto=proto, trusted=trusted)


def test_our_own_tls_always_counts() -> None:
    assert _is_https("203.0.113.9", True, None, "") is True


def test_without_a_trusted_proxy_the_header_cannot_claim_tls() -> None:
    """Otherwise any visitor could assert their plaintext connection is secure,
    and the session cookie would go out with Secure over plain HTTP."""
    assert _is_https("203.0.113.9", False, "https", "") is False
    assert _is_https("203.0.113.9", False, "https", "198.51.100.7") is False


def test_a_trusted_proxy_may_report_the_visitor_spoke_https() -> None:
    assert _is_https("198.51.100.7", False, "https", "198.51.100.7") is True
    assert _is_https("198.51.100.7", False, "HTTPS", "198.51.100.7") is True


def test_a_trusted_proxy_reporting_plain_http_is_believed_too() -> None:
    assert _is_https("198.51.100.7", False, "http", "198.51.100.7") is False
    assert _is_https("198.51.100.7", False, None, "198.51.100.7") is False


def test_a_chain_is_read_from_the_right_where_our_own_proxy_wrote() -> None:
    """Only the last entry was written by the peer we trust.

    A proxy that appends hands on whatever the visitor sent, so the first entry would let a plain-HTTP visitor claim HTTPS.
    """
    assert _is_https("198.51.100.7", False, "https, http", "198.51.100.7") is False
    assert _is_https("198.51.100.7", False, "http, https", "198.51.100.7") is True
    assert _is_https("198.51.100.7", False, "http,  HTTPS ", "198.51.100.7") is True
    assert _is_https("198.51.100.7", False, "https,", "198.51.100.7") is False
