"""Cliente de REData (apidatos.ree.es) para los precios del mercado en tiempo real.

El widget ``mercados/precios-mercados-tiempo-real`` devuelve varias series en la
misma respuesta: la ``600`` es el precio del mercado spot peninsular y la ``1001``
el PVPC. Este cliente descarga una de ellas, valida la respuesta con pydantic y la
devuelve con los instantes en UTC y la duración de cada periodo explícita.

Comportamientos de la API que el cliente asume (comprobados en noviembre de 2026):

- ``start_date`` y ``end_date`` se interpretan en hora peninsular, y la respuesta
  trae cada instante con su desfase (``+01:00`` o ``+02:00``).
- Un rango de más de 31 días devuelve un 400, así que se pide en tramos.
- La granularidad depende de la fecha y no de ``time_trunc``: la serie 600 viene
  en cuartos de hora en 2025 y 2026, pero en horas en 2024. Por eso la duración
  de cada punto se deduce de los instantes.
- Los errores llegan como JSON ``{"errors": [{"status", "title", "detail"}]}``,
  y pedir un día aún no publicado devuelve un 502.

Recorrido de una llamada a ``ClienteREData.precios``::

    precios(inicio, fin)
      ├─ tramos()                parte el rango en trozos de ≤ 31 días
      ├─ descargar()             una petición HTTP por trozo; devuelve el JSON en bruto
      └─ serie_desde_brutos()    valida cada bruto con los modelos _…Crudo y llama a
           └─ _normalizar()      une los trozos, pasa a UTC y calcula duraciones
                → SeriePrecios con sus PuntoPrecio

``descargar`` y ``serie_desde_brutos`` son públicas por separado para que la
ingesta pueda guardar el bruto antes de normalizarlo, y reprocesarlo más tarde
sin volver a llamar a la API.
"""

# Hace que las anotaciones de tipo se guarden como texto y no se evalúen al
# cargar el módulo. Permite, por ejemplo, que un campo se llame ``datetime``
# sin chocar con el tipo ``datetime`` (ver ``_ValorCrudo``).
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

# Dirección de la API. El ``/es/`` es el idioma de los textos (títulos de las
# series y mensajes de error); con ``/en/`` vendrían en inglés.
URL_BASE = "https://apidatos.ree.es/es/datos"
# Ruta del widget, relativa a ``URL_BASE``: categoría ``mercados`` y widget
# ``precios-mercados-tiempo-real``.
RUTA_PRECIOS_TIEMPO_REAL = "/mercados/precios-mercados-tiempo-real"

# Cómo se identifica esta fuente en el modelo canónico y en el almacén local.
FUENTE = "redata"
# El precio de este widget es el del mercado peninsular español.
ZONA = "ES"
# Nombre del conjunto de datos en la carpeta de brutos: el widget de la ruta.
CONJUNTO_PRECIOS = "precios-mercados-tiempo-real"

# Identificadores de las series que trae ese widget (campo ``id`` de cada
# elemento de ``included`` en la respuesta).
SERIE_PRECIO_SPOT = "600"  # Precio marginal del mercado diario (spot), €/MWh
SERIE_PVPC = "1001"  # Precio voluntario para el pequeño consumidor, €/MWh

# Tope de días por petición que admite REE: con 32 responde 400.
DIAS_MAXIMOS_POR_PETICION = 31


class ErrorREData(Exception):
    """Error propio del cliente: la API falló o respondió algo que no entendemos.

    Tener una excepción propia permite que quien use el cliente capture solo los
    fallos de REData (``except ErrorREData``) sin tragarse otros errores del
    programa. Cubre tres casos:

    - La API respondió con un código de error HTTP (4xx o 5xx).
    - La respuesta llegó, pero su JSON no tiene la forma esperada.
    - La respuesta no trae la serie pedida o trae muy pocos puntos.

    Atributos:
        status: código HTTP de la respuesta, o ``None`` si el error no viene de
            un código HTTP (por ejemplo, un JSON con formato inesperado).
    """

    def __init__(self, mensaje: str, status: int | None = None) -> None:
        # ``super().__init__`` guarda el mensaje para que ``str(error)`` lo muestre.
        super().__init__(mensaje)
        self.status = status


