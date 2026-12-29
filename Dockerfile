# La API del simulador. Los datos no van dentro: se montan en /data.
#
#   docker build --build-arg COMMIT=$(git describe --always --dirty) -t simulador-api .
#   docker run --rm -p 8000:8000 -v ${PWD}/data:/data simulador-api

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

# config/ se busca relativa a la carpeta de trabajo.
WORKDIR /app

# Primero las dependencias, con un paquete vacio: es lo que mas tarda, y asi solo
# se repite cuando cambia pyproject.toml y no con cada cambio en el codigo.
COPY pyproject.toml README.md LICENSE ./
RUN mkdir -p src/simulador \
    && touch src/simulador/__init__.py \
    && pip install ".[api]"

COPY src ./src
RUN pip install --no-deps --force-reinstall . \
    && rm -rf src
COPY config ./config

# Sin privilegios: si alguien se cuela por la API, no es administrador.
RUN useradd --uid 1000 --no-create-home simulador \
    && mkdir /data \
    && chown simulador /data
USER simulador

# El commit se apunta en cada backtest, y aqui dentro no hay git al que preguntar.
# Va al final para que cambiarlo no rehaga las capas de arriba.
ARG COMMIT=""
ENV DATA_DIR=/data \
    SIMULADOR_COMMIT=$COMMIT

EXPOSE 8000

# Con Python porque la imagen slim no trae curl. urlopen lanza si no es un 2xx.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=2s \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://localhost:8000/salud', timeout=4)"]

CMD ["uvicorn", "simulador.api.app:crear_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
