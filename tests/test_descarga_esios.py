"""Tests de la descarga incremental de ESIOS al almacén, sin red."""

from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import respuestas_esios as falso
import respx
from respuestas_esios import QUINCE_MIN, TOKEN, URL, rangos_pedidos

from simulador.ingesta.almacen import Almacen
from simulador.ingesta.descarga import descargar_esios
from simulador.ingesta.esios import INDICADOR_PVPC, URL_BASE, ClienteESIOS, serie_desde_brutos
from simulador.ingesta.tablas import COLUMNAS


@pytest.fixture
def cliente():
    with httpx.Client(base_url=URL_BASE) as http:
        yield ClienteESIOS(token=TOKEN, http=http)


@pytest.fixture
def almacen(tmp_path):
    return Almacen(tmp_path)


@pytest.fixture
def api():
    """La API simulada: responde a cualquier rango con días completos de las tres zonas."""
    with respx.mock:
        yield respx.get(URL).mock(side_effect=falso.responder_rango)


def test_guarda_un_parquet_canonico_por_dia_y_el_bruto(cliente, almacen, api):
    resumen = descargar_esios(cliente, almacen, date(2026, 11, 26), date(2026, 11, 27))

    assert resumen.guardados == [("600", date(2026, 11, 26)), ("600", date(2026, 11, 27))]
    assert resumen.errores == [] and resumen.incompletos == []
    assert rangos_pedidos(api) == [("2026-11-26", "2026-11-27")]

    datos = almacen.leer("esios", "600", date(2026, 11, 26), date(2026, 11, 27))
    assert tuple(datos.columns) == COLUMNAS
    assert len(datos) == 2 * 96
    assert set(datos["duracion"]) == {QUINCE_MIN}
    assert set(datos["fuente"]) == {"esios"} and set(datos["zona"]) == {"ES"}
    assert set(datos["unidad"]) == {"EUR/MWh"}
    # Solo los precios españoles: los de Portugal y Francia se quedan en el bruto.
    assert datos["valor"].min() >= 100.0 and datos["valor"].max() < 200.0

    # El bruto va en la carpeta del indicador y conserva las tres zonas.
    [bruto] = map(Path, resumen.brutos)
    assert bruto.parent == almacen.raiz / "bruto" / "esios" / "indicador-600"
    assert bruto.name.startswith("2026-11-26_2026-11-27__")
    assert serie_desde_brutos([bruto.read_bytes()], "PT").puntos[0].valor == 200.0


def test_no_vuelve_a_pedir_los_dias_que_ya_tiene(cliente, almacen, api):
    descargar_esios(cliente, almacen, date(2026, 11, 26), date(2026, 11, 27))
    api.reset()

    resumen = descargar_esios(cliente, almacen, date(2026, 11, 26), date(2026, 11, 27))

    assert api.calls.call_count == 0
    assert resumen.guardados == []
    assert resumen.ya_estaban == [date(2026, 11, 26), date(2026, 11, 27)]


def test_solo_pide_los_huecos_del_rango(cliente, almacen, api):
    for dia in (date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 8)):
        descargar_esios(cliente, almacen, dia, dia)
    api.reset()

    resumen = descargar_esios(cliente, almacen, date(2026, 11, 1), date(2026, 11, 10))

    assert rangos_pedidos(api) == [
        ("2026-11-01", "2026-11-02"),
        ("2026-11-05", "2026-11-07"),
        ("2026-11-09", "2026-11-10"),
    ]
    assert len(resumen.guardados) == 7
    assert len(resumen.ya_estaban) == 3


def test_un_hueco_largo_se_pide_en_tramos_de_15_dias(cliente, almacen, api):
    descargar_esios(cliente, almacen, date(2026, 1, 1), date(2026, 2, 10))

    assert rangos_pedidos(api) == [
        ("2026-01-01", "2026-01-15"),
        ("2026-01-16", "2026-01-30"),
        ("2026-01-31", "2026-02-10"),
    ]
    assert len(list((almacen.raiz / "canonico" / "esios" / "600").iterdir())) == 41


@respx.mock
def test_cada_indicador_cuesta_su_propia_peticion(cliente, almacen):
    spot = respx.get(URL).mock(side_effect=falso.responder_rango)
    pvpc = respx.get(falso.url(INDICADOR_PVPC)).mock(side_effect=falso.responder_rango)

    resumen = descargar_esios(
        cliente,
        almacen,
        date(2026, 11, 27),
        date(2026, 11, 27),
        indicadores=("600", INDICADOR_PVPC),
    )

    assert spot.calls.call_count == 1 and pvpc.calls.call_count == 1
    assert resumen.guardados == [
        ("600", date(2026, 11, 27)),
        (INDICADOR_PVPC, date(2026, 11, 27)),
    ]
    assert len(resumen.brutos) == 2


def test_la_zona_se_guarda_en_la_columna_zona(cliente, almacen, api):
    descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), zona="PT")

    datos = almacen.leer("esios", "600", date(2026, 11, 27), date(2026, 11, 27))
    assert set(datos["zona"]) == {"PT"}
    assert datos["valor"].min() >= 200.0
    assert almacen.zonas_del_dia("esios", "600", date(2026, 11, 27)) == {"PT"}


