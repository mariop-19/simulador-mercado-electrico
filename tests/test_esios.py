"""Tests del cliente de ESIOS, sin red: las respuestas se simulan con respx."""

import traceback
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
import respuestas_esios as falso
import respx
from respuestas_esios import QUINCE_MIN, TOKEN, UNA_HORA, URL, URL_CATALOGO

from simulador.ingesta.esios import (
    INDICADOR_PVPC,
    URL_BASE,
    ClienteESIOS,
    ErrorESIOS,
    SinDatosESIOS,
    serie_desde_brutos,
)


@pytest.fixture
def cliente():
    with httpx.Client(base_url=URL_BASE) as http:
        yield ClienteESIOS(token=TOKEN, http=http)


@respx.mock
def test_devuelve_el_indicador_600_en_cuartos_de_hora_y_en_utc(cliente):
    ruta = respx.get(URL).respond(json=falso.dia_tipico(date(2026, 11, 27)))

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert serie.id == "600"
    assert serie.titulo == falso.NOMBRE_SPOT
    assert serie.zona == "ES"
    assert serie.unidad == "EUR/MWh"
    assert serie.actualizado == datetime(2026, 11, 26, 13, 51, 9, tzinfo=UTC)
    assert len(serie.puntos) == 96
    # 00:00 peninsular en invierno son las 23:00 UTC del día anterior.
    assert serie.puntos[0].inicio == datetime(2026, 11, 26, 23, 0, tzinfo=UTC)
    assert serie.puntos[0].inicio.utcoffset() == timedelta(0)
    # Los valores de España empiezan en 100: la zona es la correcta.
    assert serie.puntos[0].valor == 100.0
    assert {p.duracion for p in serie.puntos} == {QUINCE_MIN}

    parametros = ruta.calls.last.request.url.params
    # Las fechas van con el desfase peninsular puesto, no sueltas.
    assert parametros["start_date"] == "2026-11-27T00:00:00+01:00"
    assert parametros["end_date"] == "2026-11-27T23:59:59+01:00"
    assert parametros["locale"] == "es"
    # Sin agregación: la suma de precios no significa nada.
    assert "time_trunc" not in parametros and "time_agg" not in parametros


@respx.mock
def test_en_verano_las_fechas_llevan_dos_horas_de_desfase(cliente):
    ruta = respx.get(URL).respond(json=falso.dia_tipico(date(2026, 7, 15)))

    cliente.precios(date(2026, 7, 15), date(2026, 7, 15))

    assert ruta.calls.last.request.url.params["start_date"] == "2026-07-15T00:00:00+02:00"


@respx.mock
def test_el_token_viaja_en_la_cabecera_y_no_en_la_url(cliente):
    ruta = respx.get(URL).respond(json=falso.dia_tipico(date(2026, 11, 27)))

    cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    peticion = ruta.calls.last.request
    assert peticion.headers["x-api-key"] == TOKEN
    assert peticion.headers["accept"] == "application/json; application/vnd.esios-api-v1+json"
    assert TOKEN not in str(peticion.url)


def test_un_token_vacio_es_error_de_configuracion():
    with pytest.raises(ValueError, match="ESIOS_TOKEN"):
        ClienteESIOS(token="   ")


def test_un_salto_de_linea_al_pegar_el_token_no_molesta():
    """Es lo típico al guardarlo en un fichero o en Parameter Store."""
    with respx.mock:
        ruta = respx.get(URL).respond(json=falso.dia_tipico(date(2026, 11, 27)))
        with ClienteESIOS(token=f"{TOKEN}\n") as cliente:
            cliente.descargar("600", date(2026, 11, 27), date(2026, 11, 27))

    assert ruta.calls.last.request.headers["x-api-key"] == TOKEN


@pytest.mark.parametrize("malo", ["SECRETO\nX-Otra: 1", "SECRETÓ"])
def test_un_token_imposible_se_rechaza_sin_ensenarlo(malo):
    with pytest.raises(ValueError, match="caracteres no válidos") as error:
        ClienteESIOS(token=malo)
    assert "SECRET" not in str(error.value)


@pytest.mark.parametrize("fallo", [httpx.ReadTimeout, httpx.ConnectError, httpx.LocalProtocolError])
@respx.mock
def test_un_fallo_de_conexion_es_un_error_de_esios_que_no_ensena_el_token(cliente, fallo):
    respx.get(URL).mock(side_effect=fallo(f"Illegal header value b'{TOKEN}'"))

    with pytest.raises(ErrorESIOS, match=fallo.__name__) as error:
        cliente.descargar("600", date(2026, 11, 27), date(2026, 11, 27))

    # La traza completa es lo que Lambda escribe en el log.
    assert TOKEN not in "".join(traceback.format_exception(error.value))


