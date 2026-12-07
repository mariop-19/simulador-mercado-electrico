"""Tests del cliente de OMIE y de la lectura de sus ficheros, sin red."""

from datetime import UTC, date, datetime

import httpx
import pytest
import respuestas_omie as falso
import respx
from respuestas_omie import QUINCE_MIN, UNA_HORA, URL_DESCARGA, URL_LISTADO

from simulador.dominio.canonico import HORA_PENINSULAR, cubre_el_dia
from simulador.ingesta.omie import (
    URL_BASE,
    ClienteOMIE,
    ErrorOMIE,
    extraer_del_zip,
    listado_desde_html,
    serie_desde_bruto,
    version_del_nombre,
)

# --- Lectura del fichero ------------------------------------------------------


def test_un_dia_en_cuartos_de_hora_pasa_a_utc():
    serie = serie_desde_bruto(falso.fichero(date(2026, 12, 3)))

    assert serie.dia == date(2026, 12, 3)
    assert serie.zona == "ES" and serie.unidad == "EUR/MWh"
    assert len(serie.puntos) == 96
    # Periodo 1: 00:00 peninsular en invierno, que son las 23:00 UTC del día anterior.
    assert serie.puntos[0].inicio == datetime(2026, 12, 2, 23, 0, tzinfo=UTC)
    assert serie.puntos[-1].inicio == datetime(2026, 12, 3, 22, 45, tzinfo=UTC)
    assert {p.duracion for p in serie.puntos} == {QUINCE_MIN}
    assert serie.puntos[0].valor == falso.precio(falso.BASE_ES, 1)
    assert cubre_el_dia(serie.dia, serie.puntos)


def test_la_quinta_columna_es_portugal_y_la_sexta_espana():
    bruto = falso.fichero(date(2026, 12, 3))

    assert serie_desde_bruto(bruto, "PT").puntos[37].valor == falso.precio(falso.BASE_PT, 38)
    assert serie_desde_bruto(bruto, "ES").puntos[37].valor == falso.precio(falso.BASE_ES, 38)


@pytest.mark.parametrize(
    ("dia", "paso", "periodos"),
    [
        (date(2026, 10, 25), QUINCE_MIN, 100),  # cambio de hora de octubre: 25 h
        (date(2026, 3, 29), QUINCE_MIN, 92),  # cambio de hora de marzo: 23 h
        (date(2025, 6, 1), UNA_HORA, 24),  # antes de octubre de 2025, horas
        (date(2022, 3, 27), UNA_HORA, 23),
        (date(2024, 10, 27), UNA_HORA, 25),
    ],
)
def test_cubre_el_dia_con_cualquier_granularidad_y_cambio_de_hora(dia, paso, periodos):
    serie = serie_desde_bruto(falso.fichero(dia, paso))

    assert len(serie.puntos) == periodos
    assert {p.duracion for p in serie.puntos} == {paso}
    assert cubre_el_dia(dia, serie.puntos)


def test_el_dia_de_cambio_de_hora_no_repite_instantes():
    serie = serie_desde_bruto(falso.fichero(date(2026, 10, 25)))

    inicios = [p.inicio for p in serie.puntos]
    assert len(set(inicios)) == 100
    # El día empieza a las 22:00 UTC (00:00 de verano). Los cuartos 9 y 13 marcan
    # los dos las 02:00 en el reloj peninsular, pero en UTC hay una hora entre ellos.
    assert inicios[0] == datetime(2026, 10, 24, 22, 0, tzinfo=UTC)
    assert inicios[8] == datetime(2026, 10, 25, 0, 0, tzinfo=UTC)
    assert inicios[12] == datetime(2026, 10, 25, 1, 0, tzinfo=UTC)
    relojes = [inicios[k].astimezone(HORA_PENINSULAR).strftime("%H:%M") for k in (8, 12)]
    assert relojes == ["02:00", "02:00"]


def test_rechaza_una_pagina_html():
    with pytest.raises(ErrorOMIE, match="No es un fichero marginalpdbc"):
        serie_desde_bruto(falso.PAGINA_404)


def test_rechaza_un_fichero_cortado():
    cortado = falso.fichero(date(2026, 12, 3)).replace(b"*\r\n", b"")

    with pytest.raises(ErrorOMIE, match="cortado"):
        serie_desde_bruto(cortado)


@pytest.mark.parametrize(
    ("cambio", "mensaje"),
    [
        (lambda ls: ls[:40] + ls[41:], "no van seguidos"),  # falta un periodo
        (lambda ls: [*ls[:40], ls[39], *ls[41:]], "no van seguidos"),  # uno repetido
        (lambda ls: [ls[1], ls[0], *ls[2:]], "no van seguidos"),  # desordenados
        (lambda ls: [ls[0].replace("2026;12;03", "2026;12;04"), *ls[1:]], "mezcla varios días"),
        (lambda ls: [ls[0].replace(";1;", ";uno;"), *ls[1:]], "mal formada"),
        (lambda ls: [ls[0] + "7;", *ls[1:]], "7 campos"),
        (lambda ls: [ls[0].replace(";200.01;", ";nan;"), *ls[1:]], "no es un número"),
    ],
)
def test_rechaza_lineas_que_no_cuadran(cambio, mensaje):
    lineas = cambio(falso.periodos_de(falso.fichero(date(2026, 12, 3))))
    bruto = "\r\n".join(["MARGINALPDBC;", *lineas, "*"]).encode("ascii")

    with pytest.raises(ErrorOMIE, match=mensaje):
        serie_desde_bruto(bruto)


