"""La Lambda de ingesta de punta a punta, con ESIOS y AWS simulados."""

import logging
import subprocess
import sys
import tomllib
from datetime import date, timedelta
from importlib.metadata import packages_distributions
from pathlib import Path

import boto3
import httpx
import pytest
import respuestas_esios as falso
import respx
from ayudas_nube import BUCKET, TABLA, nube_simulada
from botocore.exceptions import ClientError
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from pydantic import ValidationError

from simulador.nube import manejador as modulo
from simulador.nube.almacen import REGION
from simulador.nube.manejador import FaltanPrecios, manejador

HOY = date(2026, 11, 27)
MANANA = HOY + timedelta(days=1)
RANGO = [HOY + timedelta(days=n) for n in range(-7, 2)]
PARAMETRO = "/simulador/esios-token"
RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def nube(monkeypatch):
    """La función desplegada: tabla, bucket, token en Parameter Store y variables de entorno."""
    monkeypatch.setenv("TABLA_PRECIOS", TABLA)
    monkeypatch.setenv("BUCKET_BRUTOS", BUCKET)
    monkeypatch.setenv("PARAMETRO_TOKEN", PARAMETRO)
    nivel = logging.getLogger().level
    with nube_simulada() as (almacen, _):
        poner_token(falso.TOKEN)
        yield almacen
    logging.getLogger().setLevel(nivel)


@pytest.fixture
def hoy(monkeypatch):
    """Fija el reloj a las 13:30 de Madrid del 27 de noviembre. Devuelve cómo moverlo."""
    reloj = {"dia": HOY}

    class Reloj(modulo.datetime):
        @classmethod
        def now(cls, tz=None):
            d = reloj["dia"]
            return cls(d.year, d.month, d.day, 13, 30, tzinfo=tz)

    monkeypatch.setattr(modulo, "datetime", Reloj)
    return lambda dia: reloj.update(dia=dia)


@pytest.fixture
def esios(hoy):
    with respx.mock:
        yield respx.get(falso.URL).mock(side_effect=falso.responder_rango)


def poner_token(token: str) -> None:
    boto3.client("ssm", region_name=REGION).put_parameter(
        Name=PARAMETRO, Value=token, Type="SecureString", Overwrite=True
    )


def publicado_hasta(ultimo: date):
    """ESIOS sin los días posteriores a ``ultimo``: es lo que responde antes de publicarlos."""

    def responder(peticion: httpx.Request) -> httpx.Response:
        desde = date.fromisoformat(peticion.url.params["start_date"][:10])
        hasta = date.fromisoformat(peticion.url.params["end_date"][:10])
        momentos = [
            t
            for n in range((hasta - desde).days + 1)
            if desde + timedelta(days=n) <= ultimo
            for t in falso.instantes(desde + timedelta(days=n), falso.QUINCE_MIN)
        ]
        return httpx.Response(200, json=falso.indicador(falso.valores(momentos)))

    return responder


def test_la_primera_vez_trae_una_semana_y_manana(nube, esios):
    resultado = manejador({}, None)

    assert resultado == {"guardados": [str(d) for d in RANGO], "faltan": [], "errores": []}
    assert [d.dia for d in nube.dias("esios", "600", "ES")] == RANGO
    assert falso.rangos_pedidos(esios) == [("2026-11-20", "2026-11-28")]
    assert esios.calls.last.request.headers["x-api-key"] == falso.TOKEN
    assert len(nube.claves_de_brutos()) == 1


def test_si_no_falta_nada_no_llama_a_esios(nube, esios):
    manejador({}, None)

    assert manejador({"ultimo_intento": True}, None)["guardados"] == []
    assert esios.call_count == 1  # la primera


def test_un_hueco_se_arregla_solo_al_dia_siguiente(nube, esios, hoy):
    esios.side_effect = publicado_hasta(HOY)
    assert manejador({}, None)["faltan"] == [str(MANANA)]

    hoy(MANANA)
    esios.side_effect = falso.responder_rango

    assert manejador({}, None)["guardados"] == [str(MANANA), str(MANANA + timedelta(days=1))]


