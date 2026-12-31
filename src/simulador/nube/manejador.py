"""Lo que ejecuta la Lambda de ingesta: traer de ESIOS los precios que falten.

Es una puerta más, como la CLI: prepara el almacén y el cliente y llama a
``descargar_esios``. Se ejecuta varias veces al día (ADR-0007). Cada vez:

1. Mira desde hace una semana hasta mañana y pide solo lo que falte. Si un día
   falló, se arregla solo en una ejecución posterior.
2. Si no falta nada, no llama a ESIOS.
3. Si algo falta pero quedan intentos hoy, termina bien: lo normal es que REE aún
   no haya publicado, o que ESIOS haya fallado un momento.
4. En el último intento del día, si falta algo, **falla a propósito**. Es lo que
   dispara la alarma, y así un correo significa que hay algo que mirar.

Lo que no es culpa de ESIOS (no poder escribir en la tabla, un permiso que falta)
falla siempre, porque esperar no lo arregla.

Variables de entorno: ``TABLA_PRECIOS``, ``BUCKET_BRUTOS`` y ``PARAMETRO_TOKEN``, el
nombre del parámetro de Parameter Store que guarda el token de ESIOS. El token no
va en una variable porque se vería en la consola de AWS.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta
from typing import Any

import boto3
from pydantic import BaseModel, ConfigDict

from simulador.dominio.canonico import HORA_PENINSULAR
from simulador.ingesta.descarga import descargar_esios
from simulador.ingesta.esios import ClienteESIOS
from simulador.ingesta.puertos import AlmacenDeIngesta
from simulador.nube.almacen import REGION, AlmacenEnLaNube

# Cuántos días atrás se buscan huecos.
DIAS_ATRAS = 7

# Segundos de espera por petición. Menos que en la CLI: la función tiene 60 en
# total, y si se agotan muere sin poder decir qué ha pasado.
ESPERA_ESIOS = 15.0

log = logging.getLogger(__name__)


class Evento(BaseModel):
    """Lo que manda el programador en cada ejecución.

    No admite claves desconocidas: una errata en ``ultimo_intento`` dejaría la
    alarma muda sin que nadie lo notara.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    ultimo_intento: bool = False


class FaltanPrecios(Exception):
    """Se acabaron los intentos del día y sigue faltando algún precio."""


def manejador(evento: dict[str, Any], contexto: object) -> dict[str, Any]:
    """Punto de entrada de la Lambda. Devuelve un resumen, para verlo al lanzarla a mano."""
    # Lambda ya pone un destino para los logs, pero solo deja pasar los avisos.
    logging.getLogger().setLevel(logging.INFO)
    intento = Evento.model_validate(evento)
    almacen = AlmacenEnLaNube.conectar(os.environ["TABLA_PRECIOS"], os.environ["BUCKET_BRUTOS"])
    token = _leer_token(os.environ["PARAMETRO_TOKEN"])
    hoy = datetime.now(HORA_PENINSULAR).date()
    with ClienteESIOS(token, timeout=ESPERA_ESIOS) as cliente:
        return ingerir(cliente, almacen, hoy, intento.ultimo_intento)


def ingerir(
    cliente: ClienteESIOS, almacen: AlmacenDeIngesta, hoy: date, ultimo_intento: bool
) -> dict[str, Any]:
    """Descarga lo que falte alrededor de ``hoy`` y decide si hay que avisar.

    Raises:
        FaltanPrecios: en el último intento, si algún día sigue sin precios.
    """
    inicio, fin = hoy - timedelta(days=DIAS_ATRAS), hoy + timedelta(days=1)
    resumen = descargar_esios(cliente, almacen, inicio, fin)

    guardados = [dia for _, dia in resumen.guardados]
    presentes = {*guardados, *resumen.ya_estaban}
    rango = [inicio + timedelta(days=n) for n in range((fin - inicio).days + 1)]
    faltan = [dia for dia in rango if dia not in presentes]
    log.info("Del %s al %s: %d guardados, faltan %d", inicio, fin, len(guardados), len(faltan))

    if faltan:
        motivo = f"Faltan los precios de {', '.join(map(str, faltan))}"
        if resumen.errores:
            motivo += f". Errores: {'; '.join(resumen.errores)}"
        if ultimo_intento:
            raise FaltanPrecios(motivo)
        log.warning("%s. Queda otro intento hoy", motivo)

    return {
        "guardados": [str(dia) for dia in guardados],
        "faltan": [str(dia) for dia in faltan],
        "errores": resumen.errores,
    }


def _leer_token(parametro: str) -> str:
    """El token de ESIOS, descifrado. No se escribe en ningún log."""
    ssm = boto3.client("ssm", region_name=REGION)
    return ssm.get_parameter(Name=parametro, WithDecryption=True)["Parameter"]["Value"]
