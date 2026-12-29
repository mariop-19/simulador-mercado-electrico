"""Tests del ``POST /backtests``: lo que lanza, lo que responde y lo que rechaza."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from ayudas import llenar
from fastapi.testclient import TestClient

from simulador.api import dependencias, disco
from simulador.api.app import crear_app
from simulador.api.dependencias import lanzador_de_backtests, lector_de_resultados, topes
from simulador.api.disco import BacktestsEnDisco, ResultadosEnDisco
from simulador.backtest.__main__ import main
from simulador.config import Configuracion, ParametrosApi
from simulador.dominio.bateria import ParametrosBateria
from simulador.estrategias.registro import ESTRATEGIAS

DESDE, HASTA = date(2026, 10, 30), date(2026, 11, 5)
DOS_DIAS = {"inicio": "2026-11-01", "fin": "2026-11-02"}
# Sin optimizar nada: para los tests en los que da igual qué se simula.
RAPIDO = {**DOS_DIAS, "estrategias": ["reposo"]}


@pytest.fixture
def datos(tmp_path):
    """Una carpeta con precios y ningún backtest."""
    llenar(tmp_path, DESDE, HASTA)
    return tmp_path


def cliente_de(raiz, limites=None, **opciones) -> TestClient:
    """La API leyendo y escribiendo en ``raiz``, con la batería por defecto."""
    app = crear_app()
    app.dependency_overrides[lector_de_resultados] = lambda: ResultadosEnDisco(raiz)
    app.dependency_overrides[lanzador_de_backtests] = lambda: BacktestsEnDisco(
        raiz, ParametrosBateria()
    )
    app.dependency_overrides[topes] = lambda: limites or ParametrosApi()
    return TestClient(app, **opciones)


@pytest.fixture
def cliente(datos):
    return cliente_de(datos)


def guardados(raiz) -> list:
    """Las carpetas de resultados, también las que estén a medias."""
    carpeta = raiz / "resultados"
    return sorted(carpeta.iterdir()) if carpeta.exists() else []


# --- lanzar ----------------------------------------------------------------------


def test_lanza_guarda_y_dice_donde(cliente, datos):
    respuesta = cliente.post("/backtests", json=DOS_DIAS)

    assert respuesta.status_code == 201
    (carpeta,) = guardados(datos)
    assert respuesta.headers["Location"] == f"/resultados/{carpeta.name}"
    assert [r["nombre"] for r in cliente.get("/resultados").json()] == [carpeta.name]
    ejecucion = respuesta.json()["ejecucion"]
    assert ejecucion["nombre"] == carpeta.name
    assert ejecucion["dias_simulados"] == 2
    # Lo que no se pide toma los mismos valores que en la CLI.
    assert ejecucion["estrategias"] == list(ESTRATEGIAS)
    assert ejecucion["fuente"] == {"fuente": "esios", "serie": "600", "zona": "ES"}
    assert ejecucion["dias_de_historia"] == 14


def test_responde_lo_mismo_que_dara_el_get(cliente):
    respuesta = cliente.post("/backtests", json=DOS_DIAS)

    assert cliente.get(respuesta.headers["Location"]).json() == respuesta.json()


def test_las_opciones_llegan_al_backtest(tmp_path):
    llenar(tmp_path, DESDE, HASTA, fuente="omie")

    respuesta = cliente_de(tmp_path).post(
        "/backtests",
        json={
            **DOS_DIAS,
            "estrategias": ["reposo", "horario_fijo"],
            "fuente": "omie",
            "dias_de_historia": 3,
        },
    )

    ejecucion = respuesta.json()["ejecucion"]
    assert ejecucion["estrategias"] == ["reposo", "horario_fijo"]
    assert ejecucion["fuente"]["fuente"] == "omie"
    assert ejecucion["dias_de_historia"] == 3


def test_da_lo_mismo_que_la_cli_con_la_bateria_del_fichero(datos, tmp_path, monkeypatch):
    """Las dos puertas, el mismo resultado (ADR-0001).

    No se inyecta nada: el lanzador es el que construye ``dependencias`` y la
    batería no es la de defecto. Si la API se olvidara de pasarla, simularía con
    la otra y este test lo vería.
    """
    bateria = ParametrosBateria(potencia_mw=2.0, capacidad_mwh=4.0)
    fichero = tmp_path / "grande.toml"
    fichero.write_bytes(b"[bateria]\npotencia_mw = 2.0\ncapacidad_mwh = 4.0\n")
    monkeypatch.setenv("DATA_DIR", str(datos))
    monkeypatch.setattr(dependencias, "configuracion", lambda: Configuracion(bateria=bateria))
    dependencias.ajustes.cache_clear()
    try:
        cliente = TestClient(crear_app())
        por_api = cliente.post("/backtests", json=DOS_DIAS).json()
        main(["2026-11-01", "2026-11-02", "--config", str(fichero), "--data-dir", str(datos)])
        (nombre,) = {c.name for c in guardados(datos)} - {por_api["ejecucion"]["nombre"]}
        por_cli = cliente.get(f"/resultados/{nombre}").json()
    finally:
        dependencias.ajustes.cache_clear()

    assert por_api["ejecucion"]["bateria"] == bateria.model_dump()
    assert por_api["metricas"] == por_cli["metricas"]
    # Todo igual, menos cuándo se lanzó y el nombre que sale de ahí.
    for ficha in (por_api["ejecucion"], por_cli["ejecucion"]):
        del ficha["nombre"], ficha["ejecutado"]
    assert por_api["ejecucion"] == por_cli["ejecucion"]


def test_un_dia_sin_precios_no_impide_simular_los_demas(tmp_path):
    llenar(tmp_path, DESDE, HASTA, faltan=(date(2026, 11, 2),))

    respuesta = cliente_de(tmp_path).post("/backtests", json=RAPIDO)

    assert respuesta.status_code == 201
    ejecucion = respuesta.json()["ejecucion"]
    assert ejecucion["dias_simulados"] == 1
    assert [d["dia"] for d in ejecucion["dias_sin_precios"]] == ["2026-11-02"]


def test_todos_los_backtests_corren_en_el_mismo_hilo(cliente, datos, monkeypatch):
    """HiGHS falla en Windows al terminar un hilo que lo ha usado: no vale uno por petición."""
    hilos = []

    def lanzar_y_apuntar(peticion, lanzar=disco.lanzar):
        hilos.append(threading.current_thread().name)
        return lanzar(peticion)

    monkeypatch.setattr(disco, "lanzar", lanzar_y_apuntar)
    with ThreadPoolExecutor(3) as clientes:
        codigos = list(
            clientes.map(lambda _: cliente.post("/backtests", json=RAPIDO).status_code, range(3))
        )

    assert codigos == [201, 201, 201]
    assert len(guardados(datos)) == 3
    assert len(hilos) == 3
    assert set(hilos) == {"backtest_0"}


# --- lo que no se atiende ----------------------------------------------------------


@pytest.mark.parametrize(
    ("cambios", "error", "mensaje"),
    [
        ({"inicio": None}, "parametros_invalidos", "inicio"),
        ({"fin": "el-lunes"}, "parametros_invalidos", "fin"),
        ({"fuente": "entsoe"}, "parametros_invalidos", "fuente"),
        ({"dias_de_historia": -1}, "parametros_invalidos", "dias_de_historia"),
        # Una errata no puede acabar lanzando todas las estrategias.
        ({"estrategia": ["reposo"]}, "parametros_invalidos", "estrategia"),
        ({"fin": "2026-10-31"}, "rango_invalido", "fin (2026-10-31) es anterior a inicio"),
        ({"estrategias": ["adivino"]}, "peticion_invalida", "adivino"),
        ({"dias_de_historia": 93}, "peticion_invalida", "el máximo por petición es 92"),
    ],
)
def test_peticiones_que_no_se_atienden(cliente, datos, cambios, error, mensaje):
    respuesta = cliente.post("/backtests", json={**RAPIDO, **cambios})

    assert respuesta.status_code == 422
    assert respuesta.json()["error"] == error
    assert mensaje in respuesta.json()["detalle"]
    assert guardados(datos) == []


@pytest.mark.parametrize("cuerpo", ["", "{esto no es json"])
def test_un_cuerpo_que_no_es_json(cliente, cuerpo):
    respuesta = cliente.post(
        "/backtests", content=cuerpo, headers={"Content-Type": "application/json"}
    )

    assert respuesta.status_code == 422
    assert respuesta.json()["error"] == "parametros_invalidos"
    assert respuesta.json()["detalle"].startswith("cuerpo: ")


def test_el_tope_de_dias_es_el_de_la_configuracion_y_va_incluido(datos):
    cliente = cliente_de(datos, ParametrosApi(dias_max_backtest=2))

    justo = cliente.post("/backtests", json=RAPIDO)
    pasado = cliente.post("/backtests", json={**RAPIDO, "fin": "2026-11-03"})

    assert justo.status_code == 201
    assert pasado.status_code == 422
    assert pasado.json()["error"] == "rango_invalido"
    assert "son 3 días y el máximo por petición es 2" in pasado.json()["detalle"]
    assert len(guardados(datos)) == 1


def test_sin_ningun_dia_simulable_dice_como_descargarlos(cliente, datos):
    respuesta = cliente.post("/backtests", json={"inicio": "2026-12-01", "fin": "2026-12-07"})

    assert respuesta.status_code == 422
    assert respuesta.json()["error"] == "sin_precios"
    detalle = respuesta.json()["detalle"]
    assert "2026-12-01: esios no tiene el 2026-12-01" in detalle
    assert "y 2 más" in detalle
    assert "python -m simulador.ingesta esios 2026-12-01 2026-12-07" in detalle
    assert guardados(datos) == []


def test_un_fallo_del_servidor_usa_el_mismo_cuerpo_y_no_cuenta_por_dentro(datos):
    """Un Parquet roto no es culpa de quien pide: 500, y la ruta no sale en la respuesta."""
    (roto,) = (datos / "canonico").rglob("2026-11-01.parquet")
    roto.write_bytes(b"esto no es un parquet")

    respuesta = cliente_de(datos, raise_server_exceptions=False).post("/backtests", json=RAPIDO)

    assert respuesta.status_code == 500
    assert respuesta.json()["error"] == "error_interno"
    assert "parquet" not in json.dumps(respuesta.json()).lower()
    assert guardados(datos) == []


# --- el contrato --------------------------------------------------------------------


def test_el_openapi_describe_el_201_y_el_formato_de_error():
    operacion = crear_app().openapi()["paths"]["/backtests"]["post"]

    assert "Location" in operacion["responses"]["201"]["headers"]
    esquema = operacion["responses"]["422"]["content"]["application/json"]["schema"]
    assert esquema["$ref"].endswith("/Error")
