"""La especificación OpenAPI del repositorio es la que sirve la API."""

import json

from simulador.api.openapi import RUTA_OPENAPI, especificacion, main


def test_el_fichero_del_repositorio_esta_al_dia():
    """Si falla, el contrato ha cambiado: regenera el fichero y revisa su diff.

    También puede cambiar por una versión nueva de FastAPI, sin tocar la API.
    """
    guardada = json.loads(RUTA_OPENAPI.read_text(encoding="utf-8"))

    assert guardada == json.loads(especificacion()), (
        "docs/api/openapi.json no está al día. Regenéralo con: python -m simulador.api.openapi"
    )


def test_el_comando_escribe_el_fichero(tmp_path, monkeypatch, capsys):
    ruta = tmp_path / "docs" / "openapi.json"
    monkeypatch.setattr("simulador.api.openapi.RUTA_OPENAPI", ruta)

    main()

    assert ruta.read_bytes() == especificacion().encode("utf-8")
    assert str(ruta) in capsys.readouterr().out
