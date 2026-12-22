# Agente de inventario de Carla

Proyecto en Python para ayudar a Carla, dueña de una tienda de suministros para cafeterías con dos locales, a consultar y actualizar su inventario. Incluye una API REST con FastAPI que persiste los productos en un CSV y un agente conversacional que usa Groq para interpretar solicitudes y llama a la API mediante herramientas. El ciclo del agente está implementado manualmente, sin frameworks de agentes.

## Estructura del proyecto

```text
.
├── agent.py                 # Agente conversacional manual y CLI
├── api/
│   ├── __init__.py
│   └── app.py                # API REST y persistencia del inventario
├── products.csv              # Inventario persistente (se crea si falta)
├── conversation_log.csv      # Registro append-only de eventos del agente
├── .env.example              # Plantilla de configuración local
├── pyproject.toml            # Dependencias y configuración de pytest
├── uv.lock                   # Versiones bloqueadas
└── tests/
    └── test_api.py           # Pruebas de la API
```

## Instalación y configuración

Se requiere Python 3.15 o superior y [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env
```

Edita `.env` y reemplaza `tu_clave_aqui` por tu clave de Groq:

```dotenv
GROQ_API_KEY=tu_clave_real
GROQ_MODEL=openai/gpt-oss-20b
API_URL=http://127.0.0.1:8000
LOW_STOCK_THRESHOLD=10
```

No compartas ni subas `.env` al repositorio. El modelo se puede cambiar con `GROQ_MODEL`; la URL de la API y el umbral de alertas también son configurables.

## Arranque

Abre dos terminales en la raíz del proyecto. Arranca primero la API.

**Terminal 1 — API (primero):**

```bash
uvicorn api.app:app --reload
```

**Terminal 2 — agente:**

```bash
python agent.py
```

Escribe las solicitudes en el prompt `Carla >`. Para cerrar, escribe `salir` o `exit`. También puedes pulsar `Ctrl+C`: para los procesos con `Ctrl+C`, primero el agente y luego la API.

## API REST

La API mantiene `products.csv` en la raíz. Si no existe al iniciar la aplicación, lo crea con seis productos de ejemplo.

| Método | Ruta | Descripción | Respuesta / errores principales |
|---|---|---|---|
| `GET` | `/inventory` | Devuelve todos los productos. | `200 OK` |
| `POST` | `/inventory` | Crea un producto con `name`, `quantity` y `unit`. | `201 Created`; `409` si ya existe un nombre igual sin distinguir mayúsculas; `422` si el body no es válido. |
| `PATCH` | `/inventory/{product_id}` | Ajusta el stock con `{ "delta": número }`. Delta positivo suma; negativo resta. | `200 OK`; `404` si no existe; `400` si el stock quedaría negativo. |
| `GET` | `/inventory/alerts?threshold=10` | Lista productos con cantidad estrictamente menor que el umbral. | `200 OK`; el valor predeterminado se configura con `LOW_STOCK_THRESHOLD` (10 por defecto). |

Los productos tienen los campos `id`, `name`, `quantity` y `unit`. La API escribe los cambios en un archivo temporal y lo sustituye de forma atómica.

## Tools del agente

El agente ofrece las siguientes funciones al modelo. Sus argumentos se validan mediante JSON Schema y cada tool llama al endpoint indicado.

| Tool | Argumentos | Endpoint | Uso |
|---|---|---|---|
| `list_inventory` | Ninguno | `GET /inventory` | Consultar el inventario completo y encontrar el ID de un producto mencionado por nombre. |
| `add_product` | `name: string`, `quantity: number`, `unit: string` | `POST /inventory` | Añadir un producto nuevo. |
| `update_stock` | `product_id: integer`, `delta: number` | `PATCH /inventory/{product_id}` | Registrar entradas o salidas. Para “llegaron X”, delta positivo; para “vendimos X”, delta negativo. Si se menciona un producto sin ID, primero se consulta `list_inventory`. |
| `get_low_stock_alerts` | `threshold: integer` (opcional) | `GET /inventory/alerts` | Consultar los productos por debajo del umbral configurado o del umbral explícito. |

## Bucle del agente

El ciclo está en `run_agent_turn()` de `agent.py`; mantiene `messages` en memoria durante toda la sesión y admite hasta ocho iteraciones para evitar bucles infinitos.

1. **Observar** — añade el mensaje del usuario al historial y al registro (`run_agent_turn()`).
2. **Pensar** — envía al LLM de Groq el historial completo, el prompt del sistema y las tools (`run_agent_turn()`).
3. **Actuar** — si el modelo devuelve `tool_calls`, decodifica sus argumentos y ejecuta cada función contra la API (`run_agent_turn()` y `execute_tool()`).
4. **Actualizar** — agrega cada respuesta como mensaje `role="tool"` vinculado mediante `tool_call_id` (`run_agent_turn()`).
5. **Repetir** — vuelve a pensar con el historial actualizado hasta que el modelo contesta sin tools o se alcanza el límite (`run_agent_turn()`).

`main()` comprueba que la API responde antes de pedir mensajes y presenta la respuesta final con el prefijo `Agente >`.

## Registro de conversación

`conversation_log.csv` se crea en la raíz cuando se registra el primer evento. Se abre en modo append; la cabecera solo se escribe si el archivo no existe o está vacío. Cada fila se fuerza al archivo con `flush()`.

| Columna | Contenido |
|---|---|
| `actor` | `user`, `agent` o `tool` |
| `message` | Texto del usuario o agente, argumentos JSON de una llamada, o resultado de la API. |
| `tool_call` | Nombre de la tool para llamadas y resultados; vacío para mensajes de usuario y respuestas finales. |
| `timestamp` | Fecha y hora ISO 8601 en UTC, por ejemplo `2026-12-22T12:00:00+00:00`. |

## Ejemplo de conversación de varios pasos

En este ejemplo, el agente busca el ID por nombre antes de ajustar el stock. Los resultados concretos dependen del contenido actual del inventario.

```text
Carla > Llegaron 12 bolsas de café arábica.
Agente > Voy a revisar el inventario para localizar el producto.
[tool list_inventory: GET /inventory]
[resultado: encuentra “Cafe arabica” con id 1]
[tool update_stock: PATCH /inventory/1, delta=12]
[resultado: stock actualizado]
Agente > Listo, registré la entrada de 12 bolsas de café arábica.
```

Si un producto no aparece en el inventario, el asistente lo indica y pregunta si Carla quiere crearlo; no lo crea sin confirmación.

## Pruebas

Ejecuta la suite desde la raíz del repositorio:

```bash
uv run pytest
```

Las pruebas de `tests/test_api.py` usan un `products.csv` temporal para no modificar el inventario real.
