"""Prueba de humo del zip, dentro de la imagen de Lambda: ``python humo.py``.

Importa la función con las librerías del paquete y crea lo que usa al arrancar, sin
llamar a nadie. Detecta lo que no se ve en el portátil: una librería que falta, un
binario de otra plataforma o una zona horaria que no está.
"""

import importlib.util
from datetime import datetime

import httpx
import pydantic_core

from simulador.dominio.canonico import HORA_PENINSULAR
from simulador.ingesta.esios import ClienteESIOS
from simulador.nube.almacen import AlmacenEnLaNube
from simulador.nube.manejador import Evento, manejador

for modulo in (httpx, pydantic_core):
    # La imagen trae librerías propias: hay que probar las del paquete.
    assert modulo.__file__.startswith("/var/task/"), modulo.__file__
for sobra in ("pandas", "pyarrow", "numpy"):
    assert importlib.util.find_spec(sobra) is None, f"{sobra} se ha colado en el paquete"

assert callable(manejador)
assert Evento.model_validate({"ultimo_intento": True}).ultimo_intento
AlmacenEnLaNube.conectar("tabla", "bucket")
ClienteESIOS("token-de-prueba").cerrar()
print("El paquete arranca:", datetime.now(HORA_PENINSULAR).isoformat(timespec="seconds"))
