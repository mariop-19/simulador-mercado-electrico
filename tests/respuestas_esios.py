"""Respuestas falsas de ESIOS, con la misma forma que las reales, para los tests sin red."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from simulador.ingesta.esios import INDICADOR_PRECIO_SPOT, RUTA_INDICADORES, URL_BASE

MADRID = ZoneInfo("Europe/Madrid")
QUINCE_MIN = timedelta(minutes=15)
UNA_HORA = timedelta(hours=1)

TOKEN = "token-de-prueba"
NOMBRE_SPOT = "Precio mercado SPOT Diario"

# Base de los valores de cada zona: así un test sabe de qué zona es un precio.
# Los valores de una zona van de su base a su base + 100, sin pisar a las demás.
# Las seis zonas que publica de verdad el indicador 600, con sus geo_id reales.
BASE = {
    "España": 100.0,
    "Portugal": 200.0,
    "Francia": 300.0,
    "Alemania": 400.0,
    "Bélgica": 500.0,
    "Países Bajos": 600.0,
}
GEO_ID = {
    "España": 3,
    "Portugal": 1,
    "Francia": 2,
    "Alemania": 8826,
    "Bélgica": 8827,
    "Países Bajos": 8828,
}
MAGNITUD_PRECIO = "Precio €/MWh"


def url(indicador: str = INDICADOR_PRECIO_SPOT) -> str:
    return f"{URL_BASE}{RUTA_INDICADORES}/{indicador}"


URL = url()
URL_CATALOGO = f"{URL_BASE}{RUTA_INDICADORES}"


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


def valores(instantes: list[datetime], geo: str = "España") -> list[dict]:
    """Los ``values`` de una zona, con los dos instantes que manda ESIOS."""
    return [
        {
            # El índice va en los decimales para que ningún valor de una zona
            # entre en el rango de otra, ni en un rango de 31 días.
            "value": BASE[geo] + i / 1000,
            # Hora local con milisegundos y desfase, como REE.
            "datetime": t.astimezone(MADRID).isoformat(timespec="milliseconds"),
            # El mismo instante en UTC, con la Z que marca la zona horaria.
            "datetime_utc": t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            # ESIOS repite el instante UTC aquí, con milisegundos. Se ignora.
            "tz_time": t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "geo_id": GEO_ID[geo],
            "geo_name": geo,
        }
        for i, t in enumerate(instantes)
    ]


def indicador(
    *grupos: list[dict],
    id_: int = 600,
    nombre: str = NOMBRE_SPOT,
    magnitud: str | None = MAGNITUD_PRECIO,
    tiempo: str | None = "Quince minutos",
    actualizado: str | None = "2026-11-26T14:51:09.000+01:00",
) -> dict:
    """Una respuesta entera: un indicador con los valores de las zonas que se le pasen."""
    todos = [v for grupo in grupos for v in grupo]
    return {
        "indicator": {
            "name": nombre,
            "short_name": "Mercado SPOT",
            "id": id_,
            "composited": False,
            "step_type": "linear",
            "disaggregated": True,
            "magnitud": [{"name": magnitud, "id": 23}] if magnitud else None,
            "tiempo": [{"name": tiempo, "id": 218}] if tiempo else None,
            "geos": [{"geo_id": GEO_ID[g], "geo_name": g} for g in BASE],
            "values_updated_at": actualizado,
            "values": todos,
        }
    }


def dia_tipico(dia: date, paso: timedelta = QUINCE_MIN) -> dict:
    """Un día con las seis zonas que publica el indicador 600."""
    return indicador(
        *(valores(instantes(dia, paso), geo) for geo in BASE),
        tiempo="Quince minutos" if paso == QUINCE_MIN else "Hora",
    )


def responder_rango(peticion: httpx.Request) -> httpx.Response:
    """Simula la API para cualquier rango: las tres zonas, día a día, en cuartos de hora."""
    desde = date.fromisoformat(peticion.url.params["start_date"][:10])
    hasta = date.fromisoformat(peticion.url.params["end_date"][:10])
    momentos = []
    for n in range((hasta - desde).days + 1):
        momentos += instantes(desde + timedelta(days=n), QUINCE_MIN)
    cuerpo = indicador(*(valores(momentos, geo) for geo in BASE))
    return httpx.Response(200, json=cuerpo)


def rangos_pedidos(ruta) -> list[tuple[str, str]]:
    """Los días (inicio, fin) de cada petición que recibió una ruta de respx."""
    return [
        (c.request.url.params["start_date"][:10], c.request.url.params["end_date"][:10])
        for c in ruta.calls
    ]
