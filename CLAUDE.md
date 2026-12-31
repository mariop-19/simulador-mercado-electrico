# CLAUDE.md

Simulador de trading de una batería virtual en el mercado diario español (MIBEL). Proyecto de
aprendizaje y portfolio, por fases. Todo en español: código, documentación, mensajes de error y
respuestas.

## Flujo de trabajo

- **No hagas `git commit`, `git push` ni abras PR.** Se hacen siempre a mano: el commit es el
  punto de revisión. Deja los cambios en el árbol de trabajo y resume qué ha cambiado. Si ayuda,
  propón el mensaje de commit como texto.
- **Crea la rama antes de tocar nada**, nunca trabajes sobre `main`. Una rama por PR:
  `feat/...`, `docs/...`, `fix/...`.
- Antes de dar algo por terminado, tests, lint y formato tienen que pasar. Son los tres
  pasos de la CI.
- Si una decisión cambia un contrato o una regla del simulador, escribe antes su ADR. Los ADR
  aceptados no se editan: se sustituyen por otro nuevo.
- Las cifras de la documentación se miden, no se estiman.

## Comandos

En Windows, desde la raíz del proyecto (`config/` y `data/` se buscan relativos a ella):

```powershell
.venv\Scripts\python.exe -m pip install -e ".[dev,api,nube]"  # los tests necesitan los tres
.venv\Scripts\python.exe -m pytest tests/test_servicio.py  # un fichero, mientras trabajas
.venv\Scripts\python.exe -m pytest                         # todo: más de un minuto
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format --check .

.venv\Scripts\python.exe -m simulador.ingesta esios 2026-11-01 2026-11-27
.venv\Scripts\python.exe -m simulador.backtest 2026-10-01 2026-10-31
.venv\Scripts\python.exe -m uvicorn simulador.api.app:crear_app --factory --reload
.venv\Scripts\python.exe -m simulador.api.openapi            # si cambia el contrato de la API
.venv\Scripts\python.exe infra/lambda/empaquetar.py             # el zip de la Lambda de ingesta
```

## Reglas que no se rompen

- **Ninguna estrategia ve datos posteriores al cierre** (12:00 de D-1). Solo recibe la
  `FotoMercado` y la `Bateria`, nunca el almacén. La única excepción es el oráculo, que hace
  trampa a propósito (ADR-0003).
- **Repetir un día da exactamente el mismo resultado.**
- **Un día no son 96 periodos.** Los días de cambio de hora tienen 92 o 100 cuartos, y antes del
  2025-10-01 el mercado era horario. Usa `dominio/calendario.py`, no constantes.
- **Los instantes van en UTC; los días son peninsulares** (Europe/Madrid). El 1 de septiembre
  empieza a las 22:00 UTC del 31 de agosto.
- **Dos backtests solo se comparan con la misma configuración** (`config/simulador.toml`).
- **Los secretos están en `.env`**: no lo leas, no lo muestres y no lo versiones. Tampoco se
  versiona nada de `data/`.

## Arquitectura en corto

- `dominio/` no importa de ningún otro paquete; `estrategias/` solo usa `dominio/`.
- `backtest/servicio.py` (`Peticion` → `lanzar`) es el único montaje de un backtest. La CLI y la
  API traducen y lo llaman; no lo copian.
- Una estrategia nueva se da de alta en `estrategias/registro.py`: la CLI y la API leen de ahí.
- La descarga escribe por el puerto de `ingesta/puertos.py`. Ni ella, ni `dominio/`, ni
  `nube/almacen.py` y `nube/manejador.py` pueden importar pandas: van en el zip de la Lambda
  (ADR-0010). Sus versiones están en `infra/lambda/requirements.txt`.
- En `api/`, los endpoints leen por los puertos de `puertos.py`, no del disco (ADR-0006), y no
  construyen `HTTPException`: dejan subir la excepción y `errores.py` la convierte en
  `{"error": código, "detalle": frase}`.

## Convenciones

- Unidades en el nombre: `precio_eur_mwh`, `potencia_mw`, `beneficio_eur`.
- Docstrings y comentarios explican el porqué, no lo que ya dice el código.
- Python 3.12 con tipos, líneas de 100 como máximo y finales de línea LF.
- Los tests no salen a la red: usan `respx`, `moto` para AWS, carpetas temporales y las ayudas de
  `tests/ayudas.py`.
- Commits estilo `feat: ...`, `docs: ...`, `chore: ...`.

## Dónde mirar

- [docs/diseno-del-proyecto.md](docs/diseno-del-proyecto.md): alcance, fases y control de costes.
- [docs/arquitectura.md](docs/arquitectura.md): diagramas C4 y el motor por dentro.
- [docs/adr/](docs/adr/README.md): por qué las cosas son como son. Léelo antes de proponer cambiarlas.
- [README.md](README.md): uso de la CLI y formato de los datos.
