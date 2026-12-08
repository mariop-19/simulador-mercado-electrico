"""Tests del comando ``python -m simulador.ingesta``, sin red."""

from datetime import date

import pytest
import respuestas_esios as falso_esios
import respuestas_omie as falso_omie
import respuestas_redata as falso
import respx
from respuestas_redata import URL

from simulador.dominio.canonico import tabla
from simulador.ingesta.__main__ import main
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.omie import serie_desde_bruto as serie_omie


@pytest.fixture
def api():
    with respx.mock:
        yield respx.get(URL).mock(side_effect=falso.responder_rango)


def test_descarga_un_dia_y_lo_guarda(tmp_path, api, capsys):
    codigo = main(["redata", "2026-11-27", "--data-dir", str(tmp_path)])

    assert codigo == 0
    assert (tmp_path / "canonico" / "redata" / "600" / "2026-11-27.parquet").exists()
    assert len(list((tmp_path / "bruto").rglob("*.json"))) == 1
    salida = capsys.readouterr().out
    assert "guardados:  1" in salida


def test_un_rango_con_varias_series(tmp_path, api):
    codigo = main(
        [
            "redata",
            "2026-11-26",
            "2026-11-27",
            "--serie",
            "600",
            "--serie",
            "1001",
            "--data-dir",
            str(tmp_path),
        ]
    )

    assert codigo == 0
    assert api.calls.call_count == 1
    assert len(list((tmp_path / "canonico").rglob("*.parquet"))) == 4


def test_la_segunda_vez_no_pide_nada(tmp_path, api, capsys):
    main(["redata", "2026-11-27", "--data-dir", str(tmp_path)])
    api.reset()

    main(["redata", "2026-11-27", "--data-dir", str(tmp_path)])

    assert api.calls.call_count == 0
    assert "ya estaban: 1" in capsys.readouterr().out


def test_lee_la_carpeta_de_datos_de_data_dir(tmp_path, api, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "desde-env"))

    main(["redata", "2026-11-27"])

    assert (tmp_path / "desde-env" / "canonico" / "redata" / "600" / "2026-11-27.parquet").exists()


@respx.mock
def test_termina_con_1_si_un_tramo_falla(tmp_path, capsys):
    respx.get(URL).respond(502, json={"errors": [{"detail": "No disponible"}]})

    codigo = main(["redata", "2026-11-30", "--data-dir", str(tmp_path)])

    assert codigo == 1
    assert "No disponible" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argumentos",
    [
        ["redata", "27/11/2026"],
        ["redata", "2026-11-27", "2026-11-26"],
        ["otra-fuente", "2026-11-27"],
    ],
)
def test_argumentos_no_validos_salen_con_2(argumentos, tmp_path):
    with pytest.raises(SystemExit) as salida:
        main([*argumentos, "--data-dir", str(tmp_path)])

    assert salida.value.code == 2


def test_no_toca_la_red_si_los_argumentos_fallan(tmp_path):
    with respx.mock(assert_all_called=False) as mock:
        ruta = mock.get(URL)
        with pytest.raises(SystemExit):
            main(["redata", "2026-11-27", "2026-11-26", "--data-dir", str(tmp_path)])
    assert not ruta.called


# --- ESIOS --------------------------------------------------------------------
# Mismo comando, otra fuente: aquí lo que se comprueba es el token y la zona.


@pytest.fixture
def api_esios(monkeypatch):
    monkeypatch.setenv("ESIOS_TOKEN", falso_esios.TOKEN)
    with respx.mock:
        yield respx.get(falso_esios.URL).mock(side_effect=falso_esios.responder_rango)


def test_esios_descarga_un_dia_y_lo_guarda(tmp_path, api_esios, capsys):
    codigo = main(["esios", "2026-11-27", "--data-dir", str(tmp_path)])

    assert codigo == 0
    assert (tmp_path / "canonico" / "esios" / "600" / "2026-11-27.parquet").exists()
    assert len(list((tmp_path / "bruto" / "esios" / "indicador-600").glob("*.json"))) == 1
    salida = capsys.readouterr().out
    assert "ESIOS del 2026-11-27 al 2026-11-27" in salida and "zona ES" in salida


def test_esios_manda_el_token_de_la_configuracion(tmp_path, api_esios):
    main(["esios", "2026-11-27", "--data-dir", str(tmp_path)])

    assert api_esios.calls.last.request.headers["x-api-key"] == falso_esios.TOKEN


def test_esios_puede_pedir_otra_zona(tmp_path, api_esios):
    codigo = main(["esios", "2026-11-27", "--zona", "PT", "--data-dir", str(tmp_path)])

    assert codigo == 0
    datos = Almacen(tmp_path).leer("esios", "600", date(2026, 11, 27), date(2026, 11, 27))
    assert set(datos["zona"]) == {"PT"}


def test_esios_sin_token_sale_con_2_y_no_toca_la_red(tmp_path, monkeypatch):
    # Una variable de entorno vacía gana al .env que pueda haber en la carpeta.
    monkeypatch.setenv("ESIOS_TOKEN", "")

    with respx.mock(assert_all_called=False) as mock:
        ruta = mock.get(falso_esios.URL)
        with pytest.raises(SystemExit) as salida:
            main(["esios", "2026-11-27", "--data-dir", str(tmp_path)])

    assert salida.value.code == 2
    assert not ruta.called