def test_un_dia_guardado_con_otra_zona_no_se_sobrescribe(cliente, almacen, api):
    descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27))
    api.reset()

    resumen = descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), zona="PT")

    assert api.calls.call_count == 0
    assert resumen.guardados == []
    assert len(resumen.errores) == 1
    assert "ya está guardado con la zona ES" in resumen.errores[0]
    # Los datos de España siguen intactos.
    datos = almacen.leer("esios", "600", date(2026, 11, 27), date(2026, 11, 27))
    assert set(datos["zona"]) == {"ES"}


def test_forzar_permite_cambiar_de_zona(cliente, almacen, api):
    descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27))

    resumen = descargar_esios(
        cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), zona="PT", forzar=True
    )

    assert resumen.guardados == [("600", date(2026, 11, 27))]
    assert resumen.errores == []
    assert almacen.zonas_del_dia("esios", "600", date(2026, 11, 27)) == {"PT"}


@respx.mock
def test_un_dia_incompleto_no_se_guarda_y_se_vuelve_a_pedir(cliente, almacen):
    # El 27 llega entero; del 28 solo han publicado la primera mitad.
    momentos = falso.instantes(date(2026, 11, 27), QUINCE_MIN)
    momentos += falso.instantes(date(2026, 11, 28), QUINCE_MIN)[:48]
    ruta = respx.get(URL).respond(json=falso.indicador(falso.valores(momentos)))

    resumen = descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 28))

    assert resumen.guardados == [("600", date(2026, 11, 27))]
    assert resumen.incompletos == [("600", date(2026, 11, 28))]
    assert not almacen.tiene_dia("esios", "600", "ES", date(2026, 11, 28))

    ruta.reset()
    descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 28))
    assert rangos_pedidos(ruta) == [("2026-11-28", "2026-11-28")]


@respx.mock
def test_un_tramo_que_falla_se_anota_y_los_demas_se_guardan(cliente, almacen):
    def responder(peticion: httpx.Request) -> httpx.Response:
        # Falla el segundo de los tres tramos de 15 días.
        if peticion.url.params["start_date"].startswith("2026-01-16"):
            return httpx.Response(502, json={"message": "Bad Gateway"})
        return falso.responder_rango(peticion)

    respx.get(URL).mock(side_effect=responder)

    resumen = descargar_esios(cliente, almacen, date(2026, 1, 1), date(2026, 2, 10))

    # Se guardan los otros dos tramos: 15 días y 11.
    assert len(resumen.guardados) == 26
    assert resumen.errores == [
        "indicador 600, 2026-01-16 a 2026-01-30: ESIOS respondió 502: Bad Gateway"
    ]
    # El tramo fallido no deja bruto: no llegó nada que guardar.
    assert len(resumen.brutos) == 2


@respx.mock
def test_un_dia_sin_publicar_queda_incompleto_y_no_cuenta_como_error(cliente, almacen):
    # ESIOS responde 200 con la lista de valores vacía mientras no publica.
    respx.get(URL).respond(json=falso.indicador())

    resumen = descargar_esios(cliente, almacen, date(2027, 6, 1), date(2027, 6, 2))

    assert resumen.guardados == []
    # Sin errores: el comando no debe terminar con código 1 por esto.
    assert resumen.errores == []
    assert resumen.incompletos == [("600", date(2027, 6, 1)), ("600", date(2027, 6, 2))]
    # El bruto vacío se guarda igual: documenta que ese día se pidió.
    assert len(resumen.brutos) == 1


@respx.mock
def test_una_respuesta_sin_la_zona_guarda_el_bruto_pero_no_datos(cliente, almacen):
    solo_espana = falso.indicador(falso.valores(falso.instantes(date(2026, 11, 27), QUINCE_MIN)))
    respx.get(URL).respond(json=solo_espana)

    resumen = descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), zona="FR")

    assert resumen.guardados == []
    assert len(resumen.errores) == 1 and "no trae la zona Francia" in resumen.errores[0]
    assert len(resumen.brutos) == 1


@respx.mock
def test_una_respuesta_con_formato_roto_guarda_el_bruto_pero_no_datos(cliente, almacen):
    respx.get(URL).respond(text="<html>mantenimiento</html>")

    resumen = descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27))

    assert resumen.guardados == []
    assert len(resumen.errores) == 1 and "Formato de respuesta inesperado" in resumen.errores[0]
    [bruto] = map(Path, resumen.brutos)
    assert bruto.read_text() == "<html>mantenimiento</html>"


def test_rechaza_un_rango_al_reves(cliente, almacen):
    with pytest.raises(ValueError, match="anterior a inicio"):
        descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27) - timedelta(1))


def test_rechaza_una_lista_de_indicadores_vacia(cliente, almacen):
    with pytest.raises(ValueError, match="al menos un indicador"):
        descargar_esios(cliente, almacen, date(2026, 11, 27), date(2026, 11, 27), indicadores=())
