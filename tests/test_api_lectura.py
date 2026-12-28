"""Tests de los endpoints de lectura: salud, precios, estrategias y resultados.

Casi todos corren contra un almacén de verdad en una carpeta temporal, porque así
prueban también el lector de disco. El último cambia el lector por uno de mentira
para dejar claro de qué depende un endpoint: del puerto, no del disco (ADR-0006).
"""

from datetime import date

import pytest
from ayudas import aleatorios, llenar
from fastapi.testclient import TestClient

from simulador.api.app import crear_app
from simulador.api.dependencias import ajustes, lector_de_precios, lector_de_resultados
from simulador.api.disco import PreciosEnDisco, ResultadosEnDisco
from simulador.api.modelos import Fuente
from simulador.api.puertos import SinEjecucion
from simulador.backtest.servicio import SERIE_POR_FUENTE, Peticion, lanzar
from simulador.estrategias.registro import ESTRATEGIAS

# Un rango con el cambio de hora de octubre de 2026 dentro: el día 25 tiene 100
# cuartos, así que la API tiene que servirlos sin suponer que un día son 96.
DESDE, HASTA = date(2026, 10, 24), date(2026, 11, 5)


@pytest.fixture
def datos(tmp_path):
    """Una carpeta de datos con precios y un backtest ya guardado."""
    llenar(tmp_path, DESDE, HASTA)
    lanzar(Peticion(inicio=date(2026, 11, 1), fin=date(2026, 11, 3), data_dir=tmp_path))
    return tmp_path


def cliente_de(raiz, precios=None, resultados=None) -> TestClient:
    """La API leyendo de ``raiz``, o de los lectores que se le den."""
    app = crear_app()
    app.dependency_overrides[lector_de_precios] = lambda: precios or PreciosEnDisco(raiz)
    app.dependency_overrides[lector_de_resultados] = lambda: resultados or ResultadosEnDisco(raiz)
    return TestClient(app)


@pytest.fixture
def cliente(datos):
    return cliente_de(datos)


# --- salud y estrategias ------------------------------------------------------


def test_salud(cliente):
    respuesta = cliente.get("/salud")

    assert respuesta.status_code == 200
    assert respuesta.json()["estado"] == "ok"
    assert respuesta.json()["version"]


def test_las_estrategias_salen_del_catalogo(cliente):
    respuesta = cliente.get("/estrategias")

    assert respuesta.status_code == 200
    publicadas = respuesta.json()
    assert [e["nombre"] for e in publicadas] == list(ESTRATEGIAS)
    assert publicadas[0] == {
        "nombre": "oraculo",
        "descripcion": ESTRATEGIAS["oraculo"].descripcion,
        "preve_precios": True,
        "hace_trampa": True,
    }
    assert [e["nombre"] for e in publicadas if e["hace_trampa"]] == ["oraculo"]


def test_las_fuentes_publicadas_son_las_que_conoce_el_simulador():
    """Si el simulador aprende a leer otra fuente, el enum de la API tiene que enterarse."""
    assert {f.value for f in Fuente} == set(SERIE_POR_FUENTE)


# --- precios -------------------------------------------------------------------


def test_los_precios_de_un_rango(cliente):
    respuesta = cliente.get("/precios", params={"desde": "2026-11-01", "hasta": "2026-11-02"})

    assert respuesta.status_code == 200
    precios = respuesta.json()
    assert precios["fuente"] == "esios"
    assert precios["serie"] == "600"
    assert precios["zona"] == "ES"
    assert precios["unidad"] == "EUR/MWh"
    assert precios["dias"] == 2
    assert len(precios["periodos"]) == 96 * 2
    primero = precios["periodos"][0]
    assert primero["duracion_min"] == 15
    assert primero["precio_eur_mwh"] == aleatorios(date(2026, 11, 1)).valores[0]
    # Las 00:00 peninsulares del 1 de noviembre son las 23:00 UTC del 31 de octubre.
    assert primero["inicio"] == "2026-10-31T23:00:00Z"


