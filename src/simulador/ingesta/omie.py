"""Cliente de OMIE (omie.es) para los ficheros de precios marginales del mercado diario.

OMIE es el operador del mercado: es quien casa las ofertas y calcula el precio.
REData y ESIOS republican ese mismo precio, así que OMIE es la fuente original y
sirve de referencia para comprobar que lo que llega por REE no se ha desplazado
ni modificado por el camino (ver ``simulador.ingesta.validacion``).

**OMIE no tiene una API**: publica ficheros en su web, los mismos que se bajan a
mano desde la página de descargas. Este cliente hace lo mismo que un navegador:
pide la página del listado para saber cómo se llama cada fichero y luego los
descarga uno a uno. Sin token ni registro.

El fichero de un día, ``marginalpdbc_AAAAMMDD.V``, es texto plano::

    MARGINALPDBC;
    2026;12;03;1;248.66;248.66;     año; mes; día; periodo; precio PT; precio ES
    2026;12;03;2;242.7;242.7;
    ...
    2026;12;03;96;222.45;222.45;
    *

Comportamientos de la web, comprobados el 7 de diciembre de 2026:

- **No hay instantes, solo números de periodo**, del 1 al N, contados desde las
  00:00 peninsulares. N es 96 en cuartos de hora (desde el 1 de octubre de
  2025), 24 en horas (antes), y 92 o 100 / 23 o 25 los días de cambio de hora.
  Medido: el 29 de marzo de 2026 tiene 92 y el 25 de octubre de 2026, 100.
- **La quinta columna es Portugal y la sexta España.** Comprobado el 3 de
  diciembre de 2026, que tuvo seis periodos con precios distintos: en el 38,
  OMIE da 242,69 y 218,99, y ESIOS da 242,69 para Portugal y 218,99 para España.
- **La terminación ``.V`` es la versión.** Cuando OMIE corrige un día publica la
  versión siguiente y **la anterior desaparece**: en el listado solo está
  ``marginalpdbc_20251030.3``, y pedir el ``.1`` da un 404. Por eso el nombre
  no se construye, se busca en el listado.
- **El listado es una sola página HTML** con todos los ficheros, sin paginar:
  1.443 enlaces, un zip por año hasta 2022 (``marginalpdbc_2022.zip``) y un
  fichero por día desde el 1 de enero de 2023.
- **Los zips anuales llevan dentro los mismos ficheros diarios** (365 en 2022).
- **Un fichero que no existe devuelve 404 con una página HTML**, no un error
  legible. Y el fichero de mañana ya está publicado tras la casación de hoy.
- Las líneas acaban en ``\\r\\n`` y los decimales llevan punto.

Recorrido de una descarga (lo orquesta ``descarga.descargar_omie``)::

    listado()                 una petición: el HTML con todos los nombres
      └─ listado_desde_html() → Listado {día: fichero diario, año: zip}
    descargar(nombre)         una petición por día (o por año, si va en zip)
      └─ extraer_del_zip()    solo si el día está dentro de un zip anual
    serie_desde_bruto()       valida el texto y pasa cada periodo a UTC
      → SerieOMIE con sus PuntoPrecio

Como en REData y ESIOS, descargar y normalizar van por separado para guardar el
bruto antes de tocarlo y poder reprocesarlo sin volver a llamar a la web.
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel, ConfigDict

from simulador.dominio.canonico import duracion_del_dia, limites_del_dia
from simulador.ingesta.comun import PuntoPrecio

URL_BASE = "https://www.omie.es"
RUTA_DESCARGA = "/es/file-download"
RUTA_LISTADO = "/es/file-access-list"

# La carpeta de OMIE con los precios marginales del mercado diario. Es también
# el prefijo de cada fichero y el nombre del conjunto en la carpeta de brutos.
CARPETA = "marginalpdbc"
CONJUNTO = CARPETA

# Los parámetros con los que la propia web de OMIE abre el listado de la
# carpeta. Con ``realdir`` bastaría, pero así la petición es la del navegador.
PARAMETROS_LISTADO = {
    "parents[0]": "/",
    "parents[1]": "Mercado Diario",
    "parents[2]": "1. Precios",
    "dir": "Precios horarios del mercado diario en España",
    "realdir": CARPETA,
}

FUENTE = "omie"
# En el modelo canónico se guarda como la serie 600, que es como llaman REData
# y ESIOS a este mismo precio: así las tres fuentes se comparan sin traducir.
SERIE_PRECIO_SPOT = "600"
UNIDAD_PRECIO = "EUR/MWh"

# Posición del precio de cada zona entre los dos precios de cada línea.
COLUMNA_POR_ZONA = {"PT": 0, "ES": 1}
ZONA_ESPANA = "ES"

# Las únicas granularidades que ha tenido el mercado diario.
DURACIONES_VALIDAS = (timedelta(minutes=15), timedelta(hours=1))

CABECERA = "MARGINALPDBC;"
FIN_DE_FICHERO = "*"

# ``marginalpdbc_20261203.1`` → día y versión; ``marginalpdbc_2022.zip`` → año.
_RE_DIARIO = re.compile(rf"\b{CARPETA}_(\d{{8}})\.(\d+)\b")
_RE_ANUAL = re.compile(rf"\b{CARPETA}_(\d{{4}})\.zip\b")


class ErrorOMIE(Exception):
    """Error propio del cliente: la web falló o mandó algo que no es lo esperado.

    - La web respondió con un código de error HTTP (un 404 si el fichero no existe).
    - Llegó otra cosa en vez del fichero (por ejemplo, una página HTML).
    - El fichero está cortado, tiene líneas mal formadas o periodos que no cuadran.
    - El zip anual no trae el día pedido.

    Atributos:
        status: código HTTP de la respuesta, o ``None`` si el error no viene de
            un código HTTP.
    """

    def __init__(self, mensaje: str, status: int | None = None) -> None:
        super().__init__(mensaje)
        self.status = status


# --- El listado ---------------------------------------------------------------


@dataclass(frozen=True)
class Listado:
    """Los ficheros que publica OMIE: cómo se llama el de cada día y el de cada año.

    Atributos:
        diarios: para cada día, el nombre de su fichero en la última versión.
        anuales: para cada año cerrado, el nombre de su zip.
    """

    diarios: dict[date, str] = field(default_factory=dict)
    anuales: dict[int, str] = field(default_factory=dict)

    @property
    def ultimo_dia(self) -> date | None:
        """El día más reciente publicado, o ``None`` si no hay ninguno suelto."""
        return max(self.diarios, default=None)


def listado_desde_html(html: bytes) -> Listado:
    """Saca del HTML del listado el nombre de cada fichero diario y de cada zip anual.

    No interpreta la estructura de la página: busca los nombres de fichero en el
    texto. Así un cambio de diseño de la web no rompe nada mientras los ficheros
    se sigan llamando igual. Si un día aparece en varias versiones, se queda con
    la mayor.

    Raises:
        ErrorOMIE: si la página no trae ningún fichero, que es lo que pasaría si
            OMIE cambiara la dirección del listado.
    """
    texto = html.decode("utf-8", errors="replace")
    diarios: dict[date, tuple[int, str]] = {}
    for coincidencia in _RE_DIARIO.finditer(texto):
        dia = _fecha_del_nombre(coincidencia.group(1))
        if dia is None:
            continue
        version = int(coincidencia.group(2))
        if dia not in diarios or version > diarios[dia][0]:
            diarios[dia] = (version, coincidencia.group(0))
    anuales = {int(c.group(1)): c.group(0) for c in _RE_ANUAL.finditer(texto)}
    if not diarios and not anuales:
        raise ErrorOMIE(f"El listado de OMIE no trae ningún fichero {CARPETA}")
    return Listado(diarios={d: nombre for d, (_, nombre) in diarios.items()}, anuales=anuales)


def version_del_nombre(nombre: str) -> int:
    """La versión de un fichero diario: el ``3`` de ``marginalpdbc_20251030.3``.

    Raises:
        ValueError: si ``nombre`` no es el de un fichero diario.
    """
    coincidencia = _RE_DIARIO.fullmatch(nombre)
    if coincidencia is None:
        raise ValueError(f"{nombre!r} no es el nombre de un fichero diario de {CARPETA}")
    return int(coincidencia.group(2))


def extraer_del_zip(contenido: bytes, dia: date) -> bytes:
    """El fichero diario de ``dia`` dentro de un zip anual, en su última versión.

    Raises:
        ErrorOMIE: si lo descargado no es un zip o no trae ese día.
    """
    try:
        archivo = zipfile.ZipFile(io.BytesIO(contenido))
    except zipfile.BadZipFile as error:
        raise ErrorOMIE("Lo descargado no es un zip válido") from error
    with archivo:
        candidatos = [
            (int(c.group(2)), nombre)
            for nombre in archivo.namelist()
            if (c := _RE_DIARIO.fullmatch(nombre.rsplit("/", 1)[-1]))
            and c.group(1) == f"{dia:%Y%m%d}"
        ]
        if not candidatos:
            raise ErrorOMIE(f"El zip anual no trae el fichero del {dia}")
        _, nombre = max(candidatos)
        return archivo.read(nombre)


def _fecha_del_nombre(texto: str) -> date | None:
    """``20261203`` → 3 de diciembre de 2026; ``None`` si no es una fecha real."""
    try:
        return date(int(texto[:4]), int(texto[4:6]), int(texto[6:]))
    except ValueError:
        return None


# --- Modelo de salida ---------------------------------------------------------


class SerieOMIE(BaseModel):
    """El precio de un día y una zona, normalizado: periodos en UTC con su duración.

    Atributos:
        dia: el día peninsular que dice el propio fichero.
        zona: ``"ES"`` o ``"PT"``.
        unidad: siempre €/MWh; el fichero no lo dice, pero es lo que publica OMIE.
        puntos: un ``PuntoPrecio`` por periodo, ordenados y sin huecos.
    """

    model_config = ConfigDict(frozen=True)

    dia: date
    zona: str
    unidad: str = UNIDAD_PRECIO
    puntos: tuple[PuntoPrecio, ...]


# --- El cliente HTTP ----------------------------------------------------------


class ClienteOMIE:
    """Cliente síncrono de la web de OMIE: pide el listado y descarga ficheros.

    Como los de REData y ESIOS, conviene usarlo como gestor de contexto::

        with ClienteOMIE() as cliente:
            listado = listado_desde_html(cliente.listado())
            bruto = cliente.descargar(listado.diarios[date(2026, 12, 3)])
            serie = serie_desde_bruto(bruto)

    Sigue las redirecciones: la web de OMIE redirige algunas descargas a sí
    misma. No hay ningún secreto que se pueda escapar al seguirlas (no hay
    token), al contrario que en ESIOS.
    """

    def __init__(self, http: httpx.Client | None = None, timeout: float = 60.0) -> None:
        """Prepara el cliente HTTP.

        Args:
            http: cliente HTTP externo. Si es ``None``, se crea uno propio
                apuntando a ``URL_BASE``. Uno externo no se cierra: quien lo
                creó es quien debe cerrarlo.
            timeout: segundos máximos de espera por petición. El listado pesa
                más de medio MB, de ahí que sea mayor que en REData.
        """
        self._propio = http is None
        self._http = http or httpx.Client(
            base_url=URL_BASE,
            timeout=timeout,
            follow_redirects=True,
            transport=httpx.HTTPTransport(retries=2),
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        tipo: type[BaseException] | None,
        error: BaseException | None,
        traza: TracebackType | None,
    ) -> None:
        self.cerrar()

    def cerrar(self) -> None:
        """Cierra las conexiones HTTP, pero solo si el cliente HTTP es nuestro."""
        if self._propio:
            self._http.close()

    def listado(self) -> bytes:
        """La página HTML con todos los ficheros de la carpeta, tal como llega.

        Raises:
            ErrorOMIE: si la web responde con un código de error.
        """
        respuesta = self._http.get(RUTA_LISTADO, params=PARAMETROS_LISTADO)
        if respuesta.is_error:
            raise ErrorOMIE(
                f"OMIE respondió {respuesta.status_code} al pedir el listado",
                status=respuesta.status_code,
            )
        return respuesta.content

    def descargar(self, nombre: str) -> bytes:
        """Un fichero de la carpeta, diario o zip anual, tal como llega.

        No comprueba el contenido: eso lo hacen ``serie_desde_bruto`` y
        ``extraer_del_zip``, para poder guardar el bruto antes.

        Raises:
            ValueError: si ``nombre`` no es el de un fichero de la carpeta. Evita
                pedir cualquier otra cosa a la web por un error de quien llama.
            ErrorOMIE: si la web responde con un código de error.
        """
        if not (_RE_DIARIO.fullmatch(nombre) or _RE_ANUAL.fullmatch(nombre)):
            raise ValueError(f"{nombre!r} no es un fichero de {CARPETA}")
        respuesta = self._http.get(RUTA_DESCARGA, params={"parents": CARPETA, "filename": nombre})
        if respuesta.is_error:
            # El cuerpo de un 404 es la página de error de la web: no aporta nada.
            raise ErrorOMIE(
                f"OMIE respondió {respuesta.status_code} al pedir {nombre}",
                status=respuesta.status_code,
            )
        return respuesta.content


# --- Del texto al modelo canónico ---------------------------------------------
# Funciones puras: no hacen peticiones, solo transforman. Se prueban por separado.


def serie_desde_bruto(bruto: bytes, zona: str = ZONA_ESPANA) -> SerieOMIE:
    """Convierte un fichero diario en la serie de una zona, con los periodos en UTC.

    Cómo se pasa de número de periodo a instante, con el 25 de octubre de 2026,
    que dura 25 horas por el cambio de hora y trae 100 periodos:

    1. La duración de cada periodo es lo que dura el día entre el número de
       periodos: 25 h / 100 = 15 min. Si no sale 15 min o 1 h exactos, el
       fichero no cuadra con el calendario y se rechaza.
    2. El periodo ``k`` empieza en las 00:00 peninsulares (expresadas en UTC)
       más ``(k - 1)`` duraciones.

    Como se suma en UTC, el cambio de hora sale solo: los cuartos 9 a 12 y 13 a
    16 marcan los dos las 02:00 en el reloj peninsular, pero en UTC son las 00:00
    y las 01:00, sin instantes repetidos. Es la misma cuenta que hace cualquier
    día, sin casos especiales.

    Args:
        bruto: el fichero tal como lo devuelve ``ClienteOMIE.descargar``.
        zona: ``"ES"`` o ``"PT"``.

    Raises:
        ValueError: si la zona no se conoce.
        ErrorOMIE: si el fichero no es de precios marginales, está cortado o sus
            periodos no cuadran con el día.
    """
    if zona not in COLUMNA_POR_ZONA:
        conocidas = ", ".join(COLUMNA_POR_ZONA)
        raise ValueError(f"Zona desconocida: {zona!r} (se conocen: {conocidas})")

    dia, precios = _leer(bruto)
    total = duracion_del_dia(dia)
    duracion = total / len(precios)
    if duracion not in DURACIONES_VALIDAS:
        horas = total / timedelta(hours=1)
        raise ErrorOMIE(
            f"El fichero del {dia} trae {len(precios)} periodos, que no son ni horas ni "
            f"cuartos de hora en un día de {horas:g} h"
        )

    inicio_del_dia, _ = limites_del_dia(dia)
    columna = COLUMNA_POR_ZONA[zona]
    puntos = tuple(
        PuntoPrecio(inicio=inicio_del_dia + k * duracion, duracion=duracion, valor=par[columna])
        for k, par in enumerate(precios)
    )
    return SerieOMIE(dia=dia, zona=zona, puntos=puntos)


def _leer(bruto: bytes) -> tuple[date, list[tuple[float, float]]]:
    """Valida el texto del fichero y devuelve su día y los precios (PT, ES) de cada periodo.

    Raises:
        ErrorOMIE: si falta la cabecera o el ``*`` final, una línea no tiene la
            forma esperada, hay líneas de otro día o los periodos no van de 1 a N.
    """
    try:
        texto = bruto.decode("ascii")
    except UnicodeDecodeError:
        texto = ""
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    if not lineas or lineas[0] != CABECERA:
        # Lo habitual es que haya llegado la página HTML de un error.
        inicio = bruto[:40].decode("utf-8", errors="replace")
        raise ErrorOMIE(f"No es un fichero {CARPETA}: empieza por {inicio!r}")
    if lineas[-1] != FIN_DE_FICHERO:
        raise ErrorOMIE(f"El fichero está cortado: no acaba en {FIN_DE_FICHERO!r}")

    dias: set[date] = set()
    periodos: list[int] = []
    precios: list[tuple[float, float]] = []
    for numero, linea in enumerate(lineas[1:-1], start=2):
        campos = linea.split(";")
        # Cada línea acaba en ``;``, así que el último campo está vacío.
        if campos and campos[-1] == "":
            campos.pop()
        if len(campos) != 6:
            raise ErrorOMIE(f"Línea {numero} con {len(campos)} campos en vez de 6: {linea!r}")
        try:
            anio, mes, dia_mes, periodo = (int(c) for c in campos[:4])
            pt, es = (float(c) for c in campos[4:])
            dias.add(date(anio, mes, dia_mes))
        except ValueError as error:
            raise ErrorOMIE(f"Línea {numero} mal formada: {linea!r}") from error
        # ``float`` acepta también "nan" e "inf", que no son precios.
        if not (math.isfinite(pt) and math.isfinite(es)):
            raise ErrorOMIE(f"Línea {numero} con un precio que no es un número: {linea!r}")
        periodos.append(periodo)
        precios.append((pt, es))

    if not precios:
        raise ErrorOMIE("El fichero no trae ningún periodo")
    if len(dias) != 1:
        raise ErrorOMIE(f"El fichero mezcla varios días: {', '.join(map(str, sorted(dias)))}")
    if periodos != list(range(1, len(periodos) + 1)):
        raise ErrorOMIE(
            "Los periodos no van seguidos del 1 al último: hay huecos, repetidos o desorden"
        )
    return dias.pop(), precios
