"""RealNetIO with fake sockets: what it sends and how much it reads. The real
socket functions are replaced, so nothing leaves the computer."""

import socket
import ssl

import pytest
from conftest import make_target, private_ip

from network_health import netio, thresholds
from network_health.netio import NetIOError, RealNetIO
from network_health.scan_target import ScanGuard


class FakeTcp:
    def __init__(self, chunks=(), send_error=None):
        self.chunks = list(chunks)
        self.sent = []
        self.timeouts = []
        self.closed = False
        self.send_error = send_error

    def settimeout(self, value):
        self.timeouts.append(value)

    def sendall(self, data):
        if self.send_error:
            raise self.send_error
        self.sent.append(data)

    def recv(self, n):
        if not self.chunks:
            raise socket.timeout()
        return self.chunks.pop(0)[:n]

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def io():
    return RealNetIO(ScanGuard(make_target()))


def connects_to(monkeypatch, sock):
    opened = []

    def create_connection(address, timeout=None):
        opened.append((address, timeout))
        if sock is None:
            raise ConnectionRefusedError()
        return sock

    monkeypatch.setattr(socket, "create_connection", create_connection)
    return opened


def test_closed_port_is_reported_closed(monkeypatch, io):
    connects_to(monkeypatch, None)
    assert io.connect(private_ip(20), 23, 1.0).open is False
    assert io.banner(private_ip(20), 23, 1.0, 1.0, 256).open is False


def test_connect_only_connects_and_sends_nothing(monkeypatch, io):
    sock = FakeTcp()
    opened = connects_to(monkeypatch, sock)
    assert io.connect(private_ip(20), 445, 1.0).open is True
    assert opened == [((private_ip(20), 445), 1.0)]
    assert sock.sent == [] and sock.closed


def test_banner_port_sends_nothing_and_reads_at_most_the_limit(monkeypatch, io):
    sock = FakeTcp([b"A" * 100, b"B" * 400])
    connects_to(monkeypatch, sock)
    result = io.banner(private_ip(20), 21, 1.0, 1.0, 256)
    assert result.open and sock.sent == []
    assert len(result.data) == 256 and result.data.startswith(b"A" * 100 + b"B")


def test_silent_service_gives_an_empty_banner(monkeypatch, io):
    connects_to(monkeypatch, FakeTcp())
    result = io.banner(private_ip(20), 22, 1.0, 0.05, 256)
    assert result.open and result.data == b""


def test_http_head_sends_one_small_head_request(monkeypatch, io):
    sock = FakeTcp([b"HTTP/1.0 200 OK\r\nServer: X\r\n\r\n", b"body that is never read"])
    connects_to(monkeypatch, sock)
    result = io.http_head(private_ip(20), 80, 1.0, 2.0, thresholds.HTTP_MAX_BYTES)
    [request] = sock.sent
    assert request.startswith(b"HEAD / HTTP/1.0\r\n") and request.endswith(b"\r\n\r\n")
    assert b"Authorization" not in request and b"Cookie" not in request
    assert len(request) < 200
    assert result.data.startswith(b"HTTP/1.0 200 OK") and b"never read" not in result.data


def test_http_head_survives_a_failing_send(monkeypatch, io):
    connects_to(monkeypatch, FakeTcp(send_error=OSError("reset")))
    result = io.http_head(private_ip(20), 80, 1.0, 2.0, 2048)
    assert result.open and result.data == b""


class FakeContext:
    """Stands in for ssl.SSLContext. Every context made is kept in `instances`.
    `versions` is what the next handshakes report (one per wrap_socket call), a
    failure is an exception in `fail`; `reject_minimum` and `reject_ciphers` make
    the setup raise, like an OpenSSL that cannot offer old TLS."""

    instances = []
    versions = []
    fail = None
    reject_minimum = None
    reject_ciphers = None

    def __init__(self, protocol):
        self.protocol = protocol
        self.ciphers = None
        self.wrapped = 0
        self._minimum = None
        FakeContext.instances.append(self)

    @property
    def minimum_version(self):
        return self._minimum

    @minimum_version.setter
    def minimum_version(self, value):
        if FakeContext.reject_minimum:
            raise FakeContext.reject_minimum
        self._minimum = value

    def set_ciphers(self, ciphers):
        if FakeContext.reject_ciphers:
            raise FakeContext.reject_ciphers
        self.ciphers = ciphers

    def wrap_socket(self, sock, server_hostname=None):
        self.wrapped += 1
        if FakeContext.fail:
            raise FakeContext.fail
        version = FakeContext.versions.pop(0) if FakeContext.versions else "TLSv1.2"

        class Wrapped:
            def version(self):
                return version

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        assert server_hostname is None
        assert self.verify_mode == ssl.CERT_NONE and self.check_hostname is False
        return Wrapped()


