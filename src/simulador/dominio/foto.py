"""La foto del mercado: lo que se sabe a la hora de cierre, que es lo único que ve una estrategia.

La regla de oro del simulador es que ninguna estrategia vea datos posteriores al
cierre: las 12:00 peninsulares de D-1, cuando se envían las ofertas del día D
(ADR-0003). En lugar de confiar en que cada estrategia la respete, el motor le
da una ``FotoMercado`` construida para el día D y nada más: sin acceso al
almacén, no puede mirar el futuro aunque quiera.

La foto lleva:

- el día D y la hora de cierre;
- el calendario del día D (``periodos_del_dia``), que sale de las reglas del
  mercado y no de los datos, así que se conoce sin saber los precios de D;
- los precios de los días anteriores que ya se habían publicado al cierre.

Qué días se habían publicado lo decide una **regla de disponibilidad**, no la
hora a la que se descargó cada fichero (el almacén no la guarda): los precios
del día X se casan a las 12:00 de X-1 y se publican hacia las 13:00. A las
12:00 de D-1 se conocen, por tanto, hasta los de D-1, y no los de D. Cada
fuente que entre en la foto en el futuro tendrá que declarar su propia regla.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from simulador.dominio.calendario import Periodo, periodos_del_dia
from simulador.dominio.canonico import HORA_PENINSULAR
from simulador.dominio.precios import ErrorDePrecios, PreciosDia

# Hora peninsular del día anterior a la que se cierran las ofertas del día D.
HORA_DE_CIERRE = time(12)

# Hora peninsular del día X-1 a partir de la cual se conocen los precios del día X.
PUBLICACION_PRECIOS = time(13)

# Cuántos días de precios lleva la foto por defecto, contando hacia atrás desde D-1.
DIAS_DE_HISTORIA = 14


def cierre_del_dia(dia: date, hora: time = HORA_DE_CIERRE) -> datetime:
    """El instante del cierre de las ofertas del día ``dia``: ``hora`` del día anterior, en UTC.

    Las 12:00 peninsulares son las 11:00 UTC en invierno y las 10:00 en verano.
    """
    anterior = dia - timedelta(days=1)
    return datetime.combine(anterior, hora, tzinfo=HORA_PENINSULAR).astimezone(UTC)


def ultimo_dia_disponible(instante: datetime) -> date:
    """El último día cuyos precios estaban publicados en ``instante``.

    Los del día X se publican a las 13:00 peninsulares de X-1. Antes de esa hora
    se conocen hasta los de hoy; desde esa hora, también los de mañana.
    """
    local = instante.astimezone(HORA_PENINSULAR)
    if local.time() >= PUBLICACION_PRECIOS:
        return local.date() + timedelta(days=1)
    return local.date()


@dataclass(frozen=True)
class FotoMercado:
    """Lo que se sabe del mercado al cierre de las ofertas del día ``dia``.

    Atributos:
        dia: el día D que hay que programar.
        cierre: el instante del cierre, en UTC.
        periodos: el calendario del día D, sin precios.
        precios: los precios de los días anteriores publicados antes del cierre,
            del más antiguo al más reciente. Puede tener huecos si faltaba algún
            día.

    Raises:
        ValueError: si la foto vería el futuro (el cierre es posterior a la
            publicación de los precios de D, o trae precios de D o de después),
            si el calendario no es el del día D o si los días no van en orden.
            Es la regla de oro: una foto que la incumple no se puede crear.
    """

    dia: date
    cierre: datetime
    periodos: tuple[Periodo, ...]
    precios: tuple[PreciosDia, ...]

    def __post_init__(self) -> None:
        # Con un cierre posterior a la publicación de D (o al propio día D), la
        # foto podría llevar los precios que la estrategia tiene que adivinar.
        disponible = ultimo_dia_disponible(self.cierre)
        if disponible >= self.dia:
            raise ValueError(
                f"Al cierre ({self.cierre}) ya se conocerían los precios del {self.dia}: "
                "la foto vería el futuro"
            )
        if self.periodos != periodos_del_dia(self.dia):
            raise ValueError(f"Los periodos de la foto no son los del calendario del {self.dia}")
        dias = [p.dia for p in self.precios]
        if dias != sorted(set(dias)):
            raise ValueError("Los días de precios de la foto tienen que ir en orden y sin repetir")
        if dias and dias[-1] > disponible:
            raise ValueError(
                f"La foto del {self.dia} trae precios del {dias[-1]}, que no se conocían al "
                f"cierre ({self.cierre}): vería el futuro"
            )

    def precios_de(self, dia: date) -> PreciosDia | None:
        """Los precios de ``dia``, o ``None`` si no están en la foto."""
        return next((p for p in self.precios if p.dia == dia), None)

    @property
    def dia_anterior(self) -> PreciosDia | None:
        """Los precios de D-1, el último día que se conoce al cierre, o ``None`` si faltan."""
        return self.precios_de(self.dia - timedelta(days=1))


def foto_del_dia(
    dia: date,
    leer_precios: Callable[[date], PreciosDia],
    dias_de_historia: int = DIAS_DE_HISTORIA,
    hora_de_cierre: time = HORA_DE_CIERRE,
) -> FotoMercado:
    """Construye la foto del día ``dia`` con los precios publicados antes del cierre.

    Args:
        dia: el día D.
        leer_precios: da los precios de un día, o lanza ``ErrorDePrecios`` si no
            los hay. El motor le pasa ``Almacen.precios_del_dia`` con la fuente
            elegida; los tests, precios inventados. Solo se le piden días
            anteriores al cierre.
        dias_de_historia: cuántos días hacia atrás desde el último disponible.
        hora_de_cierre: la hora peninsular del cierre, el día anterior.

    Un día de la historia que no se puede leer (porque falta, tiene huecos o no
    encaja en el calendario) no entra en la foto; cada estrategia decide qué
    hacer sin él. Los errores de datos los detecta la validación con OMIE.
    """
    if dias_de_historia < 0:
        raise ValueError(f"dias_de_historia no puede ser negativo: {dias_de_historia}")
    cierre = cierre_del_dia(dia, hora_de_cierre)
    ultimo = ultimo_dia_disponible(cierre)
    precios = []
    for atras in range(dias_de_historia - 1, -1, -1):
        try:
            precios.append(leer_precios(ultimo - timedelta(days=atras)))
        except ErrorDePrecios:
            continue
    return FotoMercado(
        dia=dia, cierre=cierre, periodos=periodos_del_dia(dia), precios=tuple(precios)
    )
