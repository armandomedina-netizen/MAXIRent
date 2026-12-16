"""Las consultas a Maxinet no tenían tiempo límite: el 2026-12-16 una no respondió y la corrida quedó
colgada 15 minutos hasta que GitHub la canceló. Ahora cada consulta espera 120 s y se reintenta."""
import pytest
import requests

import maxinet_query_sync as m

CUERPO = b'\xef\xbb\xbf{"respuesta": "ok", "data": []}'


class Sesion:
    def __init__(self, fallos, error=requests.ConnectionError, cuerpo=CUERPO):
        self.fallos, self.error, self.cuerpo, self.llamadas = fallos, error, cuerpo, []

    def post(self, url, data=None, timeout=None):
        self.llamadas.append((url, data, timeout))
        if len(self.llamadas) <= self.fallos:
            raise self.error("sin respuesta")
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


def test_login_tiene_limite_de_espera_y_manda_credenciales(monkeypatch):
    s = Sesion(fallos=0)
    monkeypatch.setattr(m.requests, "Session", lambda: s)
    assert m.login_maxinet() is s
    assert s.llamadas == [("https://maxinet.test/includes/users/AccessValidate.php",
                           {"email": "u", "password": "p"}, 120)]


def test_login_reintenta_ante_un_timeout(monkeypatch):
    s = Sesion(fallos=2, error=requests.Timeout)
    monkeypatch.setattr(m.requests, "Session", lambda: s)
    assert m.login_maxinet() is s
    assert len(s.llamadas) == 3


def test_login_con_credenciales_malas_no_se_reintenta(monkeypatch):
    s = Sesion(fallos=0, cuerpo=b'{"respuesta": "error", "valor": "mal"}')
    monkeypatch.setattr(m.requests, "Session", lambda: s)
    with pytest.raises(RuntimeError, match="Login falló"):
        m.login_maxinet()
    assert len(s.llamadas) == 1


def test_reporte_reintenta_y_pide_onhire_de_hoy(monkeypatch):
    s = Sesion(fallos=1)
    monkeypatch.setattr(m, "login_maxinet", lambda: s)
    df = m.descargar_cargo_de_reservas()
    assert df.empty and list(df.columns) == m.COLUMNAS
    url, datos, limite = s.llamadas[1]
    assert url.endswith("/includes/reportesLP/reporte-cargo_de_reservas.php") and limite == 120
    assert datos["Estatus"] == "ONHIRE" and datos["Desde"] == datos["Hasta"]


def test_reporte_falla_pronto_si_maxinet_no_responde(monkeypatch):
    s = Sesion(fallos=9, error=requests.Timeout)
    monkeypatch.setattr(m, "login_maxinet", lambda: s)
    with pytest.raises(requests.Timeout):
        m.descargar_cargo_de_reservas()
    assert len(s.llamadas) == 3
