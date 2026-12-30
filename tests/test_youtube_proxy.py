import pytest

from ytwatch import youtube
from ytwatch.youtube import WatchError, _Quiet, _explain, _ydl, proxy_url, redact_secrets


def test_ydl_receives_proxy_when_set(monkeypatch):
    monkeypatch.setenv("YTWATCH_PROXY", "  http://alice:s3cr3t@relay.local:8888  ")
    ydl = _ydl()
    assert ydl.params["proxy"] == "http://alice:s3cr3t@relay.local:8888"


def test_ydl_omits_proxy_when_unset_or_blank(monkeypatch):
    monkeypatch.delenv("YTWATCH_PROXY", raising=False)
    assert proxy_url() is None
    assert "proxy" not in _ydl().params

    monkeypatch.setenv("YTWATCH_PROXY", "   ")
    assert proxy_url() is None
    assert "proxy" not in _ydl().params


@pytest.mark.parametrize("bad_proxy", [
    "socks5://user:supersecret@127.0.0.1:1080",
    "socks4://user:supersecret@127.0.0.1:1080",
    "https://user:supersecret@relay.local:8443",
    "relay.local:8888",
    "http://",
    "http://[invalid",
    "http://relay.local:notaport",
])
def test_refuses_non_http_and_malformed_proxies_without_leaking_password(monkeypatch, bad_proxy):
    monkeypatch.setenv("YTWATCH_PROXY", bad_proxy)
    with pytest.raises(WatchError) as exc_info:
        _ydl()
    assert "supersecret" not in str(exc_info.value)


def test_password_never_appears_in_explain_or_quiet_warnings(monkeypatch):
    secret = "p@ssw0rd_secret_99"
    monkeypatch.setenv("YTWATCH_PROXY", f"http://relayuser:p%40ssw0rd_secret_99@100.64.0.1:8888")

    err = Exception(
        "ERROR: Unable to download webpage: http://relayuser:p%40ssw0rd_secret_99@100.64.0.1:8888 "
        f"(also {secret})"
    )
    explained = _explain(err)
    assert "p%40ssw0rd_secret_99" not in str(explained)
    assert secret not in str(explained)
    assert "100.64.0.1:8888" in str(explained)

    quiet = _Quiet()
    quiet.warning("Retrying via http://relayuser:p%40ssw0rd_secret_99@100.64.0.1:8888")
    quiet.error(f"Auth failed with {secret}")
    assert len(quiet.warnings) == 2
    for msg in quiet.warnings:
        assert "p%40ssw0rd_secret_99" not in msg
        assert secret not in msg
    assert "http://relayuser:***@100.64.0.1:8888" in quiet.warnings[0]


def test_redact_secrets_strips_inline_url_passwords_even_without_env(monkeypatch):
    monkeypatch.delenv("YTWATCH_PROXY", raising=False)
    cleaned = redact_secrets("failed on https://bob:topsecret@proxy.example:3128/path")
    assert "topsecret" not in cleaned
    assert cleaned == "failed on https://bob:***@proxy.example:3128/path"


def test_explain_messages(monkeypatch):
    monkeypatch.delenv("YTWATCH_PROXY", raising=False)

    bot_err = _explain(Exception("ERROR: [youtube] Sign in to confirm you're not a bot."))
    assert str(bot_err) == "YouTube is blocking this computer's internet address. Set up the relay: see 'Servers' in the README."

    rate_err = _explain(Exception("ERROR: HTTP Error 429: Too Many Requests"))
    assert str(rate_err) == "YouTube is rate-limiting this computer. Wait 30-60 minutes and try again."

    # Without YTWATCH_PROXY, ConnectionError is not reported as a relay outage.
    plain_conn = _explain(ConnectionRefusedError("Connection refused"))
    assert "relay is not answering" not in str(plain_conn)


@pytest.mark.parametrize("err", [
    Exception("ERROR: Unable to connect to proxy http://u:pw1234@100.64.0.1:8888"),
    Exception("ProxyError: Cannot connect to proxy"),
    Exception("Tunnel connection failed: 502 Bad Gateway"),
    ConnectionRefusedError("Connection refused"),
    ConnectionError("Connection reset"),
])
def test_explain_relay_unreachable_when_proxy_set(monkeypatch, err):
    monkeypatch.setenv("YTWATCH_PROXY", "http://u:pw1234@100.64.0.1:8888")
    explained = _explain(err)
    assert str(explained) == "Your home computer's relay is not answering. It may be asleep or off."
    assert "pw1234" not in str(explained)


def test_bot_refusal_through_the_relay_does_not_say_to_set_up_the_relay(monkeypatch):
    monkeypatch.setenv("YTWATCH_PROXY", "http://ytwatch:secret-pw@100.64.0.1:8899")
    text = str(_explain(Exception("ERROR: [youtube] Sign in to confirm you're not a bot.")))
    assert "even through the relay" in text and "Set up" not in text


def _fake_answers(monkeypatch, answers):
    """Each answer is a video dict, or None for YouTube's "not a bot" refusal."""
    class Fake:
        def __init__(self, opts): self.log = opts["logger"]
        def __enter__(self): return self
        def __exit__(self, *args): return False

        def extract_info(self, url, download=False):
            answer = answers.pop(0)
            if answer is None:
                self.log.warning("[youtube] Sign in to confirm you're not a bot.")
                return {"duration": None}
            return answer

    monkeypatch.setattr(youtube.yt_dlp, "YoutubeDL", Fake)
    waits = []
    monkeypatch.setattr(youtube.time, "sleep", waits.append)
    return waits


def test_refusals_through_the_relay_are_retried(monkeypatch):
    monkeypatch.setenv("YTWATCH_PROXY", "http://ytwatch:secret-pw@100.64.0.1:8899")
    waits = _fake_answers(monkeypatch, [None, None, {"duration": 9}])
    assert youtube.extract("aircAruvnKk")[0] == {"duration": 9}
    assert waits == [0, 3, 8]
    _fake_answers(monkeypatch, [None, None, None])
    assert "even through the relay" in youtube.fetch_info("aircAruvnKk")["problem"]


def test_refusals_without_a_relay_are_not_retried(monkeypatch):
    monkeypatch.delenv("YTWATCH_PROXY", raising=False)
    waits = _fake_answers(monkeypatch, [None])
    assert "Set up the relay" in youtube.fetch_info("aircAruvnKk")["problem"]
    assert waits == [0]
