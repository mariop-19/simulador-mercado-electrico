"""Tests de la descarga incremental de OMIE al almacén, sin red."""

from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
import respuestas_omie as falso
import respx
from respuestas_omie import QUINCE_MIN, UNA_HORA, URL_DESCARGA, URL_LISTADO, ficheros_pedidos

from simulador.ingesta.almacen import Almacen
from simulador.ingesta.descarga import descargar_omie
from simulador.ingesta.omie import URL_BASE, ClienteOMIE, serie_desde_bruto
from simulador.ingesta.tablas import COLUMNAS


@pytest.fixture
def cliente():
    with httpx.Client(base_url=URL_BASE, follow_redirects=True) as http:
        yield ClienteOMIE(http=http)


@pytest.fixture
def almacen(tmp_path):
    return Almacen(tmp_path)


def montar(web: falso.WebFalsa):
    """Monta la web falsa en respx; devuelve las rutas del listado y de las descargas."""
    listado = respx.get(URL_LISTADO).mock(side_effect=web.responder_listado)
    descargas = respx.get(URL_DESCARGA).mock(side_effect=web.responder_descarga)
    return listado, descargas


@respx.mock
def test_guarda_un_parquet_canonico_por_dia_y_el_bruto(cliente, almacen):
    _, descargas = montar(falso.WebFalsa.con_dias(date(2026, 12, 1), date(2026, 12, 5)))

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 2), date(2026, 12, 3))

    assert resumen.guardados == [("600", date(2026, 12, 2)), ("600", date(2026, 12, 3))]
    assert resumen.errores == [] and resumen.incompletos == []
    assert ficheros_pedidos(descargas) == ["marginalpdbc_20261202.1", "marginalpdbc_20261203.1"]

    datos = almacen.leer("omie", "600", date(2026, 12, 2), date(2026, 12, 3))
    assert tuple(datos.columns) == COLUMNAS
    assert len(datos) == 2 * 96
    assert set(datos["fuente"]) == {"omie"} and set(datos["zona"]) == {"ES"}
    assert set(datos["duracion"]) == {QUINCE_MIN} and set(datos["unidad"]) == {"EUR/MWh"}
    assert datos["inicio"].iloc[0] == datetime(2026, 12, 1, 23, 0, tzinfo=UTC)

    # El bruto se guarda tal cual, con la versión de OMIE como extensión.
    primero = Path(resumen.brutos[0])
    assert primero.parent == almacen.raiz / "bruto" / "omie" / "marginalpdbc"
    assert primero.name.startswith("2026-12-02_2026-12-02__") and primero.suffix == ".1"
    assert serie_desde_bruto(primero.read_bytes(), "PT").puntos[0].valor == falso.precio(
        falso.BASE_PT, 1
    )


@respx.mock
def test_no_hace_ninguna_peticion_si_ya_tiene_todos_los_dias(cliente, almacen):
    listado, descargas = montar(falso.WebFalsa.con_dias(date(2026, 12, 1), date(2026, 12, 3)))
    descargar_omie(cliente, almacen, date(2026, 12, 1), date(2026, 12, 3))
    listado.reset()
    descargas.reset()

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 1), date(2026, 12, 3))

    assert not listado.called and not descargas.called
    assert resumen.ya_estaban == [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]


@respx.mock
def test_solo_pide_los_dias_que_faltan(cliente, almacen):
    _, descargas = montar(falso.WebFalsa.con_dias(date(2026, 12, 1), date(2026, 12, 5)))
    descargar_omie(cliente, almacen, date(2026, 12, 3), date(2026, 12, 3))
    descargas.reset()

    descargar_omie(cliente, almacen, date(2026, 12, 1), date(2026, 12, 5))

    assert ficheros_pedidos(descargas) == [falso.nombre(date(2026, 12, d)) for d in (1, 2, 4, 5)]


@respx.mock
def test_pide_la_version_que_dice_el_listado(cliente, almacen):
    # OMIE corrigió el día: solo queda la versión 3; pedir la 1 daría 404.
    dia = date(2025, 10, 30)
    _, descargas = montar(falso.WebFalsa({falso.nombre(dia, 3): falso.fichero(dia)}))

    resumen = descargar_omie(cliente, almacen, dia, dia)

    assert ficheros_pedidos(descargas) == ["marginalpdbc_20251030.3"]
    assert resumen.guardados == [("600", dia)]
    assert Path(resumen.brutos[0]).suffix == ".3"