def test_manana_sin_publicar_solo_falla_en_el_ultimo_intento(nube, esios):
    esios.side_effect = publicado_hasta(HOY)

    assert manejador({"ultimo_intento": False}, None)["faltan"] == [str(MANANA)]
    with pytest.raises(FaltanPrecios, match="Faltan los precios de 2026-11-28"):
        manejador({"ultimo_intento": True}, None)
    # Lo que sí había está guardado aunque la ejecución acabe en error.
    assert [d.dia for d in nube.dias("esios", "600", "ES")] == RANGO[:-1]


@pytest.mark.parametrize("fallo", [httpx.ConnectTimeout("x"), httpx.Response(503)])
def test_un_fallo_de_esios_no_avisa_hasta_el_ultimo_intento(nube, esios, fallo):
    if isinstance(fallo, httpx.Response):
        esios.side_effect = None
        esios.return_value = fallo
    else:
        esios.side_effect = fallo

    resultado = manejador({}, None)

    assert len(resultado["faltan"]) == len(RANGO) and len(resultado["errores"]) == 1
    with pytest.raises(FaltanPrecios, match="Errores: indicador 600"):
        manejador({"ultimo_intento": True}, None)


def test_un_fallo_de_aws_avisa_siempre(nube, esios, monkeypatch):
    monkeypatch.setenv("TABLA_PRECIOS", "no-existe")

    with pytest.raises(ClientError, match="ResourceNotFound"):
        manejador({}, None)


@pytest.mark.parametrize("evento", [{"ultimo_intneto": True}, {"ultimo_intento": "false"}])
def test_un_evento_mal_escrito_falla_en_vez_de_dejar_la_alarma_muda(nube, esios, evento):
    with pytest.raises(ValidationError):
        manejador(evento, None)


def test_el_token_no_sale_en_los_logs_ni_en_los_errores(nube, esios, caplog):
    esios.side_effect = httpx.LocalProtocolError(f"Illegal header value b'{falso.TOKEN}'")

    with pytest.raises(FaltanPrecios) as error:
        manejador({"ultimo_intento": True}, None)

    assert "LocalProtocolError" in str(error.value)
    assert falso.TOKEN not in str(error.value) and falso.TOKEN not in caplog.text


# --- El paquete -----------------------------------------------------------------


def _requisitos() -> dict[str, Requirement]:
    lineas = (RAIZ / "infra" / "lambda" / "requirements.txt").read_text("utf-8").splitlines()
    requisitos = [Requirement(li) for li in lineas if li.strip() and not li.startswith("#")]
    return {canonicalize_name(r.name): r for r in requisitos}


# Se ejecuta en otro proceso, porque en este ya está todo cargado.
IMPORTAR_SIN_LO_AJENO = """
import sys

class Bloqueo:
    def find_spec(self, nombre, ruta=None, destino=None):
        if nombre.partition(".")[0] in ajenos:
            raise ModuleNotFoundError(f"{nombre} no va en el paquete", name=nombre)

ajenos = set(sys.argv[1:])
sys.meta_path.insert(0, Bloqueo())
import simulador.nube.manejador
"""


def test_la_lambda_arranca_solo_con_lo_que_va_en_su_paquete():
    """Ni pandas ni nada que no esté en ``requirements.txt`` (ADR-0010)."""
    propias = {*_requisitos(), "simulador-mercado-electrico"}
    ajenos = [
        modulo
        for modulo, de in packages_distributions().items()
        if not propias & {canonicalize_name(d) for d in de}
    ]
    assert {"pandas", "pyarrow", "numpy"} <= set(ajenos)

    salida = subprocess.run(
        [sys.executable, "-c", IMPORTAR_SIN_LO_AJENO, *ajenos], capture_output=True, text=True
    )

    assert salida.returncode == 0, salida.stderr


def test_las_versiones_del_paquete_cumplen_las_del_proyecto():
    proyecto = tomllib.loads((RAIZ / "pyproject.toml").read_text("utf-8"))["project"]
    pedidas = [*proyecto["dependencies"], *proyecto["optional-dependencies"]["nube"]]
    fijas = _requisitos()

    comunes = 0
    for pedida in map(Requirement, pedidas):
        if fija := fijas.get(canonicalize_name(pedida.name)):
            [version] = fija.specifier
            assert version.operator == "==" and version.version in pedida.specifier
            comunes += 1
    assert comunes == 4  # boto3, httpx, pydantic y tzdata