# --- Modelo de salida -------------------------------------------------------
# Lo que el cliente devuelve. Son modelos pydantic: validan los tipos al crearse
# y se pueden convertir a dict o JSON con ``model_dump()`` / ``model_dump_json()``.


class PuntoPrecio(BaseModel):
    """Un periodo de la serie: el precio que rige desde ``inicio`` durante ``duracion``.

    Ejemplo: ``inicio=2026-11-26 23:00 UTC``, ``duracion=15 min``, ``valor=235.43``
    es el precio del cuarto de hora 00:00-00:15 peninsular del 27/11.

    Atributos:
        inicio: instante en que empieza el periodo, siempre en UTC. Se guarda en
            UTC para que los días de cambio de hora no tengan instantes repetidos.
        duracion: lo que dura el periodo: 15 minutos o 1 hora, según la fecha.
        valor: el precio del periodo, en la unidad de la serie (€/MWh). Puede ser
            negativo en horas de mucha generación solar.
    """

    # ``frozen=True`` hace el objeto inmutable: una vez creado no se puede
    # cambiar ningún campo. Evita que una estrategia altere los precios por error.
    model_config = ConfigDict(frozen=True)

    inicio: datetime
    duracion: timedelta
    valor: float


class SeriePrecios(BaseModel):
    """Una serie de precios completa y normalizada, lista para usar en el simulador.

    Atributos:
        id: identificador de la serie en REE (``"600"`` para el spot).
        titulo: nombre legible que da REE, por ejemplo ``"Precio mercado spot"``.
        unidad: unidad de los valores. Todas las series de este widget son precios.
        actualizado: cuándo actualizó REE la serie por última vez, en UTC.
        puntos: los periodos ordenados por ``inicio``, sin duplicados.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    titulo: str
    unidad: str = "EUR/MWh"
    actualizado: datetime
    # Tupla y no lista para que también sea inmutable (una lista se podría
    # modificar con ``append`` aunque el modelo esté congelado).
    puntos: tuple[PuntoPrecio, ...]


# --- Esquema de la respuesta en bruto -----------------------------------------
# Estas clases describen el JSON tal como lo envía REE, con sus nombres en inglés.
# Sirven para validarlo: si REE cambia el formato, pydantic falla aquí, con un
# error claro, en vez de dejar pasar datos corruptos al simulador.
#
# Solo se declaran los campos que se usan; pydantic ignora el resto, así que un
# campo nuevo de REE no rompe la ingesta, pero uno que falte o cambie de tipo sí.
# El guion bajo inicial indica que son internas del módulo: nadie de fuera
# debería usarlas.
#
# Forma del JSON (resumida) y la clase que valida cada nivel:
#
#   {                                            _RespuestaCruda
#     "data": {...},                             (ignorado)
#     "included": [                              list[_SerieCruda]
#       {"id": "600",
#        "attributes": {                         _AtributosCrudos
#          "title": "Precio mercado spot",
#          "last-update": "2026-11-26T14:51:09.000+01:00",
#          "values": [                           list[_ValorCrudo]
#            {"value": 235.43, "datetime": "2026-11-27T00:00:00.000+01:00"}, ...
#          ]}},
#       {"id": "1001", ...}
#     ]
#   }


class _ValorCrudo(BaseModel):
    """Un elemento de ``values``: un precio y el instante local en que empieza.

    Pydantic convierte el texto de ``datetime`` en un objeto ``datetime`` que
    conserva su desfase horario (``+01:00`` o ``+02:00``). El campo
    ``percentage`` de REE se ignora: es solo para sus gráficos.
    """

    value: float
    datetime: datetime


class _AtributosCrudos(BaseModel):
    """El bloque ``attributes`` de una serie: su título, su fecha de actualización y sus valores."""

    title: str
    # En el JSON se llama ``last-update``, con guion, que no es un nombre válido
    # en Python. ``alias`` le dice a pydantic qué clave leer para este campo.
    last_update: datetime = Field(alias="last-update")
    values: list[_ValorCrudo]


class _SerieCruda(BaseModel):
    """Un elemento de ``included``: una serie completa (la 600, la 1001…)."""

    id: str
    attributes: _AtributosCrudos


class _RespuestaCruda(BaseModel):
    """La respuesta entera. Solo interesa ``included``, la lista de series."""

    included: list[_SerieCruda]


# --- Cliente ----------------------------------------------------------------


class ClienteREData:
    """Cliente síncrono de REData: descarga series de precios y las normaliza.

    Por dentro usa un ``httpx.Client``, que mantiene abiertas las conexiones
    entre peticiones. Por eso conviene cerrarlo al terminar. La forma más cómoda
    es usarlo como gestor de contexto, que lo cierra solo::

        with ClienteREData() as cliente:
            serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    Si se le pasa un ``httpx.Client`` ya creado, lo usa tal cual y no lo cierra:
    quien lo creó es quien debe cerrarlo. Es útil en tests (para simular la API)
    o para compartir conexiones entre varios clientes.
    """

    def __init__(self, http: httpx.Client | None = None, timeout: float = 30.0) -> None:
        """Prepara el cliente HTTP.

        Args:
            http: cliente HTTP externo. Si es ``None``, se crea uno propio
                apuntando a ``URL_BASE``.
            timeout: segundos máximos de espera por petición. Solo se aplica al
                cliente propio; uno externo trae su propia configuración.
        """
        # Recuerda si el cliente HTTP es nuestro, para saber si nos toca cerrarlo.
        self._propio = http is None
        self._http = http or httpx.Client(
            base_url=URL_BASE,
            timeout=timeout,
            # Reintenta solo los fallos de conexión. Los 5xx no se reintentan:
            # REE devuelve 502 también cuando el dato aún no existe.
            transport=httpx.HTTPTransport(retries=2),
        )

    def __enter__(self) -> Self:
        """Se ejecuta al entrar en un bloque ``with``; devuelve el propio cliente."""
        return self

    def __exit__(
        self,
        tipo: type[BaseException] | None,
        error: BaseException | None,
        traza: TracebackType | None,
    ) -> None:
        """Se ejecuta al salir del bloque ``with``, incluso si hubo una excepción.

        Python le pasa los datos de la excepción (o ``None`` si no la hubo). No
        se usan: solo se cierra el cliente y la excepción, si existe, sigue su
        curso porque el método devuelve ``None``.
        """
        self.cerrar()

    def cerrar(self) -> None:
        """Cierra las conexiones HTTP, pero solo si el cliente HTTP es nuestro."""
        if self._propio:
            self._http.close()

    def precios(self, inicio: date, fin: date, serie: str = SERIE_PRECIO_SPOT) -> SeriePrecios:
        """Descarga la serie ``serie`` entre los días ``inicio`` y ``fin``, ambos incluidos.

        Los días son días peninsulares. Los rangos de más de 31 días se piden en
        varios tramos y se devuelven unidos en una sola serie.

        Args:
            inicio: primer día que se quiere.
            fin: último día que se quiere (incluido).
            serie: id de la serie dentro de la respuesta; por defecto, el spot.

        Returns:
            La serie normalizada, con los puntos en UTC y ordenados.

        Raises:
            ValueError: si ``fin`` es anterior a ``inicio``.
            ErrorREData: si la API falla, cambia de formato o no trae la serie.
        """
        # Se comprueba antes de llamar a la API: es un error de quien llama, no de REE.
        if fin < inicio:
            raise ValueError(f"fin ({fin}) es anterior a inicio ({inicio})")

        brutos = [self.descargar(desde, hasta) for desde, hasta in tramos(inicio, fin)]
        return serie_desde_brutos(brutos, serie)

    def descargar(self, desde: date, hasta: date) -> bytes:
        """Hace una sola petición a REE para un tramo de como mucho 31 días.

        Devuelve el cuerpo de la respuesta tal como llegó, sin validarlo, para
        poder guardarlo como copia en bruto. Para convertirlo en una serie, usa
        ``serie_desde_brutos``.

        Raises:
            ValueError: si el tramo está al revés o pasa de 31 días.
            ErrorREData: si la API responde con un código de error.
        """
        if hasta < desde:
            raise ValueError(f"hasta ({hasta}) es anterior a desde ({desde})")
        dias = (hasta - desde).days + 1
        if dias > DIAS_MAXIMOS_POR_PETICION:
            raise ValueError(
                f"Un tramo admite como mucho {DIAS_MAXIMOS_POR_PETICION} días y este tiene {dias}"
            )

        parametros = {
            # Desde las 00:00 del primer día hasta las 23:59 del último, en hora
            # peninsular: así entran todos los periodos de esos días.
            "start_date": f"{desde:%Y-%m-%d}T00:00",
            "end_date": f"{hasta:%Y-%m-%d}T23:59",
            # Obligatorio para este widget. No cambia la granularidad de la
            # serie 600, que REE decide según la fecha.
            "time_trunc": "hour",
        }
        respuesta = self._http.get(RUTA_PRECIOS_TIEMPO_REAL, params=parametros)
        # ``is_error`` es verdadero para cualquier código 4xx o 5xx.
        if respuesta.is_error:
            raise ErrorREData(_detalle_error(respuesta), status=respuesta.status_code)
        return respuesta.content


# --- Funciones auxiliares ---------------------------------------------------
# Funciones puras: no hacen peticiones ni dependen del cliente, solo transforman
# datos. Por eso son fáciles de probar por separado.


def serie_desde_brutos(brutos: Iterable[bytes], serie: str = SERIE_PRECIO_SPOT) -> SeriePrecios:
    """Convierte una o varias respuestas en bruto en una sola serie normalizada.

    Es lo que hace ``precios`` tras descargar, y sirve también para reprocesar
    los brutos guardados en disco sin volver a llamar a la API.

    Args:
        brutos: el cuerpo de cada respuesta, tal como lo devuelve ``descargar``.
        serie: id de la serie que se extrae de cada respuesta.

    Raises:
        ErrorREData: si un bruto no tiene el formato esperado, no trae la serie
            o entre todos suman menos de dos puntos.
    """
    crudos = [_extraer(_validar(bruto), serie) for bruto in brutos]
    return _normalizar(serie, crudos)


def _validar(bruto: bytes) -> _RespuestaCruda:
    """Lee el JSON y lo valida contra el esquema en un solo paso."""
    try:
        return _RespuestaCruda.model_validate_json(bruto)
    except ValidationError as error:
        # ``from error`` conserva el error original de pydantic en la traza,
        # que dice exactamente qué campo falló.
        raise ErrorREData(f"Formato de respuesta inesperado: {error}") from error


def _extraer(respuesta: _RespuestaCruda, serie: str) -> _SerieCruda:
    """Elige la serie pedida entre todas las que trae la respuesta del widget."""
    # ``next`` devuelve la primera serie con ese id, o ``None`` si no hay ninguna.
    encontrada = next((s for s in respuesta.included if s.id == serie), None)
    if encontrada is None:
        # El mensaje lista los ids que sí vinieron, para ver qué ha cambiado.
        ids = ", ".join(s.id for s in respuesta.included) or "ninguna"
        raise ErrorREData(f"La respuesta no trae la serie {serie} (trae: {ids})")
    return encontrada


def tramos(inicio: date, fin: date) -> list[tuple[date, date]]:
    """Parte [inicio, fin] en tramos consecutivos de como mucho 31 días.

    Ejemplo: del 1 de enero al 10 de febrero salen dos tramos,
    ``(1 ene, 31 ene)`` y ``(1 feb, 10 feb)``. Un solo día da un único tramo.
    """
    tramos = []
    desde = inicio
    while desde <= fin:
        # El tramo acaba 30 días después de empezar (31 días contando ambos
        # extremos), o en ``fin`` si llega antes.
        hasta = min(desde + timedelta(days=DIAS_MAXIMOS_POR_PETICION - 1), fin)
        tramos.append((desde, hasta))
        # El siguiente tramo empieza el día después, sin solaparse ni dejar huecos.
        desde = hasta + timedelta(days=1)
    return tramos


def _detalle_error(respuesta: httpx.Response) -> str:
    """Construye un mensaje legible a partir de una respuesta de error de REE.

    REE suele mandar ``{"errors": [{"detail": "..."}]}``; se unen todos los
    ``detail`` (o el ``title`` si falta). Si el cuerpo no es ese JSON, por
    ejemplo una página de error de un proxy, se usan sus primeros 200
    caracteres para no llenar el log.
    """
    prefijo = f"REData respondió {respuesta.status_code}"
    try:
        errores = respuesta.json()["errors"]
        detalles = "; ".join(e.get("detail") or e.get("title", "") for e in errores)
    # Cualquiera de estos errores significa que el cuerpo no tiene la forma esperada:
    # ValueError (no es JSON), KeyError (no hay "errors"), TypeError/AttributeError
    # ("errors" o sus elementos no son lo que parecen).
    except (ValueError, KeyError, TypeError, AttributeError):
        detalles = respuesta.text[:200]
    return f"{prefijo}: {detalles}" if detalles else prefijo


def _normalizar(serie: str, crudos: list[_SerieCruda]) -> SeriePrecios:
    """Une los trozos de la serie, pasa los instantes a UTC y deduce la duración de cada punto.

    Args:
        serie: id de la serie, que se copia al resultado.
        crudos: la serie tal como llegó en cada tramo, en orden.

    Raises:
        ErrorREData: si hay menos de dos puntos, porque entonces no se puede
            saber si los datos son horarios o cuartohorarios.
    """
    # Un diccionario {instante UTC: precio}. Al ser las claves únicas, si dos
    # tramos trajeran el mismo instante quedaría uno solo, sin duplicados.
    # ``astimezone(UTC)`` convierte, por ejemplo, 00:00+01:00 en 23:00 UTC.
    por_inicio = {
        valor.datetime.astimezone(UTC): valor.value
        for cruda in crudos
        for valor in cruda.attributes.values
    }
    # Ordenar en UTC es ordenar en el tiempo real, también en los cambios de hora.
    inicios = sorted(por_inicio)
    if len(inicios) < 2:
        raise ErrorREData(
            f"La serie {serie} trae {len(inicios)} puntos: no se puede deducir su granularidad"
        )

    # ``zip`` empareja cada instante con su duración; ``strict=True`` lanza un
    # error si las dos listas no tuvieran la misma longitud.
    puntos = tuple(
        PuntoPrecio(inicio=t, duracion=d, valor=por_inicio[t])
        for t, d in zip(inicios, _duraciones(inicios), strict=True)
    )
    return SeriePrecios(
        id=serie,
        # El título es el mismo en todos los tramos; se toma el del primero.
        titulo=crudos[0].attributes.title,
        # La fecha de actualización más reciente entre todos los tramos.
        actualizado=max(c.attributes.last_update for c in crudos).astimezone(UTC),
        puntos=puntos,
    )


def _duraciones(inicios: list[datetime]) -> list[timedelta]:
    """Duración de cada punto: la menor de sus distancias al punto anterior y al siguiente.

    Tomar la menor hace que un hueco en los datos no alargue el periodo que lo
    precede, y que el cambio de datos horarios a cuartohorarios quede bien en la
    frontera. Requiere al menos dos puntos.

    Ejemplo con cuartos de hora y el de las 10:15 perdido::

        inicios:      10:00   10:30   10:45
        anterior:     15 min  30 min  15 min   (el primero copia el de su derecha)
        siguiente:    30 min  15 min  15 min   (el último copia el de su izquierda)
        duración:     15 min  15 min  15 min   (la menor de las dos)

    Si se usara solo la distancia al siguiente, el punto de las 10:00 duraría
    30 minutos y ocuparía el hueco con un precio que no es el suyo.
    """
    # Distancia entre cada par de puntos consecutivos: n puntos dan n - 1 saltos.
    # ``strict=False`` porque ``inicios[1:]`` tiene a propósito un elemento menos.
    saltos = [b - a for a, b in zip(inicios, inicios[1:], strict=False)]
    # Salto hacia el punto anterior. El primer punto no tiene anterior, así que
    # se le asigna el mismo salto que tiene hacia el siguiente.
    anteriores = [saltos[0], *saltos]
    # Salto hacia el punto siguiente. El último no tiene siguiente, así que se le
    # asigna el mismo salto que tiene desde el anterior.
    siguientes = [*saltos, saltos[-1]]
    return [min(a, s) for a, s in zip(anteriores, siguientes, strict=True)]