@respx.mock
def test_elige_la_zona_por_su_nombre(cliente):
    respx.get(URL).respond(json=falso.dia_tipico(date(2026, 11, 27)))

    portugal = cliente.precios(date(2026, 11, 27), date(2026, 11, 27), zona="PT")

    assert portugal.zona == "PT"
    assert len(portugal.puntos) == 96
    # Los valores de Portugal empiezan en 200: no se han colado los de España.
    assert portugal.puntos[0].valor == 200.0


@respx.mock
def test_falla_si_la_respuesta_no_trae_la_zona_pedida(cliente):
    solo_espana = falso.indicador(falso.valores(falso.instantes(date(2026, 11, 27), QUINCE_MIN)))
    respx.get(URL).respond(json=solo_espana)

    with pytest.raises(ErrorESIOS, match="no trae la zona Francia"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27), zona="FR")


def test_una_zona_desconocida_es_error_de_quien_llama(cliente):
    # Italia no es una de las seis zonas que publica el indicador 600.
    with pytest.raises(ValueError, match="Zona desconocida"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27), zona="IT")


@respx.mock
def test_un_indicador_sin_zonas_vale_para_la_zona_que_se_pida(cliente):
    # Muchos indicadores (una previsión de demanda peninsular, por ejemplo) no
    # reparten sus valores por zonas: no traen geo_name.
    sin_geo = falso.indicador(falso.valores(falso.instantes(date(2026, 11, 27), UNA_HORA)))
    for v in sin_geo["indicator"]["values"]:
        v["geo_id"] = v["geo_name"] = None
    respx.get(URL).respond(json=sin_geo)

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert len(serie.puntos) == 24


@respx.mock
def test_los_datos_horarios_antiguos_duran_una_hora(cliente):
    respx.get(URL).respond(json=falso.dia_tipico(date(2024, 5, 15), paso=UNA_HORA))

    serie = cliente.precios(date(2024, 5, 15), date(2024, 5, 15))

    assert len(serie.puntos) == 24
    assert {p.duracion for p in serie.puntos} == {UNA_HORA}


@respx.mock
def test_el_dia_del_cambio_de_hora_de_octubre_tiene_100_cuartos(cliente):
    respx.get(URL).respond(json=falso.dia_tipico(date(2026, 10, 25)))

    serie = cliente.precios(date(2026, 10, 25), date(2026, 10, 25))

    assert len(serie.puntos) == 100
    assert {p.duracion for p in serie.puntos} == {QUINCE_MIN}
    # Las 02:00 peninsulares pasan dos veces, pero en UTC no hay repetidos.
    assert len({p.inicio for p in serie.puntos}) == 100


@respx.mock
def test_un_hueco_no_alarga_el_periodo_anterior(cliente):
    momentos = falso.instantes(date(2026, 11, 27), QUINCE_MIN)
    del momentos[5]
    respx.get(URL).respond(json=falso.indicador(falso.valores(momentos)))

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert {p.duracion for p in serie.puntos} == {QUINCE_MIN}


@respx.mock
def test_datetime_utc_sin_la_z_final_se_sigue_entendiendo_como_utc(cliente):
    cuerpo = falso.indicador(falso.valores(falso.instantes(date(2026, 11, 27), UNA_HORA)))
    for v in cuerpo["indicator"]["values"]:
        v["datetime_utc"] = v["datetime_utc"].removesuffix("Z")
    respx.get(URL).respond(json=cuerpo)

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert serie.puntos[0].inicio == datetime(2026, 11, 26, 23, 0, tzinfo=UTC)


