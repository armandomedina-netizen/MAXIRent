"""Las consultas a Maxinet que no pasan por _post_con_reintentos tiraban la corrida completa ante una desconexión
breve (RemoteDisconnected en VOR Cliente, 2026-12-11)."""
import pytest
import requests

import maxinet_sync as m


class Sesion:
    def __init__(self, fallos, cuerpo=b'\xef\xbb\xbf{"respuesta": "ok", "data": [[1]]}'):
        self.fallos, self.llamadas, self.cuerpo = fallos, [], cuerpo

    def post(self, url, data=None, timeout=None):
        self.llamadas.append((url, data, timeout))
        if len(self.llamadas) <= self.fallos:
            raise requests.ConnectionError("RemoteDisconnected")
        r = requests.Response()
        r._content = self.cuerpo
        r.status_code = 200
        return r


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    monkeypatch.setenv("MAXINET_BASE_URL", "https://maxinet.test/")
    monkeypatch.setenv("MAXINET_USER", "u")
    monkeypatch.setenv("MAXINET_PASS", "p")
    monkeypatch.setattr(m.time, "sleep", lambda s: None)


def test_vor_cliente_reintenta_una_desconexion():
    s = Sesion(fallos=2)
    assert m.descargar_vor_cliente(s, "2026-12-10") == [[1]]
    assert len(s.llamadas) == 3 and s.llamadas[0][1] == {"Fecha": "2026-12-10"} and s.llamadas[0][2] == 120


def test_vor_cliente_falla_si_se_agotan_los_intentos():
    s = Sesion(fallos=9)
    with pytest.raises(requests.ConnectionError):
        m.descargar_vor_cliente(s, "2026-12-10")
    assert len(s.llamadas) == 3


def test_login_reintenta_y_manda_credenciales(monkeypatch):
    s = Sesion(fallos=1)
    monkeypatch.setattr(m.requests, "Session", lambda: s)
    assert m.login_maxinet() is s
    assert len(s.llamadas) == 2 and s.llamadas[1][1] == {"email": "u", "password": "p"}
    assert s.llamadas[1][0] == "https://maxinet.test/includes/users/AccessValidate.php" and s.llamadas[1][2] == 120


def test_login_con_credenciales_malas_no_se_reintenta(monkeypatch):
    s = Sesion(fallos=0, cuerpo=b'{"respuesta": "error", "valor": "mal"}')
    monkeypatch.setattr(m.requests, "Session", lambda: s)
    with pytest.raises(RuntimeError, match="Login falló"):
        m.login_maxinet()
    assert len(s.llamadas) == 1
