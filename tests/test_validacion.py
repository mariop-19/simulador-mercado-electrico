"""Tests del cruce de fuentes con OMIE: solo lee el almacén, no hay red."""

from datetime import UTC, date, datetime, timedelta

import pytest
import respuestas_omie as falso
from respuestas_omie import QUINCE_MIN, UNA_HORA

from simulador.dominio.canonico import tabla
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.comun import PuntoPrecio
from simulador.ingesta.omie import serie_desde_bruto
from simulador.ingesta.validacion import Estado, cruzar

DIA = date(2026, 12, 3)


@pytest.fixture
def almacen(tmp_path):
    return Almacen(tmp_path)


def puntos_de_omie(dia: date = DIA, zona: str = "ES") -> list[PuntoPrecio]:
    """Los puntos de un fichero falso de OMIE: la "verdad" del test."""
    return list(serie_desde_bruto(falso.fichero(dia), zona).puntos)


def guardar(almacen: Almacen, fuente: str, puntos, dia: date = DIA, zona: str = "ES") -> None:
    almacen.guardar_dia(fuente, "600", dia, tabla(fuente, "600", zona, "EUR/MWh", puntos))


def con_precio(puntos, indice: int, valor: float) -> list[PuntoPrecio]:
    cambiados = list(puntos)
    cambiados[indice] = cambiados[indice].model_copy(update={"valor": valor})
    return cambiados


def guardar_todo(almacen: Almacen, dia: date = DIA) -> None:
    for fuente in ("omie", "redata", "esios"):
        guardar(almacen, fuente, puntos_de_omie(dia), dia)


def test_cuadra_si_las_tres_fuentes_traen_lo_mismo(almacen):
    guardar_todo(almacen)

    informe = cruzar(almacen, DIA, DIA)

    assert informe.cuadra
    assert [(d.fuente, d.estado) for d in informe.dias] == [
        ("redata", Estado.CUADRA),
        ("esios", Estado.CUADRA),
    ]
    assert informe.dias[0].periodos == 96
    assert not informe.dias[0].agrupado


def test_un_precio_distinto_se_detecta_y_se_localiza(almacen):
    guardar_todo(almacen)
    original = puntos_de_omie()
    guardar(almacen, "esios", con_precio(original, 37, original[37].valor + 0.01))

    informe = cruzar(almacen, DIA, DIA)

    assert not informe.cuadra
    redata, esios = informe.dias
    assert redata.estado is Estado.CUADRA
    assert esios.estado is Estado.DIFIERE
    assert "1 periodos con otro precio (máx. 0.01)" in esios.motivo
    [diferencia] = esios.diferencias
    assert diferencia.inicio == original[37].inicio
    assert diferencia.referencia == original[37].valor
    assert diferencia.fuente == pytest.approx(original[37].valor + 0.01)


def test_por_debajo_de_la_tolerancia_cuadra(almacen):
    guardar_todo(almacen)
    original = puntos_de_omie()
    guardar(almacen, "redata", con_precio(original, 0, original[0].valor + 0.004))

    assert cruzar(almacen, DIA, DIA).cuadra
    assert not cruzar(almacen, DIA, DIA, tolerancia=0.001).cuadra


def test_un_desfase_de_una_hora_no_pasa_desapercibido(almacen):
    # El error más fácil de cometer: los mismos 96 precios, una hora tarde. El
    # día "cubre" igual de 00:00 a 24:00 si se rota, así que se rotan los precios.
    guardar_todo(almacen)
    original = puntos_de_omie()
    valores = [p.valor for p in original]
    desplazados = [
        p.model_copy(update={"valor": v})
        for p, v in zip(original, valores[-4:] + valores[:-4], strict=True)
    ]
    guardar(almacen, "redata", desplazados)

    [redata, _] = cruzar(almacen, DIA, DIA).dias

    assert redata.estado is Estado.DIFIERE
    assert len(redata.diferencias) == 96


def test_portugal_en_lugar_de_espana_se_detecta(almacen):
    guardar_todo(almacen)
    guardar(almacen, "esios", puntos_de_omie(zona="PT"))

    [_, esios] = cruzar(almacen, DIA, DIA).dias

    assert esios.estado is Estado.DIFIERE


def test_horas_en_un_mercado_de_cuartos_no_cuadran(almacen):
    guardar_todo(almacen)
    # La fuente trae el día en horas, pero en diciembre de 2026 el mercado casa
    # por cuartos: no se pueden repartir sin inventar precios.
    horarios = puntos_de_omie()[::4]
    horarios = [p.model_copy(update={"duracion": timedelta(hours=1)}) for p in horarios]
    guardar(almacen, "redata", horarios)

    [redata, _] = cruzar(almacen, DIA, DIA).dias

    assert redata.estado is Estado.DIFIERE
    assert "periodos de 1 h y el mercado los tiene de 15 min" in redata.motivo


