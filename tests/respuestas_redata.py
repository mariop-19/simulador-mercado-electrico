"""Respuestas falsas de REData, con la misma forma que las reales, para los tests sin red."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from simulador.ingesta.redata import RUTA_PRECIOS_TIEMPO_REAL, SERIE_PVPC, URL_BASE

URL = URL_BASE + RUTA_PRECIOS_TIEMPO_REAL
MADRID = ZoneInfo("Europe/Madrid")
QUINCE_MIN = timedelta(minutes=15)
UNA_HORA = timedelta(hours=1)


def instantes(dia: date, paso: timedelta) -> list[datetime]:
    """Inicios de periodo de un día peninsular, recorriendo el tiempo real (UTC)."""
    t = datetime(dia.year, dia.month, dia.day, tzinfo=MADRID).astimezone(UTC)
    fin = (datetime(dia.year, dia.month, dia.day, tzinfo=MADRID) + timedelta(days=1)).astimezone(
        UTC
    )
    resultado = []
    while t < fin:
        resultado.append(t)
        t += paso
    return resultado


def serie(id_: str, instantes: list[datetime], titulo: str = "Precio mercado spot") -> dict:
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


def respuesta(*series: dict) -> dict:
    return {"data": {"type": "Precios mercado peninsular en tiempo real"}, "included": list(series)}


def dia_tipico(dia: date) -> dict:
    return respuesta(
        serie(SERIE_PVPC, instantes(dia, UNA_HORA), titulo="PVPC"),
        serie("600", instantes(dia, QUINCE_MIN)),
    )


def responder_rango(peticion: httpx.Request) -> httpx.Response:
    """Simula la API para cualquier rango: spot en cuartos de hora y PVPC en horas, día a día."""
    desde = date.fromisoformat(peticion.url.params["start_date"][:10])
    hasta = date.fromisoformat(peticion.url.params["end_date"][:10])
    spot, pvpc = [], []
    for n in range((hasta - desde).days + 1):
        dia = desde + timedelta(days=n)
        spot += instantes(dia, QUINCE_MIN)
        pvpc += instantes(dia, UNA_HORA)
    cuerpo = respuesta(serie(SERIE_PVPC, pvpc, titulo="PVPC"), serie("600", spot))
    return httpx.Response(200, json=cuerpo)


def rangos_pedidos(ruta) -> list[tuple[str, str]]:
    """Los días (inicio, fin) de cada petición que recibió una ruta de respx."""
    return [
        (c.request.url.params["start_date"][:10], c.request.url.params["end_date"][:10])
        for c in ruta.calls
    ]