def test_un_dia_de_cambio_de_hora_trae_sus_100_cuartos(cliente):
    respuesta = cliente.get("/precios", params={"desde": "2026-10-25", "hasta": "2026-10-25"})

    assert respuesta.json()["dias"] == 1
    assert len(respuesta.json()["periodos"]) == 100


def test_un_dia_que_no_esta_descargado_no_sale(cliente):
    """La API no descarga: lo que no está en el almacén, no está."""
    respuesta = cliente.get("/precios", params={"desde": "2026-11-05", "hasta": "2026-11-07"})

    assert respuesta.json()["dias"] == 1
    assert len(respuesta.json()["periodos"]) == 96


def test_una_zona_que_no_se_descargo_no_trae_periodos(cliente):
    respuesta = cliente.get(
        "/precios", params={"desde": "2026-11-01", "hasta": "2026-11-02", "zona": "PT"}
    )

    assert respuesta.status_code == 200
    assert respuesta.json() == {
        "fuente": "esios",
        "serie": "600",
        "zona": "PT",
        "unidad": "EUR/MWh",
        "dias": 0,
        "periodos": [],
    }


@pytest.mark.parametrize(
    ("parametros", "error", "mensaje"),
    [
        ({}, "parametros_invalidos", "desde"),
        ({"desde": "2026-11-01"}, "parametros_invalidos", "hasta"),
        ({"desde": "el-lunes", "hasta": "2026-11-02"}, "parametros_invalidos", "desde"),
        ({"desde": "2026-11-02", "hasta": "2026-11-01"}, "rango_invalido", "es anterior a desde"),
        ({"desde": "2026-01-01", "hasta": "2026-12-31"}, "rango_invalido", "máximo por petición"),
        (
            {"desde": "2026-11-01", "hasta": "2026-11-02", "fuente": "entsoe"},
            "parametros_invalidos",
            "fuente",
        ),
    ],
)
def test_peticiones_de_precios_que_no_se_atienden(cliente, parametros, error, mensaje):
    respuesta = cliente.get("/precios", params=parametros)

    assert respuesta.status_code == 422
    assert respuesta.json()["error"] == error
    assert mensaje in respuesta.json()["detalle"]


# --- resultados ------------------------------------------------------------------


def test_el_listado_de_backtests_guardados(cliente, datos):
    lanzar(Peticion(inicio=date(2026, 11, 4), fin=date(2026, 11, 4), data_dir=datos))

    respuesta = cliente.get("/resultados")

    assert respuesta.status_code == 200
    guardados = respuesta.json()
    assert len(guardados) == 2
    # El más reciente primero: el que acaba de lanzarse.
    assert [g["inicio"] for g in guardados] == ["2026-11-04", "2026-11-01"]
    assert guardados[1]["dias_simulados"] == 3
    assert guardados[1]["estrategias"] == list(ESTRATEGIAS)
    assert guardados[1]["fuente"] == {"fuente": "esios", "serie": "600", "zona": "ES"}


def test_el_detalle_trae_las_reglas_y_las_metricas(cliente):
    nombre = cliente.get("/resultados").json()[0]["nombre"]

    respuesta = cliente.get(f"/resultados/{nombre}")

    assert respuesta.status_code == 200
    resultado = respuesta.json()
    ejecucion = resultado["ejecucion"]
    assert ejecucion["nombre"] == nombre
    assert ejecucion["dias_de_historia"] == 14
    assert ejecucion["hora_de_cierre"] == "12:00:00"
    assert ejecucion["bateria"]["capacidad_mwh"] == 2.0
    assert ejecucion["dias_sin_precios"] == []

    metricas = {m["estrategia"]: m for m in resultado["metricas"]}
    assert list(metricas) == list(ESTRATEGIAS)
    assert metricas["oraculo"]["captura"] == 1.0
    assert metricas["oraculo"]["dias"] == 3
    assert metricas["persistencia"]["captura"] < 1.0
    assert metricas["reposo"]["beneficio_eur"] == 0.0


