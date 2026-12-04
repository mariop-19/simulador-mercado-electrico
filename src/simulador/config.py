"""Configuración del proyecto, leída de variables de entorno o del fichero ``.env``.

``.env`` nunca entra en Git (está en ``.gitignore``); ``.env.example`` muestra
qué variables existen. Una variable de entorno de verdad tiene prioridad sobre
lo que diga ``.env``.
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Ajustes(BaseSettings):
    """Ajustes del proyecto. Cada atributo se lee de la variable con su nombre en mayúsculas.

    Atributos:
        data_dir: carpeta donde se guardan los datos descargados (``DATA_DIR``).
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # ``.env`` tiene también los tokens de fases posteriores; los que aún
        # no se usan se ignoran en vez de dar error.
        extra="ignore",
    )

    data_dir: Path = Path("data")
