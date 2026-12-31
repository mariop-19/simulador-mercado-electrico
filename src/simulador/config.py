"""Configuración del proyecto. Hay dos, porque son cosas distintas:

- ``Ajustes``: dónde están las cosas y las credenciales, de variables de entorno
  o del fichero ``.env``. ``.env`` nunca entra en Git (está en ``.gitignore``);
  ``.env.example`` muestra qué variables existen. Una variable de entorno de
  verdad tiene prioridad sobre lo que diga ``.env``.
- ``Configuracion``: las reglas del simulador (la batería), del fichero
  ``config/simulador.toml``, que sí está en Git. Forman parte de los resultados:
  dos backtests solo se comparan si usan la misma.
"""

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from simulador.dominio.bateria import ParametrosBateria

# Dónde está la configuración del simulador, relativo a la raíz del proyecto.
RUTA_CONFIGURACION = Path("config/simulador.toml")


class Ajustes(BaseSettings):
    """Ajustes del proyecto. Cada atributo se lee de la variable con su nombre en mayúsculas.

    Atributos:
        data_dir: carpeta donde se guardan los datos descargados (``DATA_DIR``).
        esios_token: token personal de la API de ESIOS (``ESIOS_TOKEN``). Vacío
            si no se ha configurado: solo lo necesita la ingesta de ESIOS.
        tabla_precios: tabla de DynamoDB con los precios (``TABLA_PRECIOS``).
        bucket_brutos: bucket de S3 con las respuestas en bruto (``BUCKET_BRUTOS``).
            Vacíos si no se usa la nube: solo los necesita ``simulador.nube``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # ``.env`` tiene también los tokens de fases posteriores; los que aún
        # no se usan se ignoran en vez de dar error.
        extra="ignore",
    )

    data_dir: Path = Path("data")
    # ``SecretStr`` guarda el valor pero no lo muestra: al imprimir los ajustes
    # o al verlos en una traza de error sale ``SecretStr('**********')``. Para
    # usar el token hay que pedirlo a propósito con ``.get_secret_value()``, así
    # que no se cuela en un log por descuido.
    esios_token: SecretStr = SecretStr("")
    tabla_precios: str = ""
    bucket_brutos: str = ""


class ErrorDeConfiguracion(Exception):
    """El fichero de configuración no existe, no es TOML válido o tiene valores imposibles."""


class ParametrosApi(BaseModel):
    """Los topes de la API (ADR-0005). No son reglas del simulador.

    Cambiarlos no cambia ningún resultado: no entran en ``ejecucion.json`` y dos
    backtests con topes distintos siguen siendo comparables. Están en el fichero,
    y no escritos en el código de los endpoints, para poder subirlos sin tocar
    código cuando una medida diga que se pueden subir.

    Atributos:
        dias_max_backtest: días como mucho en un ``POST /backtests``. Con 92 (un
            trimestre) el peor caso medido son unos 10 s, dentro de los 60 s de
            timeout que el diseño fija para una Lambda.
        dias_max_historia: días de historia como mucho en la foto de cada día de un
            ``POST /backtests``. También cuestan: con 92 simulados, pasar de 14 a
            92 de historia sube el cálculo de 6 a 8 s.
        dias_max_precios: días como mucho en un ``GET /precios``. Con 31, unos
            3.000 periodos por respuesta.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dias_max_backtest: int = Field(default=92, ge=1)
    dias_max_historia: int = Field(default=92, ge=0)
    dias_max_precios: int = Field(default=31, ge=1)


class Configuracion(BaseModel):
    """Las reglas del simulador. Cada sección del fichero TOML es un atributo.

    Sin argumentos tiene los valores del diseño. Una sección que falta en el
    fichero toma sus valores por defecto; una sección o una clave que no existe
    es un error.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bateria: ParametrosBateria = ParametrosBateria()
    api: ParametrosApi = ParametrosApi()


def leer_configuracion(ruta: Path = RUTA_CONFIGURACION) -> Configuracion:
    """Lee la configuración del simulador de un fichero TOML.

    Raises:
        ErrorDeConfiguracion: con la ruta y lo que falla.
    """
    try:
        with Path(ruta).open("rb") as fichero:
            datos = tomllib.load(fichero)
        return Configuracion.model_validate(datos)
    except FileNotFoundError as e:
        raise ErrorDeConfiguracion(f"No existe el fichero de configuración {ruta}") from e
    except (tomllib.TOMLDecodeError, ValidationError) as e:
        raise ErrorDeConfiguracion(f"{ruta} no es una configuración válida: {e}") from e
