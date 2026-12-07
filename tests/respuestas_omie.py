"""Ficheros falsos de OMIE, con el mismo formato que los reales, para los tests sin red."""

import io
import re
import zipfile
from datetime import date, timedelta

import httpx

from simulador.dominio.canonico import duracion_del_dia
from simulador.ingesta.omie import RUTA_DESCARGA, RUTA_LISTADO, URL_BASE

URL_LISTADO = f"{URL_BASE}{RUTA_LISTADO}"
URL_DESCARGA = f"{URL_BASE}{RUTA_DESCARGA}"

QUINCE_MIN = timedelta(minutes=15)
UNA_HORA = timedelta(hours=1)

# Bases de precio por zona, como en los falsos de ESIOS: así un test sabe de qué
# columna salió un precio. Portugal va primero en el fichero, como en el real.
BASE_PT = 200.0
BASE_ES = 100.0


def precio(base: float, periodo: int) -> float:
    """El precio falso de un periodo: la base más el periodo en céntimos."""
    return round(base + periodo / 100, 2)


def fichero(dia: date, paso: timedelta = QUINCE_MIN, periodos: int | None = None) -> bytes:
    """Un fichero diario completo: cabecera, una línea por periodo y el ``*`` final.

    Por defecto trae los periodos que tocan ese día (96, 92 o 100 en cuartos de
    hora; 24, 23 o 25 en horas). Con ``periodos`` se fuerza otro número.
    """
    n = periodos if periodos is not None else duracion_del_dia(dia) // paso
    lineas = ["MARGINALPDBC;"]
    lineas += [
        f"{dia:%Y;%m;%d};{k};{precio(BASE_PT, k)};{precio(BASE_ES, k)};" for k in range(1, n + 1)
    ]
    lineas.append("*")
    # Las líneas acaban en \r\n, como en los ficheros reales.
    return ("\r\n".join(lineas) + "\r\n").encode("ascii")


def nombre(dia: date, version: int = 1) -> str:
    return f"marginalpdbc_{dia:%Y%m%d}.{version}"


def listado(*nombres: str) -> bytes:
    """La página del listado, con la misma forma de enlace que la real."""
    filas = "\n".join(
        f'<td data-val="{n}"><a href="/es/file-download?parents=marginalpdbc&amp;'
        f'filename={n}">{n}</a></td>'
        for n in nombres
    )
    return f"<html><body><table>\n{filas}\n</table></body></html>".encode()


def zip_anual(anio: int, paso: timedelta = UNA_HORA) -> bytes:
    """El zip de un año entero, con un fichero diario por día, como los de OMIE."""
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w") as archivo:
        dia = date(anio, 1, 1)
        while dia.year == anio:
            archivo.writestr(nombre(dia), fichero(dia, paso))
            dia += timedelta(days=1)
    return memoria.getvalue()


PAGINA_404 = b"<!DOCTYPE html><html><body>P\xc3\xa1gina no encontrada</body></html>"


class WebFalsa:
    """La web de OMIE simulada: un listado y los ficheros que contiene.

    Responde al listado con los nombres de ``ficheros`` y a cada descarga con su
    contenido, o con un 404 en HTML si no está, como la web real.
    """

    def __init__(self, ficheros: dict[str, bytes]) -> None:
        self.ficheros = ficheros

    @classmethod
    def con_dias(cls, inicio: date, fin: date, paso: timedelta = QUINCE_MIN) -> "WebFalsa":
        dias = [inicio + timedelta(days=n) for n in range((fin - inicio).days + 1)]
        return cls({nombre(d): fichero(d, paso) for d in dias})

    def responder_listado(self, peticion: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=listado(*self.ficheros))

    def responder_descarga(self, peticion: httpx.Request) -> httpx.Response:
        contenido = self.ficheros.get(peticion.url.params["filename"])
        if contenido is None:
            return httpx.Response(404, content=PAGINA_404, headers={"content-type": "text/html"})
        return httpx.Response(200, content=contenido)


def ficheros_pedidos(ruta) -> list[str]:
    """Los nombres de fichero de cada descarga que recibió una ruta de respx."""
    return [c.request.url.params["filename"] for c in ruta.calls]


def periodos_de(contenido: bytes) -> list[str]:
    """Las líneas de datos de un fichero, para los tests que lo modifican."""
    return [linea for linea in contenido.decode("ascii").splitlines() if re.match(r"\d{4};", linea)]
