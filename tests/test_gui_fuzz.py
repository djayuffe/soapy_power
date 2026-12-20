import re, urllib.request, urllib.error
from tests.test_gui_horizon import server  # noqa: F401

ROUTES = re.findall(r"'(/api/[a-z0-9/_-]+)'", open('soapypower/gui.py').read())
BODIES = [b'', b'{', b'null', b'[]', b'"x"', b'{"norad":"x","seconds":-1,"id":[1],"path":"../../etc/passwd"}', b'{"command":{},"values":[]}', b'\xff\xfe']

def test_post_routes_never_500(server):  # noqa: F811
    _, url = server
    bad = []
    for route in sorted(set(ROUTES)):
        for body in BODIES:
            req = urllib.request.Request(url + route, data=body, method='POST', headers={'Content-Type': 'application/json', 'Origin': url})
            try:
                code = urllib.request.urlopen(req, timeout=20).status
            except urllib.error.HTTPError as e:
                code = e.code
            except Exception as e:
                code = repr(e)[:60]
            if not isinstance(code, int) or code >= 500:
                bad.append((route, body[:30], code))
    assert not bad, bad

def test_get_routes_never_500(server):  # noqa: F811
    _, url = server
    bad = []
    for route in sorted(set(ROUTES)):
        for q in ('', '?id=../../x', '?norad=abc', '?session=%00', '?name=' + 'A' * 5000):
            try:
                code = urllib.request.urlopen(url + route + q, timeout=20).status
            except urllib.error.HTTPError as e:
                code = e.code
            except Exception as e:
                code = repr(e)[:60]
            if not isinstance(code, int) or code >= 500:
                bad.append((route, q[:30], code))
    assert not bad, bad
