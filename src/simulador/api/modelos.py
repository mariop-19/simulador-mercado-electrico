"""Lo que entra y sale de la API, en modelos pydantic.

Cada campo lleva su descripción porque de aquí sale la documentación: FastAPI
construye el OpenAPI con estos modelos, así que lo que no se explique aquí no se
explica en ninguna parte.

Los nombres y las unidades son los del dominio (``precio_eur_mwh``,
``beneficio_eur``, ``captura``): la API no inventa un vocabulario nuevo para lo
que el simulador ya tiene nombrado. Los instantes van en UTC, como en el almacén
(``dominio.canonico``), y los días son días peninsulares.
"""

from __future__ import annotations

from datetime import date, datetime, time
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from simulador.api.puertos import MetricasDeEstrategia, PeriodoConPrecio, SeriePrecios
from simulador.backtest.servicio import ZONA_POR_DEFECTO
from simulador.dominio.bateria import ParametrosBateria
from simulador.dominio.foto import DIAS_DE_HISTORIA
from simulador.estrategias.registro import Entrada


class Fuente(StrEnum):
    """Las fuentes de precios que el almacén puede tener (ADR-0002).

    Es un enum para que salga en el OpenAPI y para que una fuente que no existe
    la rechace FastAPI, sin llegar al endpoint. Un test comprueba que no se
    separa de las fuentes que conoce el simulador.
    """

    esios = "esios"
    redata = "redata"
    omie = "omie"


class Error(BaseModel):
    """El cuerpo de cualquier respuesta de error de esta API."""

    error: str = Field(description="Código estable del error, para el cliente.")
    detalle: str = Field(description="Qué ha pasado, en una frase, para quien lo lee.")


class Salud(BaseModel):
    """Que la API está viva. La usa el ``HEALTHCHECK`` del contenedor."""

    estado: str = Field(description="`ok` mientras la API responda.")
    version: str = Field(description="Versión del paquete que está sirviendo.")


class PeriodoDePrecio(BaseModel):
    """Un periodo del mercado y su precio."""

    inicio: datetime = Field(description="Instante en que empieza el periodo, en UTC.")
    duracion_min: int = Field(description="Lo que dura, en minutos: 15 o 60.")
    precio_eur_mwh: float = Field(description="Precio marginal del periodo, en €/MWh.")

    @classmethod
    def desde(cls, periodo: PeriodoConPrecio) -> PeriodoDePrecio:
        return cls(
            inicio=periodo.inicio,
            duracion_min=round(periodo.duracion.total_seconds() / 60),
            precio_eur_mwh=periodo.precio_eur_mwh,
        )


class Precios(BaseModel):
    """Los precios guardados de un rango de días."""

    fuente: Fuente = Field(description="De dónde se descargaron.")
    serie: str = Field(description="La serie dentro de esa fuente; `600` es el precio spot.")
    zona: str = Field(description="Zona de precio, `ES` para España.")
    unidad: str = Field(description="Unidad de los valores.")
    dias: int = Field(description="Cuántos días peninsulares traen datos.")
    periodos: list[PeriodoDePrecio] = Field(
        description=(
            "Un periodo por cuarto de hora (o por hora, antes del 1 de octubre de 2025), "
            "en orden. Los días que no estén descargados no aparecen."
        )
    )

    @classmethod
    def desde(cls, serie: SeriePrecios) -> Precios:
        return cls(
            fuente=Fuente(serie.fuente),
            serie=serie.serie,
            zona=serie.zona,
            unidad=serie.unidad,
            dias=serie.dias,
            periodos=[PeriodoDePrecio.desde(p) for p in serie.periodos],
        )


class Estrategia(BaseModel):
    """Una estrategia del catálogo: qué hace y qué se puede medir de ella."""

    nombre: str = Field(description="El que se usa para pedirla en un backtest.")
    descripcion: str = Field(description="Qué hace, en una línea.")
    preve_precios: bool = Field(
        description="Si entrega una previsión, y por tanto tiene error de previsión (MAE)."
    )
    hace_trampa: bool = Field(
        description=(
            "Si ve los precios reales del día que programa. Solo el oráculo, a propósito: "
            "es el 100 % de captura (ADR-0001)."
        )
    )

    @classmethod
    def desde(cls, entrada: Entrada) -> Estrategia:
        return cls(
            nombre=entrada.nombre,
            descripcion=entrada.descripcion,
            preve_precios=entrada.preve_precios,
            hace_trampa=entrada.hace_trampa,
        )


class FuenteDeLaEjecucion(BaseModel):
    """De dónde salieron los precios con los que se liquidó un backtest."""

    fuente: str
    serie: str
    zona: str


class DiaSinPrecios(BaseModel):
    """Un día que no se pudo simular, y por qué."""

    dia: date
    motivo: str


