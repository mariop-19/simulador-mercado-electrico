"""Cliente de ESIOS (api.esios.ree.es) para los indicadores de precio del mercado.

ESIOS es el sistema de información del operador del sistema: en vez de un puñado
de widgets ya montados, publica un catálogo de indicadores y cada uno se pide por
su número. El indicador ``600`` es el precio del mercado diario (spot) y el
``1001`` el PVPC, los mismos datos que trae el widget de REData, pero por otro
camino y con más metadatos. Pedir los dos y compararlos es la forma más barata de
comprobar que la ingesta no se inventa nada.

Dos diferencias con REData que marcan el diseño de este módulo:

- **Hace falta un token.** Va en la cabecera ``x-api-key`` y se lee de
  ``ESIOS_TOKEN`` (ver ``simulador.config``). Nunca se pasa por la línea de
  comandos ni se escribe en un log: la configuración lo guarda en un
  ``SecretStr`` justo para eso.
- **Una petición trae una serie y varias zonas**, al contrario que REData, donde
  una petición trae varias series de una sola zona. El indicador 600 publica el
  precio de España, Portugal y Francia en la misma respuesta, así que un bruto
  guardado se puede reprocesar para cualquiera de las tres (y la diferencia entre
  España y Portugal es el desacoplamiento del MIBEL).

Comportamientos de la API, comprobados contra la API real el 4 de diciembre de
2026 con el indicador 600 (antes de eso este bloque eran suposiciones; lo que se
midió cambió tres de ellas):

- **El token no hizo falta para leer.** ``/indicators`` y ``/indicators/600``
  devolvieron lo mismo con un token válido, con uno inventado y sin cabecera
  ninguna. Se manda igualmente porque es lo que pide REE y porque los límites de
  uso se cuentan por token, pero no esperes un 401 si falta. Sí apareció un 403
  suelto en medio de una ráfaga de peticiones de varios MB, y al repetirlas
  despacio volvieron todas a 200: eso apunta a un límite de uso, no al token.
  Por eso un 403 no se explica solo como "revisa el token".
- **El indicador 600 publica seis zonas**, no tres: Portugal (geo_id 1), Francia
  (2), España (3), Alemania (8826), Bélgica (8827) y Países Bajos (8828). No
  todas tienen todos los días: en noviembre de 2026, Alemania le faltaba uno y
  Países Bajos dos. Por eso el día se valida zona a zona.
- **Las respuestas grandes no vienen por HTTP.** Pasados unos 4 MB, ESIOS
  responde ``307`` con un enlace firmado a un fichero en S3 y el cuerpo vacío.
  Medido: 30 días son 4,14 MB y responde 200; 31 días son 4,28 MB y redirige.
  Este cliente **no sigue la redirección**, porque mandaría la cabecera del
  token a un servidor de Amazon, y parte el rango en tramos para no llegar ahí.
- **Un día que aún no está publicado devuelve 200 con ``values: []``**, no un
  error. Eso no es un fallo de la API, así que tiene su propia excepción
  (``SinDatosESIOS``) y la ingesta lo trata como "incompleto, se vuelve a pedir".
- **``magnitud`` trae la unidad** (``"Precio €/MWh"``) y ``tiempo`` la
  granularidad (``"Quince minutos"``). La unidad se saca de ahí en vez de
  suponerla, y si no cuadra con la que pide quien llama, el cliente falla.
- **La granularidad cambia con la fecha, como en REData**: horas hasta el 31 de
  diciembre de 2024; cuartos de hora desde el 1 de enero de 2025, pero hasta el
  30 de septiembre son **horas repetidas cuatro veces**, porque el mercado aún
  casaba por horas; y cuartos de hora de verdad desde el 1 de octubre de 2025.
  Comprobado contra OMIE el 8 de diciembre de 2026. Se guardan tal cual llegan;
  ``dominio.precios`` los agrupa en horas al leerlos (ADR-0002).
- Cada valor trae también ``tz_time``, que es ``datetime_utc`` repetido con
  milisegundos. Se ignora.
- ``datetime_utc`` llega con ``Z``. Se comprueba igualmente contra ``datetime``,
  que trae el desfase peninsular: un desajuste de una hora es el error más fácil
  de cometer y el más difícil de ver.
- Los errores llegan como ``{"status": 404, "message": "Not Found"}``, no con la
  lista ``errors`` de REData.
- El catálogo tenía 2085 indicadores. Los números no se adivinan: están en
  ``/indicators`` y se buscan por nombre con ``ClienteESIOS.indicadores()``.
- Y lo que importa: para el 3 de diciembre de 2026, el precio español del
  indicador 600 coincide **punto por punto** con la serie 600 del widget de
  REData, con los mismos 96 instantes y la misma hora de actualización.

Decisiones propias que no son de la API:

- **No se manda ``time_trunc`` ni ``time_agg``.** Sin ellos no hay agregación y
  llega la granularidad nativa del indicador. Mandarlos sería peor: ``time_agg``
  agrega sumando, y **la suma de precios no significa nada**.
- **``locale=es``**, porque la zona se elige por el nombre que da ``geo_name``.
- **Las fechas se mandan con su desfase** (``2026-11-27T00:00:00+01:00``) en vez
  de sueltas, para no depender de cómo las interprete REE.

Recorrido de una llamada a ``ClienteESIOS.precios``::

    precios(inicio, fin, indicador, zona)
      ├─ tramos()                parte el rango en trozos de ≤ 31 días
      ├─ descargar()             una petición HTTP por trozo; devuelve el JSON en bruto
      └─ serie_desde_brutos()    valida cada bruto con los modelos _…Crudo y llama a
           ├─ _puntos_de_zona()  se queda con los valores de una zona
           └─ _normalizar()      une los trozos, pasa a UTC y calcula duraciones
                → SerieIndicador con sus PuntoPrecio

Igual que en REData, ``descargar`` y ``serie_desde_brutos`` son públicas por
separado para poder guardar el bruto antes de normalizarlo y reprocesarlo más
tarde sin volver a llamar a la API.
"""