@pytest.fixture
def fake_tls(monkeypatch):
    FakeContext.instances = []
    FakeContext.versions = []
    FakeContext.fail = None
    FakeContext.reject_minimum = None
    FakeContext.reject_ciphers = None
    monkeypatch.setattr(netio.ssl, "SSLContext", FakeContext)
    return FakeContext


def test_tls_handshake_does_not_verify_and_sends_nothing(monkeypatch, io, fake_tls):
    sock = FakeTcp()
    connects_to(monkeypatch, sock)
    result = io.tls_handshake(private_ip(20), 443, 2.0)
    assert result.open and result.tls_version == "TLSv1.2" and result.tls_status == "ok"
    assert sock.sent == []
    [context] = fake_tls.instances
    # The normal handshake is a modern client: nothing is loosened.
    assert context.minimum_version is None and context.ciphers is None


def test_tls_handshake_tells_ok_failed_and_closed_apart(monkeypatch, io, fake_tls):
    connects_to(monkeypatch, FakeTcp())
    fake_tls.fail = ssl.SSLError("not tls")
    failed = io.tls_handshake(private_ip(20), 8443, 2.0)
    assert failed.open and failed.tls_version == "" and failed.tls_status == "failed"
    connects_to(monkeypatch, None)
    closed = io.tls_handshake(private_ip(20), 8443, 2.0)
    assert closed.open is False and closed.tls_status == "closed"
    assert len(fake_tls.instances) == 1            # no handshake without a connection


@pytest.mark.parametrize("version", ["TLSv1", "TLSv1.1"])
def test_legacy_handshake_reports_old_tls_only_to_learn_the_version(
        monkeypatch, io, fake_tls, version):
    sock = FakeTcp()
    opened = connects_to(monkeypatch, sock)
    fake_tls.versions = [version]
    result = io.tls_legacy_handshake(private_ip(20), 443, 2.0)
    assert result.open and result.tls_version == version and result.tls_status == "old"
    assert opened == [((private_ip(20), 443), 2.0)]       # one new connection
    assert sock.sent == [] and sock.closed                # nothing sent after it
    [context] = fake_tls.instances
    assert context.minimum_version.name in ("TLSv1", "TLSv1_1")
    assert context.ciphers == "DEFAULT:@SECLEVEL=0"
    assert context.verify_mode == ssl.CERT_NONE and context.check_hostname is False
    assert context.wrapped == 1


@pytest.mark.parametrize("version", ["TLSv1.2", "TLSv1.3"])
def test_legacy_handshake_that_gets_modern_tls_is_not_reported_as_old(
        monkeypatch, io, fake_tls, version):
    connects_to(monkeypatch, FakeTcp())
    fake_tls.versions = [version]
    result = io.tls_legacy_handshake(private_ip(20), 443, 2.0)
    assert result.open and result.tls_status == "failed" and result.tls_version == ""


def test_legacy_handshake_that_fails_stays_failed_and_a_closed_port_is_closed(
        monkeypatch, io, fake_tls):
    connects_to(monkeypatch, FakeTcp())
    fake_tls.fail = ssl.SSLError("handshake failure")
    result = io.tls_legacy_handshake(private_ip(20), 443, 2.0)
    assert result.open and result.tls_status == "failed" and result.tls_version == ""
    connects_to(monkeypatch, None)
    assert io.tls_legacy_handshake(private_ip(20), 443, 2.0).tls_status == "closed"