@respx.mock
def test_los_dias_antiguos_salen_del_zip_anual_que_se_pide_una_vez(cliente, almacen):
    _, descargas = montar(falso.WebFalsa({"marginalpdbc_2022.zip": falso.zip_anual(2022)}))

    resumen = descargar_omie(cliente, almacen, date(2022, 3, 26), date(2022, 3, 28))

    assert ficheros_pedidos(descargas) == ["marginalpdbc_2022.zip"]
    assert len(resumen.guardados) == 3 and resumen.errores == []
    [bruto] = map(Path, resumen.brutos)
    assert bruto.name.startswith("2022-01-01_2022-12-31__") and bruto.suffix == ".zip"
    datos = almacen.leer("omie", "600", date(2022, 3, 27), date(2022, 3, 27))
    assert len(datos) == 23 and set(datos["duracion"]) == {UNA_HORA}


@respx.mock
def test_un_dia_aun_sin_publicar_es_incompleto_y_no_error(cliente, almacen):
    _, descargas = montar(falso.WebFalsa.con_dias(date(2026, 12, 7), date(2026, 12, 8)))

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 8), date(2026, 12, 9))

    assert resumen.guardados == [("600", date(2026, 12, 8))]
    assert resumen.incompletos == [("600", date(2026, 12, 9))]
    assert resumen.errores == []
    assert ficheros_pedidos(descargas) == ["marginalpdbc_20261208.1"]


@respx.mock
def test_un_dia_pasado_que_no_esta_en_el_listado_es_un_error(cliente, almacen):
    web = falso.WebFalsa.con_dias(date(2026, 12, 1), date(2026, 12, 3))
    del web.ficheros[falso.nombre(date(2026, 12, 2))]
    montar(web)

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 1), date(2026, 12, 3))

    assert resumen.guardados == [("600", date(2026, 12, 1)), ("600", date(2026, 12, 3))]
    assert len(resumen.errores) == 1 and "2026-12-02" in resumen.errores[0]


@respx.mock
def test_un_fichero_que_llega_mal_se_anota_y_sigue_con_los_demas(cliente, almacen):
    web = falso.WebFalsa.con_dias(date(2026, 12, 1), date(2026, 12, 2))
    web.ficheros[falso.nombre(date(2026, 12, 1))] = falso.PAGINA_404
    montar(web)

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 1), date(2026, 12, 2))

    assert resumen.guardados == [("600", date(2026, 12, 2))]
    assert "No es un fichero marginalpdbc" in resumen.errores[0]
    # El bruto se guarda igualmente: es justo lo que se querrá mirar.
    assert len(resumen.brutos) == 2


@respx.mock
def test_un_fichero_de_otro_dia_no_se_guarda(cliente, almacen):
    web = falso.WebFalsa({falso.nombre(date(2026, 12, 1)): falso.fichero(date(2026, 12, 2))})
    montar(web)

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 1), date(2026, 12, 1))

    assert resumen.guardados == []
    assert "es del 2026-12-02" in resumen.errores[0]


@respx.mock
def test_si_falla_el_listado_no_pide_nada_mas(cliente, almacen):
    respx.get(URL_LISTADO).respond(503)
    descargas = respx.get(URL_DESCARGA)

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 1), date(2026, 12, 2))

    assert not descargas.called
    assert resumen.guardados == [] and "503" in resumen.errores[0]


@respx.mock
def test_guarda_portugal_y_no_pisa_un_dia_guardado_con_otra_zona(cliente, almacen):
    montar(falso.WebFalsa.con_dias(date(2026, 12, 3), date(2026, 12, 3)))
    descargar_omie(cliente, almacen, date(2026, 12, 3), date(2026, 12, 3), zona="PT")
    datos = almacen.leer("omie", "600", date(2026, 12, 3), date(2026, 12, 3))
    assert set(datos["zona"]) == {"PT"}
    assert datos["valor"].iloc[0] == falso.precio(falso.BASE_PT, 1)

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 3), date(2026, 12, 3))

    assert resumen.guardados == [] and "zona PT" in resumen.errores[0]

    resumen = descargar_omie(cliente, almacen, date(2026, 12, 3), date(2026, 12, 3), forzar=True)

    assert resumen.guardados == [("600", date(2026, 12, 3))]
    datos = almacen.leer("omie", "600", date(2026, 12, 3), date(2026, 12, 3))
    assert set(datos["zona"]) == {"ES"}


def test_argumentos_no_validos(cliente, almacen):
    with pytest.raises(ValueError, match="anterior"):
        descargar_omie(cliente, almacen, date(2026, 12, 3), date(2026, 12, 2))
    with pytest.raises(ValueError, match="Zona"):
        descargar_omie(cliente, almacen, date(2026, 12, 3), date(2026, 12, 3), zona="FR")