# Como en el cliente de REData: las anotaciones de tipo se guardan como texto y
# no se evalúan al cargar el módulo, así un campo puede llamarse ``datetime``
# sin chocar con el tipo ``datetime`` (ver ``_ValorCrudo``).
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time
from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from simulador.dominio.canonico import HORA_PENINSULAR
from simulador.ingesta.comun import PuntoPrecio, duraciones, tramos

# Dirección de la API. A diferencia de REData, el idioma no va en la URL sino en
# el parámetro ``locale``.
URL_BASE = "https://api.esios.ree.es"
# Ruta del catálogo de indicadores, para buscar el número de uno por su nombre.
RUTA_INDICADORES = "/indicators"

# Cabecera en la que viaja el token y tipo de contenido que se acepta. El
# ``vnd.esios-api-v1+json`` fija la versión de la API: si REE publica una v2, la
# respuesta seguirá teniendo la forma que este cliente entiende.
CABECERA_TOKEN = "x-api-key"
TIPO_ACEPTADO = "application/json; application/vnd.esios-api-v1+json"

# Cómo se identifica esta fuente en el modelo canónico y en el almacén local.
FUENTE = "esios"

# Indicadores que usa el simulador. El catálogo tiene cientos más (previsiones de
# demanda y de renovables, precios de los mercados de ajuste, intradiarios…);
# para encontrar el número de uno, pide ``RUTA_INDICADORES`` y busca por nombre.
INDICADOR_PRECIO_SPOT = "600"  # Precio del mercado diario (spot), €/MWh
INDICADOR_PVPC = "1001"  # Precio voluntario para el pequeño consumidor, €/MWh

# Zonas, con el código que se guarda en la columna ``zona`` del modelo canónico y
# el nombre con el que la API las devuelve en ``geo_name`` cuando ``locale=es``.
# Se eligen por nombre y no por ``geo_ids`` a propósito: el nombre se lee en la
# respuesta y se puede comprobar. Además, así un solo bruto sirve para las seis.
# Los ``geo_id`` que les corresponden, por si algún día hacen falta: Portugal 1,
# Francia 2, España 3, Alemania 8826, Bélgica 8827, Países Bajos 8828.
GEO_POR_ZONA = {
    "ES": "España",
    "PT": "Portugal",
    "FR": "Francia",
    "DE": "Alemania",
    "BE": "Bélgica",
    "NL": "Países Bajos",
}
ZONA_ESPANA = "ES"

