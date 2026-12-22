import http.client
import os
from urllib.parse import urlparse

from tests.test_gui_horizon import server  # noqa: F401

TRAVERSAL = ['/files/../../etc/passwd', '/files/..%2f..%2fetc%2fpasswd', '/files/%2e%2e/%2e%2e/etc/passwd', '/files//etc/passwd',
             '/files/a%00b', '/artifacts/../../etc/passwd', '/artifacts/expert-x/..%2f..%2fx', '/geoqfh/../gui.py', '/geoqfh/%2e%2e/gui.py',
             '/..%2fgui.py', '/%2e%2e/gui.py', '/gui.py', '/web/index.html', '/options.json%00.js']


def raw(url, method, path, headers=None, body=None):
    host = urlparse(url)
    conn = http.client.HTTPConnection(host.hostname, host.port, timeout=15)
    conn.request(method, path, body=body, headers=headers or {})
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, data, dict(response.getheaders())


def test_traversal_never_leaks(server):  # noqa: F811
    _, url = server
    for path in TRAVERSAL:
        status, data, _ = raw(url, 'GET', path)
        assert status in (400, 403, 404), (path, status)
        assert b'root:' not in data and b'import ' not in data[:2000], path


def test_foreign_host_and_origin_are_refused(server):  # noqa: F811
    _, url = server
    status, _, _ = raw(url, 'GET', '/api/state', {'Host': 'evil.example'})
    assert status in (400, 403, 421)
    status, _, _ = raw(url, 'POST', '/api/probe', {'Origin': 'http://evil.example', 'Content-Type': 'application/json'}, b'{}')
    assert status in (400, 403)
    status, _, _ = raw(url, 'POST', '/api/probe', {'Content-Type': 'text/plain'}, b'{}')
    assert status in (400, 403, 415)


def test_oversized_body_is_refused(server):  # noqa: F811
    control, url = server
    try:
        status, _, _ = raw(url, 'POST', '/api/plan', {'Content-Type': 'application/json', 'Origin': url, 'X-CSRF-Token': control.token}, b'{"x":"' + b'A' * (20 * 1024 * 1024) + b'"}')
    except ConnectionError:
        return  # the server closed the connection without reading the body: refused
    assert status in (400, 413)


def test_pages_carry_security_headers(server):  # noqa: F811
    _, url = server
    for path in ('/', '/geoqfh/'):
        status, _, headers = raw(url, 'GET', path)
        lowered = {k.lower(): v for k, v in headers.items()}
        assert status == 200
        assert 'default-src' in lowered['content-security-policy']
        assert lowered.get('x-content-type-options') == 'nosniff'


def test_symlink_out_of_the_session_tree_is_not_served(server):  # noqa: F811
    control, url = server
    import tempfile

    outside_dir = tempfile.mkdtemp(prefix='outside-')
    outside = os.path.join(outside_dir, 'secret.txt')
    with open(outside, 'w') as stream:
        stream.write('TOP-SECRET')
    folder = control.sessions / 'scan-20260101-000000-1-AAAAAA'
    folder.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, folder / 'leak.txt')
    for path in ('/files/scan-20260101-000000-1-AAAAAA/leak.txt', '/artifacts/scan-20260101-000000-1-AAAAAA/leak.txt'):
        _, data, _ = raw(url, 'GET', path)
        assert b'TOP-SECRET' not in data, path