def cuartos_repetidos(puntos_horarios) -> list[PuntoPrecio]:
    """Cada hora repetida en cuatro cuartos, como dan ESIOS y REData en 2025."""
    return [
        PuntoPrecio(inicio=p.inicio + k * QUINCE_MIN, duracion=QUINCE_MIN, valor=p.valor)
        for p in puntos_horarios
        for k in range(4)
    ]


def test_las_horas_repetidas_en_cuartos_de_2025_cuadran_agrupadas(almacen):
    dia = date(2025, 6, 1)
    horarios = list(serie_desde_bruto(falso.fichero(dia, UNA_HORA)).puntos)
    guardar(almacen, "omie", horarios, dia)
    guardar(almacen, "esios", cuartos_repetidos(horarios), dia)

    [esios] = cruzar(almacen, dia, dia, fuentes=["esios"]).dias

    assert esios.estado is Estado.CUADRA
    assert esios.agrupado and esios.periodos == 24


def test_cuartos_distintos_dentro_de_una_hora_de_2025_no_cuadran(almacen):
    dia = date(2025, 6, 1)
    horarios = list(serie_desde_bruto(falso.fichero(dia, UNA_HORA)).puntos)
    guardar(almacen, "omie", horarios, dia)
    cuartos = cuartos_repetidos(horarios)
    cuartos[5] = cuartos[5].model_copy(update={"valor": 1.0})
    guardar(almacen, "esios", cuartos, dia)

    [esios] = cruzar(almacen, dia, dia, fuentes=["esios"]).dias

    assert esios.estado is Estado.DIFIERE
    assert "precios distintos" in esios.motivo


def test_un_dia_que_falta_queda_sin_datos_y_no_cuadra(almacen):
    guardar(almacen, "omie", puntos_de_omie())
    guardar(almacen, "redata", puntos_de_omie())

    informe = cruzar(almacen, DIA, DIA)

    assert not informe.cuadra
    assert informe.dias[1].estado is Estado.SIN_DATOS
    assert informe.dias[1].motivo == "esios no tiene el 2026-12-03"


def test_sin_la_referencia_ningun_dia_queda_validado(almacen):
    guardar(almacen, "redata", puntos_de_omie())

    [redata] = cruzar(almacen, DIA, DIA, fuentes=["redata"]).dias

    assert redata.estado is Estado.SIN_DATOS and redata.motivo == "omie no tiene el 2026-12-03"


def test_un_dia_guardado_con_otra_zona_queda_sin_datos(almacen):
    guardar_todo(almacen)
    guardar(almacen, "esios", puntos_de_omie(zona="PT"), zona="PT")

    [_, esios] = cruzar(almacen, DIA, DIA).dias

    assert esios.estado is Estado.SIN_DATOS
    assert "zona PT" in esios.motivo


def test_un_dia_guardado_con_huecos_es_invalido(almacen):
    guardar_todo(almacen)
    puntos = puntos_de_omie()
    guardar(almacen, "redata", puntos[:40] + puntos[41:])

    [redata, _] = cruzar(almacen, DIA, DIA).dias

    assert redata.estado is Estado.INVALIDO


def test_recorre_el_rango_dia_a_dia_y_cuenta_por_fuente(almacen):
    for n in range(3):
        guardar_todo(almacen, DIA + timedelta(days=n))
    original = puntos_de_omie(DIA + timedelta(days=1))
    guardar(almacen, "redata", con_precio(original, 5, 0.0), DIA + timedelta(days=1))

    informe = cruzar(almacen, DIA, DIA + timedelta(days=2))

    assert len(informe.dias) == 6
    assert informe.contar("redata", Estado.CUADRA) == 2
    assert informe.contar("redata", Estado.DIFIERE) == 1
    assert informe.contar("esios", Estado.CUADRA) == 3


def test_un_dia_de_cambio_de_hora_cuadra(almacen):
    dia = date(2026, 10, 25)
    guardar_todo(almacen, dia)

    informe = cruzar(almacen, dia, dia)

    assert informe.cuadra and informe.dias[0].periodos == 100
    assert informe.dias[0].fuente == "redata"


def test_argumentos_no_validos(almacen):
    with pytest.raises(ValueError, match="anterior"):
        cruzar(almacen, DIA, DIA - timedelta(days=1))
    with pytest.raises(ValueError, match="al menos una"):
        cruzar(almacen, DIA, DIA, fuentes=[])
    with pytest.raises(ValueError, match="referencia"):
        cruzar(almacen, DIA, DIA, fuentes=["omie"])
    with pytest.raises(ValueError, match="negativa"):
        cruzar(almacen, DIA, DIA, tolerancia=-1)


def test_la_diferencia_guarda_el_instante_en_utc(almacen):
    guardar_todo(almacen)
    guardar(almacen, "redata", con_precio(puntos_de_omie(), 0, 1.0))

    [redata, _] = cruzar(almacen, DIA, DIA).dias

    assert redata.diferencias[0].inicio == datetime(2026, 12, 2, 23, 0, tzinfo=UTC)