def test_lo_que_no_esta_definido_sale_como_null(tmp_path):
    """JSON no tiene `nan`: sin oráculo no hay captura, y el reposo no prevé precios."""
    llenar(tmp_path, DESDE, HASTA)
    lanzado = lanzar(
        Peticion(
            inicio=date(2026, 11, 1),
            fin=date(2026, 11, 2),
            estrategias=("reposo",),
            data_dir=tmp_path,
        )
    )
    cliente = cliente_de(tmp_path)

    resultado = cliente.get(f"/resultados/{lanzado.carpeta.name}").json()

    (reposo,) = resultado["metricas"]
    assert reposo["captura"] is None
    assert reposo["error_prevision_eur_mwh"] is None
    assert reposo["peor_racha_desde"] is None


def test_una_ejecucion_que_no_existe(cliente):
    respuesta = cliente.get("/resultados/20991231T000000Z_no-existe")

    assert respuesta.status_code == 404
    assert respuesta.json()["error"] == "no_encontrado"


def test_un_nombre_que_sube_de_carpeta_no_encuentra_nada(cliente):
    """El nombre se busca en la lista de lo guardado, no se convierte en una ruta.

    Aquí llega ``..`` entero al endpoint (los puntos van codificados para que el
    cliente no lo normalice antes): se responde 404, no un 500 ni el contenido de
    otra carpeta. Un nombre con barras ni siquiera llega a esta ruta.
    """
    respuesta = cliente.get("/resultados/%2E%2E")

    assert respuesta.status_code == 404
    assert respuesta.json() == {
        "error": "no_encontrado",
        "detalle": "No hay ningún backtest guardado que se llame '..'",
    }


def test_una_ruta_que_no_existe_tambien_usa_el_cuerpo_de_esta_api(cliente):
    """Hasta los errores del framework hablan igual: un solo formato de error."""
    respuesta = cliente.get("/no-existe")

    assert respuesta.status_code == 404
    assert respuesta.json() == {"error": "no_encontrado", "detalle": "Not Found"}


def test_un_metodo_que_no_toca(cliente):
    respuesta = cliente.post("/salud")

    assert respuesta.status_code == 405
    assert respuesta.json()["error"] == "metodo_no_permitido"


# --- el puerto ---------------------------------------------------------------------


def test_el_endpoint_depende_del_puerto_y_no_del_disco(tmp_path):
    """Con otro lector, la misma API sirve otros datos sin tocar un solo fichero."""

    class DeMentira:
        ficha = {
            "nombre": "20260101T000000Z_2026-01-01_2026-01-01",
            "inicio": "2026-01-01",
            "fin": "2026-01-01",
            "ejecutado": "2026-01-01T00:00:00+00:00",
            "fuente": {"fuente": "redata", "serie": "600", "zona": "ES"},
            "estrategias": ["reposo"],
            "dias_simulados": 1,
        }

        def ejecuciones(self):
            return [self.ficha]

        def ejecucion(self, nombre):
            if nombre != self.ficha["nombre"]:
                raise SinEjecucion(nombre)
            return self.ficha

        def metricas(self, nombre):
            return []

    cliente = cliente_de(tmp_path, resultados=DeMentira())

    assert cliente.get("/resultados").json()[0]["fuente"]["fuente"] == "redata"
    assert not (tmp_path / "resultados").exists()


def test_por_defecto_la_api_lee_de_la_carpeta_de_datos_de_los_ajustes(tmp_path, monkeypatch):
    """Sin nadie que inyecte un lector, los endpoints leen de ``DATA_DIR``."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    ajustes.cache_clear()
    try:
        assert isinstance(lector_de_precios(), PreciosEnDisco)
        # Si estuviera leyendo la carpeta del repositorio, aquí habría ejecuciones.
        assert lector_de_resultados().ejecuciones() == []
    finally:
        ajustes.cache_clear()