# Días por petición. El límite real no es de días sino de tamaño: pasados unos
# 4 MB, ESIOS deja de responder por HTTP y redirige a un fichero en S3 (30 días
# de las seis zonas en cuartos de hora son 4,14 MB y aún responde; 31 ya no).
# Se parte por la mitad de ese tope para que siga sobrando sitio si REE añade
# otra zona o publica con más detalle.
DIAS_MAXIMOS_POR_PETICION = 15

# Unidad por defecto de los indicadores de precio. Solo se usa cuando la
# respuesta no dice la suya: ESIOS la publica dentro de ``magnitud``.
UNIDAD_PRECIO = "EUR/MWh"


def conjunto_bruto(indicador: str) -> str:
    """Nombre de la carpeta de brutos de un indicador: ``indicador-600``.

    Cada indicador va en su carpeta porque cada petición trae uno solo; si
    compartieran carpeta, dos indicadores del mismo rango tendrían el mismo
    nombre de fichero.
    """
    return f"indicador-{indicador}"


class ErrorESIOS(Exception):
    """Error propio del cliente: la API falló o respondió algo que no entendemos.

    Cubre los mismos casos que ``ErrorREData``, más uno propio de ESIOS:

    - La API respondió con un código de error HTTP (un 401 o un 403 suelen ser el
      token: que falte, que esté mal copiado o que haya caducado).
    - La respuesta llegó, pero su JSON no tiene la forma esperada.
    - La respuesta no trae la zona pedida, o trae menos de dos puntos.
    - Los dos instantes de un valor (``datetime`` y ``datetime_utc``) no cuadran.
    - El rango pedido era tan grande que REE lo desvió a un fichero en S3.
    - La unidad que pide quien llama no es la que dice el propio indicador.

    Atributos:
        status: código HTTP de la respuesta, o ``None`` si el error no viene de
            un código HTTP.
    """

    def __init__(self, mensaje: str, status: int | None = None) -> None:
        super().__init__(mensaje)
        self.status = status


class SinDatosESIOS(ErrorESIOS):
    """La API respondió bien, pero el indicador no tiene ningún valor en ese rango.

    Es lo que pasa al pedir un día que REE todavía no ha publicado: responde 200
    con ``values: []``. No es un fallo de nadie, así que tiene su propia
    excepción para que la ingesta lo cuente como "incompleto, se vuelve a pedir"
    y no como error (que haría que el comando terminara con código 1).
    """


# --- Modelo de salida -------------------------------------------------------
# Lo que el cliente devuelve: una serie de una zona, con los ``PuntoPrecio`` de
# ``comun``, los mismos que usa el cliente de REData.