class VersionDelCodigo(BaseModel):
    """Con qué código se corrió, para poder repetirlo."""

    commit: str = Field(description="El commit, abreviado.")
    cambios_sin_commit: bool = Field(
        description="Si había cambios sin guardar: entonces el commit no basta para repetirlo."
    )


class EjecucionResumen(BaseModel):
    """La ficha corta de un backtest guardado, la de los listados."""

    model_config = ConfigDict(extra="ignore")

    nombre: str = Field(
        description="Identifica la ejecución: el instante en que se lanzó y el rango."
    )
    inicio: date = Field(description="Primer día simulado del rango pedido.")
    fin: date = Field(description="Último día del rango pedido, incluido.")
    ejecutado: datetime = Field(description="Cuándo se lanzó, en UTC.")
    fuente: FuenteDeLaEjecucion
    estrategias: list[str] = Field(description="Las que corrieron, en orden.")
    dias_simulados: int = Field(
        description="Días con precios que entraron en el resultado; los demás no cuentan."
    )


class Ejecucion(EjecucionResumen):
    """La ficha entera: con qué reglas se calculó.

    Dos backtests solo se comparan si estas reglas coinciden (ADR-0001), así que
    la API las sirve con el resultado y no aparte.
    """

    bateria: ParametrosBateria = Field(description="Las reglas del activo (ADR-0004).")
    dias_de_historia: int = Field(description="Días de precios que llevaba la foto de cada día.")
    hora_de_cierre: time = Field(
        description="La hora de D-1 hasta la que ven los datos las estrategias (ADR-0003)."
    )
    dias_sin_precios: list[DiaSinPrecios] = Field(
        description="Los días del rango que no se pudieron simular."
    )
    codigo: VersionDelCodigo | None = Field(
        default=None, description="La versión del código, si se pudo averiguar."
    )


class Metricas(BaseModel):
    """Lo que hizo una estrategia en un backtest.

    Los campos que pueden faltar son los que no están definidos para esa
    estrategia: no hay captura sin oráculo, ni error de previsión si no prevé, ni
    peor racha si nunca perdió.
    """

    estrategia: str
    dias: int = Field(description="Días simulados.")
    beneficio_eur: float = Field(description="Beneficio total del periodo, en €.")
    beneficio_dia_eur: float = Field(description="Beneficio medio por día, en €.")
    captura: float | None = Field(
        description="Beneficio entre el del oráculo en los mismos días. 1 es el techo."
    )
    error_prevision_eur_mwh: float | None = Field(
        description="Error absoluto medio de su previsión, en €/MWh."
    )
    peor_racha_eur: float = Field(
        description="La mayor caída del beneficio acumulado desde un máximo, en € (negativa)."
    )
    peor_racha_desde: date | None = Field(description="Primer día de esa caída.")
    peor_racha_hasta: date | None = Field(description="Día en que tocó fondo.")
    ciclos: float = Field(description="Ciclos equivalentes de batería gastados.")
    ciclos_dia: float = Field(description="Ciclos equivalentes por día.")
    dias_con_perdidas: int = Field(description="Días que acabaron en pérdidas.")
    incidencias: int = Field(
        description="Días cuyo programa se rechazó o cuya estrategia falló: liquidados a 0 €."
    )

    @classmethod
    def desde(cls, metricas: MetricasDeEstrategia) -> Metricas:
        return cls(**vars(metricas))


class Resultado(BaseModel):
    """Un backtest guardado: con qué se calculó y qué salió."""

    ejecucion: Ejecucion
    metricas: list[Metricas] = Field(description="Una fila por estrategia, en orden.")


class PeticionDeBacktest(BaseModel):
    """Qué backtest se quiere lanzar.

    No lleva las reglas de la batería: son las del servidor, y salen en la ficha
    del resultado. Un campo que no existe se rechaza en vez de ignorarse, para que
    una errata no lance un backtest distinto del que se quería.
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "inicio": "2026-10-01",
                    "fin": "2026-10-31",
                    "estrategias": ["oraculo", "persistencia"],
                }
            ]
        },
    )

    inicio: date = Field(description="Primer día peninsular, incluido.")
    fin: date = Field(description="Último día peninsular, incluido.")
    estrategias: list[str] = Field(
        default=[],
        description=(
            "Los nombres, tal como los da `GET /estrategias`. Vacío son todas. "
            "Sin `oraculo` no hay % de captura."
        ),
    )
    fuente: Fuente = Field(
        default=Fuente.esios, description="De qué fuente son los precios (ADR-0002)."
    )
    zona: str = Field(default=ZONA_POR_DEFECTO, description="Zona de precio.")
    dias_de_historia: int = Field(
        default=DIAS_DE_HISTORIA,
        ge=0,
        description=(
            "Días de precios que ve cada estrategia en la foto del mercado (ADR-0003). "
            "Como mucho 92, salvo que el servidor tenga otro tope."
        ),
    )
