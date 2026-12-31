"""Tests de la frontera entre la descarga y el almacén: que el puerto basta y no trae pandas."""

import subprocess
import sys
from datetime import date

import httpx
import respuestas_esios as falso
import respx

from simulador.ingesta.descarga import descargar_esios
from simulador.ingesta.esios import URL_BASE, ClienteESIOS

DIA = date(2026, 11, 27)


class AlmacenEnMemoria:
    """Un almacén sin ficheros que, como el de la nube, guarda las zonas por separado.

    No hereda de nada: si la descarga usara algo que no está en el puerto, fallaría.
    """

    def __init__(self):
        self.dias = {}
        self.brutos = {}

    def tiene_dia(self, fuente, serie, zona, dia):
        return (fuente, serie, zona, dia) in self.dias

    def guardar_dia(self, fuente, serie, zona, dia, unidad, puntos):
        self.dias[fuente, serie, zona, dia] = (unidad, list(puntos))
        return f"memoria:{fuente}/{serie}/{zona}/{dia}"

    def guardar_bruto(self, fuente, conjunto, desde, hasta, contenido, extension="json"):
        clave = f"memoria:{fuente}/{conjunto}/{desde}_{hasta}.{extension}"
        self.brutos[clave] = contenido
        return clave


@respx.mock
def test_la_descarga_funciona_con_un_almacen_que_no_es_de_disco():
    ruta = respx.get(falso.url("600")).mock(side_effect=falso.responder_rango)
    almacen = AlmacenEnMemoria()

    with httpx.Client(base_url=URL_BASE) as http:
        cliente = ClienteESIOS(token=falso.TOKEN, http=http)
        primera = descargar_esios(cliente, almacen, DIA, DIA)
        repetida = descargar_esios(cliente, almacen, DIA, DIA)
        otra_zona = descargar_esios(cliente, almacen, DIA, DIA, zona="PT")

    assert primera.guardados == [("600", DIA)] and primera.brutos == list(almacen.brutos)
    unidad, puntos = almacen.dias["esios", "600", "ES", DIA]
    assert unidad == "EUR/MWh" and len(puntos) == 96
    assert repetida.ya_estaban == [DIA]
    # Aquí las dos zonas caben a la vez: la segunda no es un error, como en disco.
    assert otra_zona.guardados == [("600", DIA)] and otra_zona.errores == []
    assert ("esios", "600", "PT", DIA) in almacen.dias
    assert ruta.call_count == 2


def test_importar_la_descarga_no_carga_pandas():
    """Es lo que permite meterla en el zip de una Lambda (ADR-0010).

    En otro proceso, porque en este pandas ya lo han cargado otros tests.
    """
    codigo = (
        "import sys, simulador.ingesta.descarga; "
        "print(*sorted({'pandas', 'pyarrow', 'numpy', 'scipy'} & set(sys.modules)))"
    )

    salida = subprocess.run(
        [sys.executable, "-c", codigo], capture_output=True, text=True, check=True
    )

    assert salida.stdout.split() == []