@pytest.mark.parametrize("how", ["no_support", "minimum", "ciphers"])
def test_legacy_handshake_says_unknown_when_this_openssl_cannot_offer_old_tls(
        monkeypatch, io, fake_tls, how):
    opened = connects_to(monkeypatch, FakeTcp())
    if how == "no_support":
        monkeypatch.setattr(netio.ssl, "HAS_TLSv1", False, raising=False)
        monkeypatch.setattr(netio.ssl, "HAS_TLSv1_1", False, raising=False)
    elif how == "minimum":
        fake_tls.reject_minimum = ValueError("unsupported protocol version")
    else:
        fake_tls.reject_ciphers = ssl.SSLError("no cipher match")
    result = io.tls_legacy_handshake(private_ip(20), 443, 2.0)
    assert result.open and result.tls_status == "failed" and result.tls_version == ""
    assert opened == []                         # no guess, and no connection for it
    assert all(c.wrapped == 0 for c in fake_tls.instances)


def test_legacy_context_setup_leaves_no_deprecation_warning():
    """Python warns that TLS 1.0/1.1 are deprecated; the setup must not let the
    warning out (it would show in the report output and in the tests). This uses
    the real ssl module and opens no socket."""
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        context = netio._legacy_context()
    assert [str(w.message) for w in caught] == []
    if context is not None:                    # None: this OpenSSL has no old TLS
        assert context.verify_mode == ssl.CERT_NONE and context.check_hostname is False
        assert context.minimum_version.name in ("TLSv1", "TLSv1_1")


def test_every_legacy_context_is_new_and_the_normal_one_is_never_loosened(
        monkeypatch, io, fake_tls):
    connects_to(monkeypatch, FakeTcp())
    fake_tls.fail = ssl.SSLError("x")
    io.tls_handshake(private_ip(20), 443, 2.0)
    io.tls_legacy_handshake(private_ip(20), 443, 2.0)
    io.tls_legacy_handshake(private_ip(20), 443, 2.0)
    normal, legacy1, legacy2 = fake_tls.instances
    assert normal.ciphers is None and normal.minimum_version is None
    assert legacy1 is not legacy2 and legacy1.ciphers and legacy2.ciphers


class FakeUdp:
    def __init__(self, packets=(), fail_on=None):
        self.packets = list(packets)
        self.options = []
        self.bound = None
        self.sent = []
        self.fail_on = fail_on

    def setsockopt(self, level, option, value):
        if self.fail_on == "setsockopt":
            raise OSError("no multicast")
        self.options.append((option, value))

    def bind(self, address):
        self.bound = address

    def settimeout(self, value):
        pass

    def sendto(self, data, address):
        if self.fail_on == "sendto":
            raise OSError("network is unreachable")
        self.sent.append((data, address))

    def recvfrom(self, n):
        if not self.packets:
            raise socket.timeout()
        return self.packets.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_multicast_query_stays_on_the_link_and_collects_answers(monkeypatch, io):
    udp = FakeUdp([(b"one", (private_ip(30), 5353)), (b"two", (private_ip(31), 5353))])
    monkeypatch.setattr(socket, "socket", lambda *a, **k: udp)
    answers = io.multicast_query("224.0.0.251", 5353, b"query", local_ip=private_ip(10),
                                 sends=2, wait=0.05, max_packets=10)
    assert answers == [(private_ip(30), b"one"), (private_ip(31), b"two")]
    assert udp.sent == [(b"query", ("224.0.0.251", 5353))] * 2     # sent twice, to the group
    assert (socket.IP_MULTICAST_TTL, 1) in udp.options             # not past the router
    assert udp.bound == (private_ip(10), 0)


def test_multicast_query_stops_at_the_packet_limit(monkeypatch, io):
    udp = FakeUdp([(b"x", (private_ip(30), 1))] * 20)
    monkeypatch.setattr(socket, "socket", lambda *a, **k: udp)
    answers = io.multicast_query("239.255.255.250", 1900, b"q", local_ip=private_ip(10),
                                 sends=1, wait=0.05, max_packets=5)
    assert len(answers) == 5


@pytest.mark.parametrize("fail_on", ["setsockopt", "sendto"])
def test_multicast_problems_become_netio_error(monkeypatch, io, fail_on):
    udp = FakeUdp(fail_on=fail_on)
    monkeypatch.setattr(socket, "socket", lambda *a, **k: udp)
    with pytest.raises(NetIOError):
        io.multicast_query("224.0.0.251", 5353, b"q", local_ip=private_ip(10), sends=1,
                           wait=0.05, max_packets=5)
