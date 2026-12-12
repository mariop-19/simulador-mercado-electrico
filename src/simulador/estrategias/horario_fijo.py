"""Estrategia 1, horario fijo: carga en el valle solar y descarga al anochecer, todos los días.

Es la línea base que hay que batir: la regla que usaría cualquiera sin datos. No
mira ningún precio de la foto, solo su calendario.

Reparte la energía a potencia constante dentro de cada ventana, sin apostar por
ninguna hora concreta. Con la batería del diseño y las ventanas por defecto::

    energía a guardar     1,6 MWh (un ciclo completo)
    carga de 11 a 15     1,6 / 0,938 / 4 h = 0,426 MW  (compra 1,706 MWh)
    descarga de 19 a 23  1,6 · 0,938 / 4 h = 0,375 MW  (vende 1,501 MWh)

Las ventanas son horas del reloj peninsular: en un día de cambio de hora, las
11:00 son otro periodo, pero la estrategia sigue cargando a las 11:00.
"""

from __future__ import annotations

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.estrategia import Decision
from simulador.dominio.foto import FotoMercado


class HorarioFijo:
    """Carga en una ventana de horas fija y descarga en otra, todos los días.

    Las horas son del reloj peninsular, de 0 a 24, y cada ventana va de la hora
    de inicio (incluida) a la de fin (excluida).

    Raises:
        ValueError: si una ventana está vacía o fuera del día, o si la descarga
            empieza antes de que acabe la carga (no habría nada que descargar).
    """

    def __init__(
        self,
        carga_desde: int = 11,
        carga_hasta: int = 15,
        descarga_desde: int = 19,
        descarga_hasta: int = 23,
    ) -> None:
        if not 0 <= carga_desde < carga_hasta <= descarga_desde < descarga_hasta <= 24:
            raise ValueError(
                f"Ventanas imposibles: carga de {carga_desde} a {carga_hasta} y descarga de "
                f"{descarga_desde} a {descarga_hasta}. Tienen que ir en orden, dentro del día "
                "y la carga antes que la descarga"
            )
        self.carga = (carga_desde, carga_hasta)
        self.descarga = (descarga_desde, descarga_hasta)
        por_defecto = self.carga == (11, 15) and self.descarga == (19, 23)
        self.nombre = (
            "horario_fijo"
            if por_defecto
            else f"horario_fijo_{carga_desde}-{carga_hasta}_{descarga_desde}-{descarga_hasta}"
        )

    def decidir(self, foto: FotoMercado, bateria: Bateria) -> Decision:
        p = bateria.parametros
        eta = p.eficiencia_por_sentido
        hora = [periodo.inicio_peninsular.hour for periodo in foto.periodos]
        en_carga = [self.carga[0] <= h < self.carga[1] for h in hora]
        en_descarga = [self.descarga[0] <= h < self.descarga[1] for h in hora]
        horas_carga = sum(pr.horas for pr, si in zip(foto.periodos, en_carga, strict=True) if si)
        horas_descarga = sum(
            pr.horas for pr, si in zip(foto.periodos, en_descarga, strict=True) if si
        )

        if horas_carga == 0 or horas_descarga == 0:
            # Una ventana que el día no tiene: de 02:00 a 03:00 el día del cambio
            # de hora de marzo.
            return Decision(programa=Programa.reposo(foto.dia))

        # La energía que se guarda: un ciclo completo si cabe en las ventanas a la
        # potencia de la batería; si no, lo que quepa.
        energia = min(
            p.energia_util,
            p.salida_max_dia,
            p.potencia_mw * horas_carga * eta,
            p.potencia_mw * horas_descarga / eta,
        )
        carga = energia / eta / horas_carga
        descarga = energia * eta / horas_descarga
        ordenes = [
            -carga if c else descarga if d else 0.0
            for c, d in zip(en_carga, en_descarga, strict=True)
        ]
        return Decision(programa=Programa(foto.dia, ordenes))