def test_rechaza_un_numero_de_periodos_que_no_es_ni_horas_ni_cuartos():
    # 96 periodos un día de 25 horas serían de 15 min 37,5 s.
    bruto = falso.fichero(date(2026, 10, 25), periodos=96)

    with pytest.raises(ErrorOMIE, match="ni horas ni cuartos de hora"):
        serie_desde_bruto(bruto)


def test_rechaza_una_zona_desconocida():
    with pytest.raises(ValueError, match="Zona desconocida"):
        serie_desde_bruto(falso.fichero(date(2026, 12, 3)), "FR")


# --- Listado y zips -----------------------------------------------------------


def test_el_listado_se_queda_con_la_ultima_version_de_cada_dia():
    html = falso.listado(
        "marginalpdbc_2022.zip",
        "marginalpdbc_20251030.1",
        "marginalpdbc_20251030.3",
        "marginalpdbc_20251030.2",
        "marginalpdbc_20251031.1",
    )

    listado = listado_desde_html(html)

    assert listado.diarios == {
        date(2025, 10, 30): "marginalpdbc_20251030.3",
        date(2025, 10, 31): "marginalpdbc_20251031.1",
    }
    assert listado.anuales == {2022: "marginalpdbc_2022.zip"}
    assert listado.ultimo_dia == date(2025, 10, 31)


def test_un_listado_sin_ficheros_es_un_error():
    with pytest.raises(ErrorOMIE, match="ningún fichero"):
        listado_desde_html(b"<html><body>Mantenimiento</body></html>")


def test_version_del_nombre():
    assert version_del_nombre("marginalpdbc_20251030.3") == 3
    with pytest.raises(ValueError):
        version_del_nombre("marginalpdbc_2022.zip")


def test_extrae_un_dia_del_zip_anual():
    contenido = falso.zip_anual(2022)

    bruto = extraer_del_zip(contenido, date(2022, 3, 27))

    assert bruto == falso.fichero(date(2022, 3, 27), UNA_HORA)


def test_el_zip_sin_el_dia_o_que_no_es_zip_es_un_error():
    with pytest.raises(ErrorOMIE, match="no trae el fichero"):
        extraer_del_zip(falso.zip_anual(2022), date(2023, 1, 1))
    with pytest.raises(ErrorOMIE, match="no es un zip"):
        extraer_del_zip(b"<html></html>", date(2022, 1, 1))


# --- Cliente HTTP -------------------------------------------------------------


@pytest.fixture
def cliente():
    with httpx.Client(base_url=URL_BASE, follow_redirects=True) as http:
        yield ClienteOMIE(http=http)


@respx.mock
def test_descarga_un_fichero_por_su_nombre(cliente):
    web = falso.WebFalsa.con_dias(date(2026, 12, 3), date(2026, 12, 3))
    ruta = respx.get(URL_DESCARGA).mock(side_effect=web.responder_descarga)

    bruto = cliente.descargar("marginalpdbc_20261203.1")

    assert bruto == falso.fichero(date(2026, 12, 3))
    assert ruta.calls.last.request.url.params["parents"] == "marginalpdbc"


@respx.mock
def test_sigue_la_redireccion_de_la_web(cliente):
    destino = f"{URL_DESCARGA}?parents=marginalpdbc&filename=marginalpdbc_20261203.1&r=1"
    respx.get(destino).respond(200, content=falso.fichero(date(2026, 12, 3)))
    respx.get(URL_DESCARGA).respond(302, headers={"location": destino})

    assert cliente.descargar("marginalpdbc_20261203.1").startswith(b"MARGINALPDBC;")


@respx.mock
def test_un_fichero_que_no_existe_es_un_error_con_su_codigo(cliente):
    respx.get(URL_DESCARGA).respond(404, content=falso.PAGINA_404)

    with pytest.raises(ErrorOMIE, match="404") as error:
        cliente.descargar("marginalpdbc_20251030.1")
    assert error.value.status == 404


@respx.mock
def test_pide_el_listado(cliente):
    respx.get(URL_LISTADO).respond(200, content=falso.listado("marginalpdbc_20261203.1"))

    assert b"marginalpdbc_20261203.1" in cliente.listado()


@respx.mock
def test_el_listado_que_falla_es_un_error(cliente):
    respx.get(URL_LISTADO).respond(503)

    with pytest.raises(ErrorOMIE, match="503"):
        cliente.listado()


def test_no_pide_nada_que_no_sea_un_fichero_de_la_carpeta(cliente):
    with respx.mock(assert_all_called=False) as mock:
        ruta = mock.get(URL_DESCARGA)
        with pytest.raises(ValueError):
            cliente.descargar("../../otra-cosa")
    assert not ruta.called


def test_no_cierra_un_cliente_http_que_no_es_suyo():
    with httpx.Client(base_url=URL_BASE) as http:
        with ClienteOMIE(http=http):
            pass
        assert not http.is_closed
