"""Tests de la descarga incremental de REData al almacén, sin red."""

from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import respuestas_redata as falso
import respx
from respuestas_redata import QUINCE_MIN, URL, rangos_pedidos

from simulador.ingesta.almacen import Almacen
from simulador.ingesta.descarga import descargar_redata
from simulador.ingesta.redata import SERIE_PVPC, URL_BASE, ClienteREData, serie_desde_brutos
from simulador.ingesta.tablas import COLUMNAS


@pytest.fixture
def cliente():
    with httpx.Client(base_url=URL_BASE) as http:
        yield ClienteREData(http=http)


@pytest.fixture
def almacen(tmp_path):
    return Almacen(tmp_path)


@pytest.fixture
def api():
    """La API simulada: responde a cualquier rango con días completos."""
    with respx.mock:
        yield respx.get(URL).mock(side_effect=falso.responder_rango)


def test_guarda_un_parquet_canonico_por_dia_y_el_bruto(cliente, almacen, api):
    resumen = descargar_redata(cliente, almacen, date(2026, 11, 26), date(2026, 11, 27))

    assert resumen.guardados == [("600", date(2026, 11, 26)), ("600", date(2026, 11, 27))]
    assert resumen.errores == [] and resumen.incompletos == []
    assert rangos_pedidos(api) == [("2026-11-26", "2026-11-27")]

    datos = almacen.leer("redata", "600", date(2026, 11, 26), date(2026, 11, 27))
    assert tuple(datos.columns) == COLUMNAS
    assert len(datos) == 2 * 96
    assert set(datos["duracion"]) == {QUINCE_MIN}
    assert set(datos["zona"]) == {"ES"} and set(datos["unidad"]) == {"EUR/MWh"}

    # El bruto es la respuesta entera (con el PVPC incluido) y se puede reprocesar.
    [bruto] = map(Path, resumen.brutos)
    assert bruto.parent == almacen.raiz / "bruto" / "redata" / "precios-mercados-tiempo-real"
    assert bruto.name.startswith("2026-11-26_2026-11-27__")
    assert len(serie_desde_brutos([bruto.read_bytes()]).puntos) == 2 * 96
    assert len(serie_desde_brutos([bruto.read_bytes()], SERIE_PVPC).puntos) == 2 * 24


def test_no_vuelve_a_pedir_los_dias_que_ya_tiene(cliente, almacen, api):
    descargar_redata(cliente, almacen, date(2026, 11, 26), date(2026, 11, 27))
    api.reset()

    resumen = descargar_redata(cliente, almacen, date(2026, 11, 26), date(2026, 11, 27))

    assert api.calls.call_count == 0
    assert resumen.guardados == []
    assert resumen.ya_estaban == [date(2026, 11, 26), date(2026, 11, 27)]


def test_solo_pide_los_huecos_del_rango(cliente, almacen, api):
    for dia in (date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 8)):
        descargar_redata(cliente, almacen, dia, dia)
    api.reset()

    resumen = descargar_redata(cliente, almacen, date(2026, 11, 1), date(2026, 11, 10))

    assert rangos_pedidos(api) == [
        ("2026-11-01", "2026-11-02"),
        ("2026-11-05", "2026-11-07"),
        ("2026-11-09", "2026-11-10"),
    ]
    assert len(resumen.guardados) == 7
    assert len(resumen.ya_estaban) == 3


def test_un_hueco_largo_se_pide_en_tramos_de_31_dias(cliente, almacen, api):
    descargar_redata(cliente, almacen, date(2026, 1, 1), date(2026, 2, 10))

    assert rangos_pedidos(api) == [("2026-01-01", "2026-01-31"), ("2026-02-01", "2026-02-10")]
    assert len(list((almacen.raiz / "canonico" / "redata" / "600").iterdir())) == 41


def test_forzar_vuelve_a_descargar_y_sobrescribe(cliente, almacen, api):
    descargar_redata(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27))
    api.reset()

    resumen = descargar_redata(
        cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), forzar=True
    )

    assert api.calls.call_count == 1
    assert resumen.guardados == [("600", date(2026, 11, 27))]


def test_varias_series_salen_de_una_sola_peticion(cliente, almacen, api):
    resumen = descargar_redata(
        cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), series=("600", SERIE_PVPC)
    )

    assert api.calls.call_count == 1
    assert resumen.guardados == [("600", date(2026, 11, 27)), (SERIE_PVPC, date(2026, 11, 27))]
    pvpc = almacen.leer("redata", SERIE_PVPC, date(2026, 11, 27), date(2026, 11, 27))
    assert len(pvpc) == 24


def test_un_dia_al_que_solo_le_falta_una_serie_no_toca_la_otra(cliente, almacen, api):
    descargar_redata(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27))
    ruta_spot = almacen.ruta_dia("redata", "600", date(2026, 11, 27))
    antes = ruta_spot.stat().st_mtime_ns

    resumen = descargar_redata(
        cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), series=("600", SERIE_PVPC)
    )

    assert resumen.guardados == [(SERIE_PVPC, date(2026, 11, 27))]
    assert ruta_spot.stat().st_mtime_ns == antes


@respx.mock
def test_un_dia_incompleto_no_se_guarda_y_se_vuelve_a_pedir(cliente, almacen):
    # El 27 llega entero; del 28 solo han publicado la primera mitad.
    instantes = falso.instantes(date(2026, 11, 27), QUINCE_MIN)
    instantes += falso.instantes(date(2026, 11, 28), QUINCE_MIN)[:48]
    ruta = respx.get(URL).respond(json=falso.respuesta(falso.serie("600", instantes)))

    resumen = descargar_redata(cliente, almacen, date(2026, 11, 27), date(2026, 11, 28))

    assert resumen.guardados == [("600", date(2026, 11, 27))]
    assert resumen.incompletos == [("600", date(2026, 11, 28))]
    assert not almacen.tiene_dia("redata", "600", "ES", date(2026, 11, 28))

    ruta.reset()
    descargar_redata(cliente, almacen, date(2026, 11, 27), date(2026, 11, 28))
    assert rangos_pedidos(ruta) == [("2026-11-28", "2026-11-28")]


@respx.mock
def test_un_tramo_que_falla_se_anota_y_los_demas_se_guardan(cliente, almacen):
    def responder(peticion: httpx.Request) -> httpx.Response:
        if peticion.url.params["start_date"].startswith("2026-02"):
            return httpx.Response(502, json={"errors": [{"detail": "No disponible"}]})
        return falso.responder_rango(peticion)

    respx.get(URL).mock(side_effect=responder)

    resumen = descargar_redata(cliente, almacen, date(2026, 1, 1), date(2026, 2, 10))

    assert len(resumen.guardados) == 31
    assert resumen.errores == ["2026-02-01 a 2026-02-10: REData respondió 502: No disponible"]
    # El tramo fallido no deja bruto: no llegó nada que guardar.
    assert len(resumen.brutos) == 1


@respx.mock
def test_una_respuesta_con_formato_roto_guarda_el_bruto_pero_no_datos(cliente, almacen):
    respx.get(URL).respond(text="<html>mantenimiento</html>")

    resumen = descargar_redata(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27))

    assert resumen.guardados == []
    assert len(resumen.errores) == 1 and "Formato de respuesta inesperado" in resumen.errores[0]
    [bruto] = map(Path, resumen.brutos)
    assert bruto.read_text() == "<html>mantenimiento</html>"


def test_rechaza_un_rango_al_reves(cliente, almacen):
    with pytest.raises(ValueError, match="anterior a inicio"):
        descargar_redata(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27) - timedelta(1))
