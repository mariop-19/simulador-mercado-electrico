"""Tests del cliente de REData, sin red: las respuestas se simulan con respx."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

from simulador.ingesta.redata import (
    RUTA_PRECIOS_TIEMPO_REAL,
    SERIE_PVPC,
    URL_BASE,
    ClienteREData,
    ErrorREData,
)

URL = URL_BASE + RUTA_PRECIOS_TIEMPO_REAL
MADRID = ZoneInfo("Europe/Madrid")
QUINCE_MIN = timedelta(minutes=15)
UNA_HORA = timedelta(hours=1)


def _instantes(dia: date, paso: timedelta) -> list[datetime]:
    """Inicios de periodo de un día peninsular, recorriendo el tiempo real (UTC)."""
    t = datetime(dia.year, dia.month, dia.day, tzinfo=MADRID).astimezone(UTC)
    fin = (datetime(dia.year, dia.month, dia.day, tzinfo=MADRID) + timedelta(days=1)).astimezone(
        UTC
    )
    instantes = []
    while t < fin:
        instantes.append(t)
        t += paso
    return instantes


def _serie(id_: str, instantes: list[datetime], titulo: str = "Precio mercado spot") -> dict:
    return {
        "type": titulo,
        "id": id_,
        "groupId": None,
        "attributes": {
            "title": titulo,
            "magnitude": "price",
            "composite": False,
            "last-update": "2026-11-26T14:51:09.000+01:00",
            "values": [
                {
                    "value": 100.0 + i,
                    "percentage": 1,
                    # Mismo formato que REE: hora local con milisegundos y desfase.
                    "datetime": t.astimezone(MADRID).isoformat(timespec="milliseconds"),
                }
                for i, t in enumerate(instantes)
            ],
        },
    }


def _respuesta(*series: dict) -> dict:
    return {"data": {"type": "Precios mercado peninsular en tiempo real"}, "included": list(series)}


def _dia_tipico(dia: date) -> dict:
    return _respuesta(
        _serie(SERIE_PVPC, _instantes(dia, UNA_HORA), titulo="PVPC"),
        _serie("600", _instantes(dia, QUINCE_MIN)),
    )


@pytest.fixture
def cliente():
    with httpx.Client(base_url=URL_BASE) as http:
        yield ClienteREData(http=http)


@respx.mock
def test_devuelve_la_serie_600_en_cuartos_de_hora_y_en_utc(cliente):
    ruta = respx.get(URL).respond(json=_dia_tipico(date(2026, 11, 27)))

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert serie.id == "600"
    assert serie.titulo == "Precio mercado spot"
    assert serie.unidad == "EUR/MWh"
    assert serie.actualizado == datetime(2026, 11, 26, 13, 51, 9, tzinfo=UTC)
    assert len(serie.puntos) == 96
    # 00:00 peninsular en invierno son las 23:00 UTC del día anterior.
    assert serie.puntos[0].inicio == datetime(2026, 11, 26, 23, 0, tzinfo=UTC)
    assert serie.puntos[0].inicio.utcoffset() == timedelta(0)
    assert serie.puntos[0].valor == 100.0
    assert {p.duracion for p in serie.puntos} == {QUINCE_MIN}

    parametros = ruta.calls.last.request.url.params
    assert parametros["start_date"] == "2026-11-27T00:00"
    assert parametros["end_date"] == "2026-11-27T23:59"
    assert parametros["time_trunc"] == "hour"


@respx.mock
def test_puede_pedir_otra_serie_de_la_misma_respuesta(cliente):
    respx.get(URL).respond(json=_dia_tipico(date(2026, 11, 27)))

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27), serie=SERIE_PVPC)

    assert serie.titulo == "PVPC"
    assert len(serie.puntos) == 24
    assert {p.duracion for p in serie.puntos} == {UNA_HORA}


@respx.mock
def test_los_datos_horarios_antiguos_duran_una_hora(cliente):
    respx.get(URL).respond(json=_respuesta(_serie("600", _instantes(date(2024, 1, 15), UNA_HORA))))

    serie = cliente.precios(date(2024, 1, 15), date(2024, 1, 15))

    assert len(serie.puntos) == 24
    assert {p.duracion for p in serie.puntos} == {UNA_HORA}


@respx.mock
def test_el_dia_del_cambio_de_hora_de_octubre_tiene_100_cuartos(cliente):
    respx.get(URL).respond(
        json=_respuesta(_serie("600", _instantes(date(2026, 10, 25), QUINCE_MIN)))
    )

    serie = cliente.precios(date(2026, 10, 25), date(2026, 10, 25))

    assert len(serie.puntos) == 100
    assert {p.duracion for p in serie.puntos} == {QUINCE_MIN}
    assert len({p.inicio for p in serie.puntos}) == 100


@respx.mock
def test_un_hueco_no_alarga_el_periodo_anterior(cliente):
    instantes = _instantes(date(2026, 11, 27), QUINCE_MIN)
    del instantes[40]
    respx.get(URL).respond(json=_respuesta(_serie("600", instantes)))

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert len(serie.puntos) == 95
    assert {p.duracion for p in serie.puntos} == {QUINCE_MIN}


@respx.mock
def test_un_rango_de_mas_de_31_dias_se_pide_en_tramos(cliente):
    def responder(peticion: httpx.Request) -> httpx.Response:
        desde = date.fromisoformat(peticion.url.params["start_date"][:10])
        hasta = date.fromisoformat(peticion.url.params["end_date"][:10])
        instantes = []
        for n in range((hasta - desde).days + 1):
            instantes += _instantes(desde + timedelta(days=n), QUINCE_MIN)
        return httpx.Response(200, json=_respuesta(_serie("600", instantes)))

    ruta = respx.get(URL).mock(side_effect=responder)

    serie = cliente.precios(date(2026, 1, 1), date(2026, 2, 10))

    pedidos = [
        (c.request.url.params["start_date"], c.request.url.params["end_date"]) for c in ruta.calls
    ]
    assert pedidos == [
        ("2026-01-01T00:00", "2026-01-31T23:59"),
        ("2026-02-01T00:00", "2026-02-10T23:59"),
    ]
    assert len(serie.puntos) == 41 * 96
    inicios = [p.inicio for p in serie.puntos]
    assert inicios == sorted(inicios)
    assert {b - a for a, b in zip(inicios, inicios[1:], strict=False)} == {QUINCE_MIN}


@respx.mock
def test_un_error_de_la_api_trae_su_mensaje_y_su_status(cliente):
    respx.get(URL).respond(
        502,
        json={
            "errors": [
                {
                    "status": "502",
                    "title": "Error Interno",
                    "detail": "Los datos solicitados no están disponibles en este momento.",
                }
            ]
        },
    )

    with pytest.raises(ErrorREData, match="no están disponibles") as error:
        cliente.precios(date(2026, 11, 30), date(2026, 11, 30))

    assert error.value.status == 502


@respx.mock
def test_un_error_sin_json_tambien_se_informa(cliente):
    respx.get(URL).respond(503, text="Service Unavailable")

    with pytest.raises(ErrorREData, match="503: Service Unavailable"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


@respx.mock
def test_falla_si_la_respuesta_no_trae_la_serie(cliente):
    respx.get(URL).respond(
        json=_respuesta(_serie(SERIE_PVPC, _instantes(date(2026, 11, 27), UNA_HORA)))
    )

    with pytest.raises(ErrorREData, match="no trae la serie 600"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


@respx.mock
def test_falla_si_cambia_el_formato(cliente):
    respuesta = _dia_tipico(date(2026, 11, 27))
    respuesta["included"][1]["attributes"]["values"][0]["value"] = "no es un número"
    respx.get(URL).respond(json=respuesta)

    with pytest.raises(ErrorREData, match="Formato de respuesta inesperado"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


def test_rechaza_un_rango_al_reves(cliente):
    with pytest.raises(ValueError, match="anterior a inicio"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 26))