def test_esios_con_una_zona_que_no_existe_sale_con_2(tmp_path, monkeypatch):
    monkeypatch.setenv("ESIOS_TOKEN", falso_esios.TOKEN)

    # Italia no está entre las zonas del indicador 600, así que argparse corta
    # antes de abrir el cliente. El mock comprueba que no se toca la red.
    with respx.mock(assert_all_called=False) as mock:
        ruta = mock.get(falso_esios.URL)
        with pytest.raises(SystemExit) as salida:
            main(["esios", "2026-11-27", "--zona", "IT", "--data-dir", str(tmp_path)])

    assert salida.value.code == 2
    assert not ruta.called


# --- OMIE y el cruce ----------------------------------------------------------
# OMIE no lleva token. ``validar`` no toca la red: cruza lo que hay en la carpeta.


@pytest.fixture
def web_omie():
    web = falso_omie.WebFalsa.con_dias(date(2026, 11, 26), date(2026, 11, 27))
    with respx.mock:
        respx.get(falso_omie.URL_LISTADO).mock(side_effect=web.responder_listado)
        yield respx.get(falso_omie.URL_DESCARGA).mock(side_effect=web.responder_descarga)


def test_omie_descarga_y_guarda(tmp_path, web_omie, capsys):
    codigo = main(["omie", "2026-11-26", "2026-11-27", "--data-dir", str(tmp_path)])

    assert codigo == 0
    assert web_omie.call_count == 2
    assert (tmp_path / "canonico" / "omie" / "600" / "2026-11-27.parquet").exists()
    assert len(list((tmp_path / "bruto" / "omie" / "marginalpdbc").glob("*.1"))) == 2
    assert "OMIE del 2026-11-26 al 2026-11-27, zona ES" in capsys.readouterr().out


def test_omie_puede_guardar_portugal(tmp_path, web_omie):
    main(["omie", "2026-11-27", "--zona", "PT", "--data-dir", str(tmp_path)])

    datos = Almacen(tmp_path).leer("omie", "600", date(2026, 11, 27), date(2026, 11, 27))
    assert set(datos["zona"]) == {"PT"}


def _guardar_las_tres(raiz, dia, cambiar_redata=None):
    """Guarda el mismo día de OMIE como omie, redata y esios; opcionalmente altera redata."""
    almacen = Almacen(raiz)
    puntos = list(serie_omie(falso_omie.fichero(dia)).puntos)
    for fuente in ("omie", "redata", "esios"):
        propios = cambiar_redata(puntos) if fuente == "redata" and cambiar_redata else puntos
        almacen.guardar_dia(fuente, "600", dia, tabla(fuente, "600", "ES", "EUR/MWh", propios))


def test_validar_sale_con_0_si_todo_cuadra(tmp_path, capsys):
    _guardar_las_tres(tmp_path, date(2026, 11, 27))

    with respx.mock(assert_all_called=False) as mock:
        codigo = main(["validar", "2026-11-27", "--data-dir", str(tmp_path)])
    assert not mock.calls

    salida = capsys.readouterr().out
    assert codigo == 0
    assert "Cruce con omie del 2026-11-27 al 2026-11-27, serie 600, zona ES" in salida
    assert "redata: 1 cuadra, 0 difiere" in salida and "todo cuadra" in salida


def test_validar_muestra_los_periodos_que_no_cuadran_y_sale_con_1(tmp_path, capsys):
    def cambiar(puntos):
        return [puntos[0].model_copy(update={"valor": 1.0}), *puntos[1:]]

    _guardar_las_tres(tmp_path, date(2026, 11, 27), cambiar)

    codigo = main(["validar", "2026-11-27", "--fuente", "redata", "--data-dir", str(tmp_path)])

    salida = capsys.readouterr().out
    assert codigo == 1
    assert "2026-11-27 redata [difiere]: 1 periodos con otro precio" in salida
    # El periodo, en hora peninsular con su desfase, y los dos precios.
    assert "2026-11-27T00:00+01:00  omie 100.01  redata 1.00" in salida
    assert "esios" not in salida.split("\n", 1)[1]


def test_validar_sin_datos_sale_con_1(tmp_path, capsys):
    codigo = main(["validar", "2026-11-27", "--data-dir", str(tmp_path)])

    assert codigo == 1
    assert "[sin datos]: redata no tiene el 2026-11-27" in capsys.readouterr().out


def test_validar_con_tolerancia_negativa_sale_con_2(tmp_path):
    with pytest.raises(SystemExit) as salida:
        main(["validar", "2026-11-27", "--tolerancia", "-1", "--data-dir", str(tmp_path)])

    assert salida.value.code == 2


def test_validar_cuenta_los_dias_agrupados_de_2025(tmp_path, capsys):
    dia = date(2025, 6, 1)
    almacen = Almacen(tmp_path)
    horarios = list(serie_omie(falso_omie.fichero(dia, falso_omie.UNA_HORA)).puntos)
    cuartos = [
        p.model_copy(update={"inicio": p.inicio + k * falso_omie.QUINCE_MIN}).model_copy(
            update={"duracion": falso_omie.QUINCE_MIN}
        )
        for p in horarios
        for k in range(4)
    ]
    almacen.guardar_dia("omie", "600", dia, tabla("omie", "600", "ES", "EUR/MWh", horarios))
    almacen.guardar_dia("esios", "600", dia, tabla("esios", "600", "ES", "EUR/MWh", cuartos))

    codigo = main(["validar", "2025-06-01", "--fuente", "esios", "--data-dir", str(tmp_path)])

    assert codigo == 0
    assert "esios: 1 cuadra, 0 difiere, 0 sin datos, 0 inválido (1 agrupados" in (
        capsys.readouterr().out
    )
