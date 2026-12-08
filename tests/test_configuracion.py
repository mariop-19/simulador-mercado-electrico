"""Tests de la configuración del simulador: el fichero TOML con los parámetros de la batería."""

from pathlib import Path

import pytest

from simulador.config import (
    RUTA_CONFIGURACION,
    Configuracion,
    ErrorDeConfiguracion,
    leer_configuracion,
)
from simulador.dominio.bateria import ParametrosBateria

RAIZ = Path(__file__).parents[1]


def escribir(tmp_path: Path, texto: str) -> Path:
    ruta = tmp_path / "simulador.toml"
    ruta.write_bytes(texto.encode("utf-8"))
    return ruta


def test_el_fichero_del_repositorio_tiene_los_valores_del_diseno():
    # Si alguien cambia el fichero o los valores por defecto, que lo haga a propósito.
    assert leer_configuracion(RAIZ / RUTA_CONFIGURACION) == Configuracion()


def test_lee_los_parametros_de_la_bateria(tmp_path):
    ruta = escribir(tmp_path, "[bateria]\npotencia_mw = 2\ncoste_degradacion_eur_mwh = 5.5\n")

    bateria = leer_configuracion(ruta).bateria

    assert bateria.potencia_mw == 2.0
    assert bateria.coste_degradacion_eur_mwh == 5.5
    # Lo que no dice el fichero se queda con el valor del diseño.
    assert bateria.capacidad_mwh == ParametrosBateria().capacidad_mwh


def test_un_fichero_vacio_es_la_configuracion_del_diseno(tmp_path):
    assert leer_configuracion(escribir(tmp_path, "")) == Configuracion()


@pytest.mark.parametrize(
    ("texto", "mensaje"),
    [
        ("[bateria]\npotencia_mw = -1\n", "potencia_mw"),
        ("[bateria]\npotencia = 1\n", "potencia"),  # clave mal escrita
        ("[baterias]\npotencia_mw = 1\n", "baterias"),  # sección mal escrita
        ("[bateria]\nestado_carga_min = 0.9\n", "menor que estado_carga_max"),
        ("[bateria\n", "no es una configuración válida"),  # TOML roto
    ],
)
def test_una_configuracion_imposible_es_un_error(tmp_path, texto, mensaje):
    ruta = escribir(tmp_path, texto)

    with pytest.raises(ErrorDeConfiguracion, match=mensaje) as error:
        leer_configuracion(ruta)
    assert str(ruta) in str(error.value)


def test_un_fichero_que_no_existe(tmp_path):
    with pytest.raises(ErrorDeConfiguracion, match="No existe el fichero"):
        leer_configuracion(tmp_path / "no-esta.toml")