@respx.mock
def test_falla_si_los_dos_instantes_de_un_valor_no_cuadran(cliente):
    # El error de zona horaria más fácil de cometer: una hora de desplazamiento
    # que nadie nota. Mejor que la ingesta se pare.
    cuerpo = falso.indicador(falso.valores(falso.instantes(date(2026, 11, 27), UNA_HORA)))
    malo = cuerpo["indicator"]["values"][3]
    malo["datetime_utc"] = malo["datetime_utc"].replace("T02:", "T03:")
    respx.get(URL).respond(json=cuerpo)

    with pytest.raises(ErrorESIOS, match="no señalan el mismo instante"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


@respx.mock
def test_un_rango_largo_se_pide_en_tramos_de_15_dias(cliente):
    ruta = respx.get(URL).mock(side_effect=falso.responder_rango)

    serie = cliente.precios(date(2026, 1, 1), date(2026, 2, 10))

    # Tramos de 15 días: por encima de unos 4 MB, ESIOS desvía la respuesta a S3.
    assert falso.rangos_pedidos(ruta) == [
        ("2026-01-01", "2026-01-15"),
        ("2026-01-16", "2026-01-30"),
        ("2026-01-31", "2026-02-10"),
    ]
    # Los tramos salen unidos en una sola serie, sin repetir ningún instante.
    assert len(serie.puntos) == 41 * 96
    assert len({p.inicio for p in serie.puntos}) == 41 * 96


@respx.mock
def test_un_401_recuerda_revisar_el_token(cliente):
    respx.get(URL).respond(401, json={"errors": [{"detail": "Invalid API key"}]})

    with pytest.raises(ErrorESIOS) as error:
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert error.value.status == 401
    assert "revisa ESIOS_TOKEN" in str(error.value)
    assert "Invalid API key" in str(error.value)


@respx.mock
def test_un_403_no_culpa_solo_al_token(cliente):
    # Un 403 apareció en una ráfaga de peticiones grandes y desapareció al
    # repetirlas despacio, así que el mensaje no puede señalar solo al token.
    respx.get(URL).respond(403, text="Forbidden")

    with pytest.raises(ErrorESIOS) as error:
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert error.value.status == 403
    assert "demasiadas peticiones seguidas" in str(error.value)


@respx.mock
def test_un_error_404_trae_el_mensaje_que_manda_esios(cliente):
    # Forma real de los errores de ESIOS, distinta de la lista de REData.
    respx.get(URL).respond(404, json={"status": 404, "message": "Not Found"})

    with pytest.raises(ErrorESIOS, match="Not Found"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


@respx.mock
def test_un_error_sin_json_tambien_se_informa(cliente):
    respx.get(URL).respond(503, text="<html>mantenimiento</html>")

    with pytest.raises(ErrorESIOS, match="mantenimiento"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


@respx.mock
def test_falla_si_cambia_el_formato(cliente):
    respx.get(URL).respond(json={"indicador": {"valores": []}})

    with pytest.raises(ErrorESIOS, match="Formato de respuesta inesperado"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


@respx.mock
def test_falla_si_el_indicador_trae_un_solo_punto(cliente):
    momentos = falso.instantes(date(2026, 11, 27), QUINCE_MIN)[:1]
    respx.get(URL).respond(json=falso.indicador(falso.valores(momentos)))

    with pytest.raises(ErrorESIOS, match="un solo punto"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


def test_rechaza_un_rango_al_reves(cliente):
    with pytest.raises(ValueError, match="anterior a inicio"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 26))


def test_descargar_rechaza_un_tramo_mas_largo_que_el_tope(cliente):
    with pytest.raises(ValueError, match="como mucho 15 días"):
        cliente.descargar("600", date(2026, 1, 1), date(2026, 1, 20))


@respx.mock
def test_un_tramo_que_ESIOS_desvia_a_s3_no_se_sigue(cliente):
    # Pasados unos 4 MB, ESIOS responde 307 con un enlace firmado a S3 y el
    # cuerpo vacío. No se sigue: mandaría la cabecera del token a Amazon.
    respx.get(URL).respond(
        307, headers={"location": "https://s3.eu-west-1.amazonaws.com/ree/temp/archivojson.json"}
    )

    with pytest.raises(ErrorESIOS) as error:
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert error.value.status == 307
    assert "fichero en S3" in str(error.value)
    assert "pide menos días" in str(error.value)


@respx.mock
def test_una_respuesta_200_con_el_cuerpo_vacio_se_explica(cliente):
    respx.get(URL).respond(200, content=b"")

    with pytest.raises(ErrorESIOS, match="cuerpo vacío"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27))


@respx.mock
def test_un_dia_sin_publicar_tiene_su_propio_aviso(cliente):
    # ESIOS no da error: responde 200 con la lista de valores vacía.
    respx.get(URL).respond(json=falso.indicador())

    with pytest.raises(SinDatosESIOS, match="no tiene valores en ese rango"):
        cliente.precios(date(2027, 6, 1), date(2027, 6, 1))


@respx.mock
def test_la_unidad_sale_de_la_magnitud_del_indicador(cliente):
    respx.get(URL).respond(json=falso.dia_tipico(date(2026, 11, 27)))

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    # ESIOS dice "Precio €/MWh"; el modelo canónico guarda la unidad en ASCII.
    assert serie.magnitud == falso.MAGNITUD_PRECIO
    assert serie.unidad == "EUR/MWh"
    assert serie.tiempo == "Quince minutos"


@respx.mock
def test_un_indicador_que_no_mide_precios_trae_su_propia_unidad(cliente):
    momentos = falso.instantes(date(2026, 11, 27), UNA_HORA)
    respx.get(URL).respond(
        json=falso.indicador(
            falso.valores(momentos), nombre="Previsión de la demanda", magnitud="Potencia MW"
        )
    )

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27))

    assert serie.unidad == "MW"


@respx.mock
def test_falla_si_la_unidad_pedida_no_es_la_que_mide_el_indicador(cliente):
    momentos = falso.instantes(date(2026, 11, 27), UNA_HORA)
    respx.get(URL).respond(json=falso.indicador(falso.valores(momentos), magnitud="Potencia MW"))

    with pytest.raises(ErrorESIOS, match="mide 'Potencia MW'"):
        cliente.precios(date(2026, 11, 27), date(2026, 11, 27), unidad="EUR/MWh")


@respx.mock
def test_las_zonas_europeas_tambien_se_pueden_pedir(cliente):
    respx.get(URL).respond(json=falso.dia_tipico(date(2026, 11, 27)))

    alemania = cliente.precios(date(2026, 11, 27), date(2026, 11, 27), zona="DE")
    paises_bajos = cliente.precios(date(2026, 11, 27), date(2026, 11, 27), zona="NL")

    assert alemania.puntos[0].valor == 400.0
    assert paises_bajos.puntos[0].valor == 600.0


@respx.mock
def test_cada_indicador_va_a_su_propia_ruta(cliente):
    ruta = respx.get(falso.url(INDICADOR_PVPC)).respond(
        json=falso.dia_tipico(date(2026, 11, 27), paso=UNA_HORA)
    )

    serie = cliente.precios(date(2026, 11, 27), date(2026, 11, 27), indicador=INDICADOR_PVPC)

    assert ruta.called
    assert len(serie.puntos) == 24


@respx.mock
def test_descargar_devuelve_el_cuerpo_tal_cual(cliente):
    cuerpo = falso.dia_tipico(date(2026, 11, 27))
    respx.get(URL).respond(json=cuerpo)

    bruto = cliente.descargar("600", date(2026, 11, 27), date(2026, 11, 27))

    assert b'"geo_name"' in bruto


@respx.mock
def test_un_bruto_guardado_sirve_para_cualquiera_de_sus_zonas(cliente):
    respx.get(URL).respond(json=falso.dia_tipico(date(2026, 11, 27)))
    bruto = cliente.descargar("600", date(2026, 11, 27), date(2026, 11, 27))

    espana = serie_desde_brutos([bruto])
    francia = serie_desde_brutos([bruto], "FR")

    assert espana.puntos[0].valor == 100.0
    assert francia.puntos[0].valor == 300.0
    # Los instantes son los mismos: solo cambia el precio.
    assert [p.inicio for p in espana.puntos] == [p.inicio for p in francia.puntos]


def test_reprocesar_un_bruto_corrupto_da_error_propio():
    with pytest.raises(ErrorESIOS, match="Formato de respuesta inesperado"):
        serie_desde_brutos([b"no es json"])


def test_normalizar_sin_respuestas_es_un_error_claro():
    with pytest.raises(ErrorESIOS, match="ninguna respuesta"):
        serie_desde_brutos([])


@respx.mock
def test_el_catalogo_devuelve_pares_de_numero_y_nombre(cliente):
    respx.get(URL_CATALOGO).respond(
        json={
            "indicators": [
                {"id": 600, "name": falso.NOMBRE_SPOT},
                {"id": 1001, "name": "Término de facturación de energía activa del PVPC"},
            ],
            "meta": {"size": 2},
        }
    )

    catalogo = cliente.indicadores()

    assert catalogo[0] == ("600", falso.NOMBRE_SPOT)
    assert [numero for numero, _ in catalogo] == ["600", "1001"]


@respx.mock
def test_un_catalogo_con_otro_formato_da_error_propio(cliente):
    respx.get(URL_CATALOGO).respond(json={"otra-cosa": []})

    with pytest.raises(ErrorESIOS, match="Catálogo con formato inesperado"):
        cliente.indicadores()