class SerieIndicador(BaseModel):
    """Un indicador de ESIOS, de una sola zona, normalizado y listo para el simulador.

    Atributos:
        id: número del indicador en ESIOS (``"600"`` para el spot).
        titulo: nombre que le da ESIOS, por ejemplo ``"Precio mercado SPOT Diario"``.
        zona: código de la zona de estos puntos (``"ES"``, ``"PT"``, ``"FR"``…).
        unidad: unidad de los valores, sacada de ``magnitud``.
        magnitud: qué mide el indicador, tal cual lo dice ESIOS
            (``"Precio €/MWh"``), o ``None`` si no lo dice.
        tiempo: granularidad que declara ESIOS (``"Quince minutos"``), o
            ``None``. Es informativa: la duración de cada punto se deduce de los
            instantes, que es lo que de verdad hay en los datos.
        actualizado: cuándo actualizó REE los valores, en UTC, o ``None`` si la
            respuesta no lo dice.
        puntos: los periodos ordenados por ``inicio``, sin duplicados.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    titulo: str
    zona: str
    unidad: str = UNIDAD_PRECIO
    magnitud: str | None = None
    tiempo: str | None = None
    actualizado: datetime | None
    puntos: tuple[PuntoPrecio, ...]


# --- Esquema de la respuesta en bruto -----------------------------------------
# El JSON tal como lo envía ESIOS. Solo se declaran los campos que se usan;
# pydantic ignora el resto, así que un campo nuevo no rompe la ingesta, pero uno
# que falte o cambie de tipo sí.
#
# Forma del JSON (resumida) y la clase que valida cada nivel:
#
#   {                                            _RespuestaCruda
#     "indicator": {                             _IndicadorCrudo
#       "id": 600,
#       "name": "Precio mercado SPOT Diario",
#       "short_name": "SPOT Diario",
#       "magnitud": [{"name": "Precio €/MWh", "id": 23}],   list[_EtiquetaCruda]
#       "tiempo": [{"name": "Quince minutos", "id": 218}],   list[_EtiquetaCruda]
#       "values_updated_at": "2026-11-26T14:51:09.000+01:00",
#       "values": [                              list[_ValorCrudo]
#         {"value": 235.43,
#          "datetime": "2026-11-27T00:00:00.000+01:00",
#          "datetime_utc": "2026-11-26T23:00:00Z",
#          "tz_time": "2026-11-26T23:00:00.000Z",   (ignorado: es el anterior)
#          "geo_id": 3, "geo_name": "España"}, ...
#       ]}}


class _ValorCrudo(BaseModel):
    """Un elemento de ``values``: un valor, sus dos instantes y su zona.

    ``geo_id`` y ``geo_name`` son opcionales porque hay indicadores que no están
    repartidos por zonas (una previsión de demanda peninsular, por ejemplo).
    """

    value: float
    datetime: datetime
    datetime_utc: datetime
    geo_id: int | None = None
    geo_name: str | None = None


class _EtiquetaCruda(BaseModel):
    """Un elemento de ``magnitud`` o de ``tiempo``: solo interesa su nombre."""

    name: str


class _IndicadorCrudo(BaseModel):
    """El bloque ``indicator``: el número, el nombre, los metadatos y los valores."""

    # En ESIOS el id es un número, al contrario que en REData, donde es texto.
    id: int
    name: str
    # Listas en la API real, ``null`` en los ejemplos de su documentación.
    magnitud: list[_EtiquetaCruda] | None = None
    tiempo: list[_EtiquetaCruda] | None = None
    values_updated_at: datetime | None = None
    values: list[_ValorCrudo]


class _RespuestaCruda(BaseModel):
    """La respuesta entera: un solo indicador."""

    indicator: _IndicadorCrudo


# --- Cliente ----------------------------------------------------------------


class ClienteESIOS:
    """Cliente síncrono de ESIOS: descarga indicadores y los normaliza.

    Como el de REData, conviene usarlo como gestor de contexto para que cierre
    las conexiones al terminar::

        with ClienteESIOS(token=ajustes.esios_token.get_secret_value()) as cliente:
            serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    Las cabeceras (el token y el ``Accept``) se mandan en cada petición y no al
    crear el cliente HTTP, para que también viajen cuando se le pasa un cliente
    de fuera, como hacen los tests.
    """

    def __init__(self, token: str, http: httpx.Client | None = None, timeout: float = 30.0) -> None:
        """Prepara el cliente HTTP.

        Args:
            token: token personal de ESIOS. Se pide en
                https://www.esios.ree.es/es/token o a consultasios@ree.es.
            http: cliente HTTP externo. Si es ``None``, se crea uno propio
                apuntando a ``URL_BASE``. Uno externo no se cierra: quien lo
                creó es quien debe cerrarlo.
            timeout: segundos máximos de espera por petición. Solo se aplica al
                cliente propio.

        Raises:
            ValueError: si el token está vacío o tiene caracteres que no caben en
                una cabecera. Es un error de configuración, y conviene verlo
                antes de gastar una petición en un 401.
        """
        # Un salto de línea al final es lo típico al pegarlo o guardarlo.
        token = token.strip()
        if not token:
            raise ValueError("Falta el token de ESIOS: pon ESIOS_TOKEN en .env (mira .env.example)")
        # Si se dejara pasar, httpx fallaría con un mensaje que copia la cabecera
        # entera, y el token acabaría en el log. El de aquí no lo enseña.
        if not (token.isascii() and token.isprintable()):
            raise ValueError("El token de ESIOS tiene caracteres no válidos: vuelve a copiarlo")
        # El token se guarda para mandarlo en cada petición. No se escribe en
        # ningún log ni se mete en la URL, que suele acabar en los registros del
        # servidor y en el historial del terminal.
        self._cabeceras = {CABECERA_TOKEN: token, "Accept": TIPO_ACEPTADO}
        self._propio = http is None
        self._http = http or httpx.Client(
            base_url=URL_BASE,
            timeout=timeout,
            # Igual que en REData: se reintentan los fallos de conexión, no los
            # 5xx, que pueden significar "ese dato todavía no existe".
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
        """Se ejecuta al salir del bloque ``with``, incluso si hubo una excepción."""
        self.cerrar()

    def cerrar(self) -> None:
        """Cierra las conexiones HTTP, pero solo si el cliente HTTP es nuestro."""
        if self._propio:
            self._http.close()

    def precios(
        self,
        inicio: date,
        fin: date,
        indicador: str = INDICADOR_PRECIO_SPOT,
        zona: str = ZONA_ESPANA,
        unidad: str | None = None,
    ) -> SerieIndicador:
        """Descarga un indicador entre los días ``inicio`` y ``fin``, ambos incluidos.

        Los días son días peninsulares. Los rangos largos se piden en varios
        tramos y se devuelven unidos en una sola serie.

        Args:
            inicio: primer día que se quiere.
            fin: último día que se quiere (incluido).
            indicador: número del indicador; por defecto, el precio spot.
            zona: código de zona que se extrae de la respuesta.
            unidad: unidad que se quiere en el resultado. Por defecto se usa la
                que declare el indicador en ``magnitud``; si se indica una y el
                indicador mide otra cosa, el cliente falla en vez de guardar
                valores con una etiqueta que no les corresponde.

        Returns:
            La serie normalizada, con los puntos en UTC y ordenados.

        Raises:
            ValueError: si ``fin`` es anterior a ``inicio`` o la zona no se conoce.
            ErrorESIOS: si la API falla, cambia de formato, no trae la zona o
                mide otra unidad.
            SinDatosESIOS: si el indicador no tiene valores en ese rango, por
                ejemplo porque REE aún no ha publicado el día.
        """
        if fin < inicio:
            raise ValueError(f"fin ({fin}) es anterior a inicio ({inicio})")
        # Se comprueba antes de gastar las peticiones, no después de descargar.
        _geo_de_zona(zona)

        brutos = [
            self.descargar(indicador, desde, hasta)
            for desde, hasta in tramos(inicio, fin, DIAS_MAXIMOS_POR_PETICION)
        ]
        return serie_desde_brutos(brutos, zona, unidad)

    def descargar(self, indicador: str, desde: date, hasta: date) -> bytes:
        """Hace una sola petición a ESIOS para un indicador y un tramo de días.

        Devuelve el cuerpo de la respuesta tal como llegó, sin validarlo, para
        poder guardarlo como copia en bruto. Para convertirlo en una serie, usa
        ``serie_desde_brutos``.

        Raises:
            ValueError: si el tramo está al revés o pasa de ``DIAS_MAXIMOS_POR_PETICION``.
            ErrorESIOS: si no se puede conectar o la API responde con un código de error.
        """
        if hasta < desde:
            raise ValueError(f"hasta ({hasta}) es anterior a desde ({desde})")
        dias = (hasta - desde).days + 1
        if dias > DIAS_MAXIMOS_POR_PETICION:
            raise ValueError(
                f"Un tramo admite como mucho {DIAS_MAXIMOS_POR_PETICION} días y este tiene {dias}"
            )

        parametros = {
            # Con el desfase peninsular puesto, para que no haya que suponer en
            # qué zona horaria lee REE estas fechas. Del primer instante del
            # primer día al último del último.
            "start_date": _marca_peninsular(desde, time(0, 0, 0)),
            "end_date": _marca_peninsular(hasta, time(23, 59, 59)),
            # Fija el idioma de los nombres de zona, que es como se eligen.
            "locale": "es",
        }
        respuesta = self._pedir(f"{RUTA_INDICADORES}/{indicador}", parametros)
        if respuesta.is_error:
            raise ErrorESIOS(_detalle_error(respuesta), status=respuesta.status_code)
        # Pasados unos 4 MB, ESIOS no responde con los datos: manda un 307 a un
        # fichero firmado en S3. No se sigue a propósito, porque la cabecera del
        # token acabaría en un servidor de Amazon. Con ``DIAS_MAXIMOS_POR_PETICION``
        # no debería pasar; si pasa, es que hay más datos por día que antes.
        if respuesta.is_redirect:
            raise ErrorESIOS(
                f"ESIOS desvió el tramo {desde} a {hasta} a un fichero en S3 "
                f"(HTTP {respuesta.status_code}): pide menos días de golpe",
                status=respuesta.status_code,
            )
        if not respuesta.content:
            raise ErrorESIOS(
                f"ESIOS respondió {respuesta.status_code} con el cuerpo vacío",
                status=respuesta.status_code,
            )
        return respuesta.content

    def indicadores(self) -> list[tuple[str, str]]:
        """El catálogo entero: pares (número, nombre), para buscar un indicador por su nombre.

        ESIOS tiene cientos de indicadores y sus números no se adivinan. Esto es
        la forma de encontrarlos sin salir del proyecto::

            with ClienteESIOS(token) as cliente:
                for numero, nombre in cliente.indicadores():
                    if "spot" in nombre.lower():
                        print(numero, nombre)

        Raises:
            ErrorESIOS: si la API falla o la respuesta no tiene la forma esperada.
        """
        respuesta = self._pedir(RUTA_INDICADORES, {"locale": "es"})
        if respuesta.is_error:
            raise ErrorESIOS(_detalle_error(respuesta), status=respuesta.status_code)
        try:
            cuerpo = respuesta.json()
            return [(str(i["id"]), i["name"]) for i in cuerpo["indicators"]]
        except (ValueError, KeyError, TypeError) as error:
            raise ErrorESIOS(f"Catálogo con formato inesperado: {error}") from error

    def _pedir(self, ruta: str, parametros: dict[str, str]) -> httpx.Response:
        """Un ``GET`` con el token. Un fallo de conexión sale como ``ErrorESIOS``.

        Así una espera agotada se anota y se vuelve a intentar en la siguiente
        ejecución, como cualquier otro fallo de ESIOS, en vez de cortar la descarga.
        """
        try:
            return self._http.get(ruta, params=parametros, headers=self._cabeceras)
        except httpx.RequestError as error:
            # Solo el tipo, y ``from None``: el mensaje de httpx puede copiar la
            # cabecera del token.
            raise ErrorESIOS(f"No se pudo conectar con ESIOS ({type(error).__name__})") from None


# --- Funciones auxiliares ---------------------------------------------------
# Funciones puras: no hacen peticiones ni dependen del cliente, solo transforman
# datos. Por eso son fáciles de probar por separado.


def serie_desde_brutos(
    brutos: Iterable[bytes], zona: str = ZONA_ESPANA, unidad: str | None = None
) -> SerieIndicador:
    """Convierte una o varias respuestas en bruto en una sola serie normalizada de una zona.

    No hace falta decir qué indicador es: viene dentro de la respuesta. La zona
    sí, porque una respuesta trae varias.

    Args:
        brutos: el cuerpo de cada respuesta, tal como lo devuelve ``descargar``.
        zona: código de la zona que se extrae.
        unidad: unidad que se quiere; por defecto, la que diga el indicador.

    Raises:
        ValueError: si la zona no se conoce.
        ErrorESIOS: si un bruto no tiene el formato esperado, no trae la zona,
            mide otra unidad o entre todos suman un solo punto.
        SinDatosESIOS: si no hay ningún valor en los brutos.
    """
    _geo_de_zona(zona)
    crudos = [_validar(bruto).indicator for bruto in brutos]
    if not crudos:
        raise ErrorESIOS("No hay ninguna respuesta que normalizar")
    return _normalizar(crudos, zona, unidad)


def _validar(bruto: bytes) -> _RespuestaCruda:
    """Lee el JSON y lo valida contra el esquema en un solo paso."""
    if not bruto.strip():
        # Sin esto, pydantic diría "Invalid JSON: EOF while parsing", que no
        # ayuda a entender que simplemente no llegó nada.
        raise ErrorESIOS("La respuesta está vacía: no hay JSON que validar")
    try:
        return _RespuestaCruda.model_validate_json(bruto)
    except ValidationError as error:
        raise ErrorESIOS(f"Formato de respuesta inesperado: {error}") from error


def _geo_de_zona(zona: str) -> str:
    """El ``geo_name`` que corresponde a un código de zona.

    Raises:
        ValueError: si la zona no está en ``GEO_POR_ZONA``. Es un error de quien
            llama, no de la API.
    """
    try:
        return GEO_POR_ZONA[zona]
    except KeyError:
        conocidas = ", ".join(GEO_POR_ZONA)
        raise ValueError(f"Zona desconocida: {zona!r} (se conocen: {conocidas})") from None


def _marca_peninsular(dia: date, hora: time) -> str:
    """Una fecha y una hora peninsulares en ISO 8601 con su desfase: ``2026-11-27T00:00:00+01:00``.

    El desfase lo calcula ``zoneinfo``, así que en verano sale ``+02:00`` y los
    días de cambio de hora salen bien.
    """
    return datetime.combine(dia, hora, tzinfo=HORA_PENINSULAR).isoformat()


def _instante(valor: _ValorCrudo) -> datetime:
    """El instante en que empieza un periodo, en UTC, comprobando los dos campos de la API.

    ``datetime_utc`` ya viene en UTC, pero su texto puede no llevar marca de zona
    horaria; si no la lleva, pydantic lo deja "ingenuo" y hay que ponerle UTC a
    mano. Para no fiarse del nombre del campo, se compara con ``datetime``, que
    sí trae el desfase peninsular: si los dos no señalan el mismo instante, algo
    ha cambiado en la API y es mejor fallar que guardar precios desplazados una
    hora, que es el error más fácil de cometer y el más difícil de ver.

    Raises:
        ErrorESIOS: si los dos campos no cuadran, o si ``datetime`` no trae zona.
    """
    utc = valor.datetime_utc
    utc = utc.replace(tzinfo=UTC) if utc.tzinfo is None else utc.astimezone(UTC)
    local = valor.datetime
    if local.tzinfo is None:
        raise ErrorESIOS(f"El campo datetime ({local.isoformat()}) no trae desfase horario")
    if local.astimezone(UTC) != utc:
        raise ErrorESIOS(
            "datetime y datetime_utc no señalan el mismo instante: "
            f"{local.isoformat()} frente a {valor.datetime_utc.isoformat()}"
        )
    return utc


def _puntos_de_zona(crudo: _IndicadorCrudo, zona: str) -> dict[datetime, float]:
    """Los valores de una zona, como ``{instante UTC: valor}``.

    Un indicador reparte sus valores por zonas (el 600 trae España, Portugal y
    Francia) o no las usa en absoluto (una previsión peninsular). En el segundo
    caso valen todos los valores, sea la zona que sea la que se pida.

    Raises:
        ErrorESIOS: si el indicador tiene zonas pero no la pedida.
    """
    geo = _geo_de_zona(zona)
    if not crudo.values:
        # Respuesta vacía: ni hay zonas que mirar ni es un error de la API. Lo
        # decide ``_normalizar``, que ve todos los tramos juntos.
        return {}
    nombres = {v.geo_name for v in crudo.values if v.geo_name}
    if not nombres:
        # Indicador sin reparto geográfico: todos sus valores son de la zona pedida.
        return {_instante(v): v.value for v in crudo.values}
    if not any(n.strip().casefold() == geo.casefold() for n in nombres):
        # El mensaje lista las zonas que sí vinieron, para ver qué ha cambiado.
        traidas = ", ".join(sorted(nombres))
        raise ErrorESIOS(f"El indicador {crudo.id} no trae la zona {geo} (trae: {traidas})")
    return {
        _instante(v): v.value
        for v in crudo.values
        if v.geo_name and v.geo_name.strip().casefold() == geo.casefold()
    }


def _etiqueta(etiquetas: list[_EtiquetaCruda] | None) -> str | None:
    """El nombre de la primera etiqueta de ``magnitud`` o ``tiempo``, si la hay."""
    return etiquetas[0].name.strip() if etiquetas else None


def _unidad_de_magnitud(magnitud: str | None) -> str | None:
    """La unidad que ESIOS pone al final del nombre de la magnitud.

    ``"Precio €/MWh"`` da ``"EUR/MWh"``; ``"Potencia MW"`` da ``"MW"``. Si el
    nombre es una sola palabra no dice ninguna unidad y devuelve ``None``.

    El ``€`` se cambia por ``EUR`` porque en el modelo canónico la unidad es
    texto que acaba en un Parquet y en una base de datos: mejor ASCII.
    """
    if not magnitud or " " not in magnitud:
        return None
    return magnitud.rsplit(" ", 1)[-1].replace("€", "EUR")


def _normalizar(
    crudos: list[_IndicadorCrudo], zona: str, unidad: str | None = None
) -> SerieIndicador:
    """Une los trozos del indicador, se queda con una zona y deduce la duración de cada punto.

    Raises:
        ErrorESIOS: si queda un solo punto (no se puede deducir la granularidad)
            o si ``unidad`` no es la que mide el indicador.
        SinDatosESIOS: si no queda ningún punto.
    """
    # Un diccionario {instante UTC: valor}. Al ser las claves únicas, si dos
    # tramos trajeran el mismo instante quedaría uno solo, sin duplicados.
    por_inicio: dict[datetime, float] = {}
    for crudo in crudos:
        por_inicio.update(_puntos_de_zona(crudo, zona))

    # Ordenar en UTC es ordenar en el tiempo real, también en los cambios de hora.
    inicios = sorted(por_inicio)
    if not inicios:
        raise SinDatosESIOS(
            f"El indicador {crudos[0].id} no tiene valores en ese rango "
            "(REE aún no lo ha publicado, o no publica esa zona ese día)"
        )
    if len(inicios) == 1:
        raise ErrorESIOS(f"La zona {zona} trae un solo punto: no se puede deducir su granularidad")

    magnitud = _etiqueta(crudos[0].magnitud)
    declarada = _unidad_de_magnitud(magnitud)
    if unidad is None:
        # Lo normal: la unidad sale del dato, no de una suposición.
        unidad = declarada or UNIDAD_PRECIO
    elif declarada and declarada != unidad:
        raise ErrorESIOS(
            f"El indicador {crudos[0].id} mide {magnitud!r}, o sea {declarada}, "
            f"y se ha pedido guardarlo como {unidad}"
        )

    puntos = tuple(
        PuntoPrecio(inicio=t, duracion=d, valor=por_inicio[t])
        for t, d in zip(inicios, duraciones(inicios), strict=True)
    )
    actualizaciones = [c.values_updated_at for c in crudos if c.values_updated_at]
    return SerieIndicador(
        # El número viene como entero y en el modelo canónico la serie es texto.
        id=str(crudos[0].id),
        # El nombre es el mismo en todos los tramos; se toma el del primero.
        titulo=crudos[0].name,
        zona=zona,
        unidad=unidad,
        magnitud=magnitud,
        tiempo=_etiqueta(crudos[0].tiempo),
        # La fecha de actualización más reciente entre todos los tramos.
        actualizado=max(actualizaciones).astimezone(UTC) if actualizaciones else None,
        puntos=puntos,
    )


def _detalle_error(respuesta: httpx.Response) -> str:
    """Construye un mensaje legible a partir de una respuesta de error de ESIOS.

    ESIOS manda ``{"status": 404, "message": "Not Found"}``, comprobado. Se
    prueban también las otras formas habituales (``errors``, ``error``) y, si
    ninguna encaja, se usan los primeros 200 caracteres del cuerpo. Un 401 o un
    403 llevan además una pista de qué mirar.
    """
    prefijo = f"ESIOS respondió {respuesta.status_code}"
    if respuesta.status_code == 401:
        prefijo += " (revisa ESIOS_TOKEN)"
    elif respuesta.status_code == 403:
        # Medido: un 403 llegó en plena ráfaga de peticiones grandes y al
        # repetirlas despacio volvieron a 200. Puede ser el token o el ritmo.
        prefijo += " (el token, o demasiadas peticiones seguidas)"
    detalles = ""
    try:
        cuerpo = respuesta.json()
        if isinstance(cuerpo, dict):
            errores = cuerpo.get("errors")
            if isinstance(errores, list):
                detalles = "; ".join(
                    e.get("detail") or e.get("title", "") if isinstance(e, dict) else str(e)
                    for e in errores
                )
            else:
                detalles = str(cuerpo.get("error") or cuerpo.get("message") or "")
    # El cuerpo no es JSON, o no tiene la forma que se esperaba.
    except (ValueError, AttributeError, TypeError):
        detalles = ""
    if not detalles:
        detalles = respuesta.text[:200]
    return f"{prefijo}: {detalles}" if detalles else prefijo
