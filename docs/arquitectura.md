# Arquitectura

Dos vistas del sistema según el modelo [C4](https://c4model.com/): el **contexto** (qué es el
sistema, quién lo usa y con qué se comunica) y los **contenedores** (las piezas que lo forman
y cómo se pasan los datos). Es el estado al acabar la fase 3: todo corre en local. En la
fase 4 los contenedores pasarán a AWS y este documento se actualizará.

## Contexto

```mermaid
flowchart TB
    persona(["<b>Analista</b><br/>prueba estrategias de trading<br/>con una batería virtual"])

    sistema["<b>Simulador del mercado eléctrico</b><br/>descarga precios, simula estrategias<br/>y mide su % de captura"]

    esios[("<b>ESIOS (REE)</b><br/>API con token<br/>indicador 600: precio spot")]
    redata[("<b>REData (REE)</b><br/>API sin token<br/>precios de mercado")]
    omie[("<b>OMIE</b><br/>operador del mercado<br/>ficheros de precios marginales")]

    persona -- "lanza descargas y backtests,<br/>lee el informe y usa la API" --> sistema
    sistema -- "precios de cada día<br/>(fuente del simulador, ADR-0002)" --> esios
    sistema -- "precios de cada día<br/>(segunda fuente)" --> redata
    sistema -- "precios de cada día<br/>(referencia para validar)" --> omie

    classDef externo fill:#eee,stroke:#888,color:#333
    class esios,redata,omie externo
```

| Elemento | Qué es | Relación |
| --- | --- | --- |
| Analista | Quien usa el simulador: descarga datos, lanza backtests y lee el informe | Usa la línea de comandos, la API y el notebook |
| Simulador | Este proyecto | — |
| ESIOS | API de REE con el precio spot (indicador 600). Necesita token | Fuente de los precios del simulador |
| REData | API pública de REE, sin token | Segunda fuente, para comparar |
| OMIE | El operador del mercado. No tiene API: publica ficheros | La referencia con la que se validan las otras dos |

En fases posteriores se añaden ENTSO-E (precios europeos) y Open-Meteo (meteorología), y en la
fase 5 un panel para ver los resultados en vivo.

## Contenedores

```mermaid
flowchart LR
    persona(["<b>Analista</b>"])

    subgraph sistema["Simulador del mercado eléctrico"]
        direction LR
        ingesta["<b>Ingesta</b><br/>CLI simulador-ingesta<br/><i>Python, httpx</i><br/>descarga, normaliza<br/>y valida con OMIE"]
        almacen[("<b>Almacén</b><br/>data/canonico/*.parquet<br/>un fichero por día<br/>data/bruto/ respuestas tal cual")]
        motor["<b>Motor de backtest</b><br/>CLI simulador-backtest<br/><i>Python, SciPy</i><br/>foto → estrategias → liquidación"]
        config[/"<b>Configuración</b><br/>config/simulador.toml<br/>parámetros de la batería"/]
        resultados[("<b>Resultados</b><br/>data/resultados/&lt;ejecución&gt;/<br/>días, periodos, ejecución")]
        api["<b>API</b><br/>uvicorn o contenedor Docker<br/><i>Python, FastAPI</i><br/>sirve datos y lanza backtests"]
        informe["<b>Informe</b><br/>notebooks/informe-fase-2.ipynb<br/><i>Jupyter, matplotlib</i><br/>métricas y gráficos"]
    end

    esios[("ESIOS")]
    redata[("REData")]
    omie[("OMIE")]

    esios & redata & omie -- "HTTPS" --> ingesta
    ingesta -- "escribe un Parquet<br/>por fuente y día" --> almacen
    almacen -- "Almacen.precios_del_dia:<br/>precios sobre el calendario" --> motor
    config -- "leer_configuracion" --> motor
    motor -- "escribe" --> resultados
    resultados -- "cargar + metricas" --> informe
    almacen -- "precios" --> api
    config -- "topes y batería" --> api
    api -- "lanza:<br/>servicio.lanzar" --> motor
    resultados -- "ejecuciones + métricas" --> api
    persona -- "HTTP" --> api
    persona -- "lanza" --> ingesta
    persona -- "lanza" --> motor
    persona -- "lee" --> informe

    classDef externo fill:#eee,stroke:#888,color:#333
    class esios,redata,omie externo
```

| Contenedor | Tecnología | Responsabilidad |
| --- | --- | --- |
| Ingesta | Python, httpx, pydantic | Un cliente por fuente. Convierte todo al modelo canónico en UTC y cruza REData y ESIOS con OMIE |
| Almacén | Parquet en disco | Un fichero por fuente, serie y día, más las respuestas en bruto para poder reprocesar |
| Configuración | TOML en Git | Las reglas de la batería (ADR-0004), que forman parte de los resultados, y los topes de la API, que no |
| Motor de backtest | Python, SciPy (HiGHS) | Construye la foto al cierre (ADR-0003), pide su programa a cada estrategia, lo valida y lo liquida |
| Resultados | Parquet y JSON en disco | Una carpeta por ejecución, que nunca se pisa |
| API | Python, FastAPI, Docker | Sirve precios, estrategias y resultados, y lanza backtests cortos con el mismo código que la CLI (ADR-0005). Lee por puertos, no del disco (ADR-0006). [Su contrato](api/README.md) |
| Informe | Jupyter, matplotlib | Lee una ejecución, calcula las métricas y dibuja |

## Dentro del motor

El motor es donde viven las reglas del juego. Lo que recibe una estrategia está limitado a
propósito: solo la foto del mercado al cierre y la batería, sin acceso al almacén.

```mermaid
flowchart LR
    almacen[("Almacén")] --> leer["LectorConCache<br/>cada día se lee una vez"]
    leer --> foto["foto_del_dia<br/>precios hasta D-1<br/>calendario de D"]
    leer --> reales["precios reales de D"]
    leer -. "la trampa declarada<br/>(ADR-0003)" .-> oraculo
    foto --> estrategias["Estrategias<br/>persistencia · horario fijo · reposo"]
    foto --> oraculo["Oráculo"]
    estrategias --> programa["Programa<br/>una orden por periodo"]
    oraculo --> programa
    programa --> bateria["Bateria.comprobar<br/>¿cumple las reglas?<br/>(ADR-0004)"]
    bateria --> liquidar["liquidar"]
    reales --> liquidar
    liquidar --> resultados[("Resultados")]
```

Las decisiones que explican esta forma están en los [ADR](adr/):

- [ADR-0001](adr/0001-medir-por-porcentaje-de-captura.md): por qué el oráculo pasa por el mismo camino que el resto.
- [ADR-0002](adr/0002-esios-como-fuente-de-precios-del-simulador.md): por qué ESIOS es la fuente y OMIE la referencia.
- [ADR-0003](adr/0003-foto-de-mercado-congelada-al-cierre.md): por qué las estrategias solo ven la foto.
- [ADR-0004](adr/0004-modelo-de-bateria-y-programa.md): las reglas de la batería.
