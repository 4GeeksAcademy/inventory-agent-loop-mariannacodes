"""Agente manual de inventario para la tienda de Carla; no usa frameworks de agentes."""

import json
import csv
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from openai import OpenAI


load_dotenv()
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
MAX_ITERATIONS = 8
CONVERSATION_LOG = Path(__file__).resolve().parent / "conversation_log.csv"
LOG_FIELDS = ("actor", "message", "tool_call", "timestamp")

SYSTEM_PROMPT = """Eres el asistente de inventario de Carla, dueña de una tienda de suministros para cafeterías con dos locales.
Responde siempre en español, de forma breve, clara, conversacional y amable. Nunca inventes productos, cantidades ni resultados: consulta la API antes de responder sobre el inventario o confirmar cambios.
Si el usuario menciona un producto sin proporcionar su ID, primero llama a list_inventory y usa el ID encontrado. Si el producto no existe, dilo claramente y pregunta si quiere crearlo; no lo crees sin que lo solicite.
Para registrar entradas y salidas utiliza update_stock con el signo correcto: las unidades que llegaron son un delta positivo y las unidades vendidas son un delta negativo.
Explica los errores de la API de forma sencilla y no afirmes que una operación tuvo éxito si la API la rechazó."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_inventory",
            "description": "Consulta todos los productos y sus cantidades actuales. Si el usuario nombra un producto sin ID, debes llamar primero a esta función para encontrar su ID antes de actualizarlo.",
            "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_product",
            "description": "Crea un producto nuevo. Antes de agregarlo, consulta list_inventory si hace falta comprobar que no exista ya. Si el usuario nombra un producto sin ID, primero llama a list_inventory para encontrar su ID (o verificar que no existe).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Nombre del producto"},
                    "quantity": {"type": "number", "description": "Cantidad inicial, debe ser igual o mayor que cero"},
                    "unit": {"type": "string", "description": "Unidad de medida"},
                },
                "required": ["name", "quantity", "unit"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_stock",
            "description": "Ajusta el stock de un producto identificado por ID. Para 'llegaron X' usa delta positivo (+X); para 'vendimos X' usa delta negativo (-X). Si el usuario nombra el producto sin ID, primero llama a list_inventory para encontrar el ID. No inventes IDs ni cantidades.",
            "parameters": {
                "type": "object",
                "properties": {
                    "product_id": {"type": "integer", "description": "ID existente del producto"},
                    "delta": {"type": "number", "description": "Cambio de stock: positivo para entradas/llegadas, negativo para salidas/ventas"},
                },
                "required": ["product_id", "delta"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_low_stock_alerts",
            "description": "Consulta productos cuyo stock está por debajo del umbral indicado; si no se indica, la API usa LOW_STOCK_THRESHOLD. Si el usuario nombra un producto sin ID, primero llama a list_inventory para encontrarlo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "threshold": {"type": "integer", "description": "Umbral opcional; devuelve productos con cantidad estrictamente menor que este valor"},
                },
                "required": [],
                "additionalProperties": False,
            },
        },
    },
]

TOOL_FUNCTIONS = {tool["function"]["name"] for tool in TOOLS}


def log_event(actor: str, message: str, tool_call: str = "") -> None:
    """Añade un evento al CSV, crea cabecera solo para un archivo nuevo/vacío y fuerza escritura."""
    file_exists_and_has_content = CONVERSATION_LOG.exists() and CONVERSATION_LOG.stat().st_size > 0
    with CONVERSATION_LOG.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=LOG_FIELDS)
        if not file_exists_and_has_content:
            writer.writeheader()
        writer.writerow(
            {
                "actor": actor,
                "message": message,
                "tool_call": tool_call,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )
        file.flush()


def execute_tool(name: str, arguments: dict[str, Any], client: httpx.Client) -> str:
    """Ejecuta una herramienta contra la API y devuelve siempre un resultado textual."""
    try:
        if name not in TOOL_FUNCTIONS:
            return json.dumps({"error": f"Herramienta desconocida: {name}"}, ensure_ascii=False)

        if name == "list_inventory":
            response = client.get(f"{API_URL}/inventory")
        elif name == "add_product":
            response = client.post(f"{API_URL}/inventory", json=arguments)
        elif name == "update_stock":
            product_id = arguments["product_id"]
            response = client.patch(f"{API_URL}/inventory/{product_id}", json={"delta": arguments["delta"]})
        else:  # get_low_stock_alerts
            response = client.get(f"{API_URL}/inventory/alerts", params=arguments)

        try:
            payload = response.json()
        except ValueError:
            payload = response.text
        if response.is_error:
            return json.dumps(
                {"error": f"La API respondió con estado {response.status_code}", "detail": payload},
                ensure_ascii=False,
            )
        return json.dumps(payload, ensure_ascii=False)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        return json.dumps({"error": f"No se pudo completar la operación: {exc}"}, ensure_ascii=False)


def run_agent_turn(user_message: str, messages: list[dict[str, Any]], api_client: httpx.Client) -> str:
    """Añade el turno del usuario, ejecuta el ciclo manual y devuelve la respuesta final."""
    if not GROQ_API_KEY:
        raise RuntimeError("Falta GROQ_API_KEY. Configúrala en el archivo .env.")

    llm_client = OpenAI(
        api_key=GROQ_API_KEY,
        base_url="https://api.groq.com/openai/v1",
    )

    # OBSERVAR: añade el mensaje del usuario al historial de la sesión.
    messages.append({"role": "user", "content": user_message})
    log_event("user", user_message)

    for _ in range(MAX_ITERATIONS):
        # PENSAR: envía al LLM el historial completo y las herramientas disponibles.
        completion = llm_client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, *messages],
            tools=TOOLS,
            tool_choice="auto",
        )
        assistant_message = completion.choices[0].message
        assistant_entry: dict[str, Any] = {
            "role": "assistant",
            "content": assistant_message.content,
        }
        if assistant_message.tool_calls:
            assistant_entry["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.function.name, "arguments": call.function.arguments},
                }
                for call in assistant_message.tool_calls
            ]
        messages.append(assistant_entry)

        # ACTUAR: ejecuta cada llamada a herramienta mediante la API REST.
        if assistant_message.tool_calls:
            for tool_call in assistant_message.tool_calls:
                tool_name = tool_call.function.name
                raw_arguments = tool_call.function.arguments or "{}"
                try:
                    arguments = json.loads(raw_arguments)
                    if not isinstance(arguments, dict):
                        raise ValueError("Los argumentos de la herramienta deben ser un objeto JSON")
                    arguments_json = json.dumps(arguments, ensure_ascii=False)
                    result = execute_tool(tool_name, arguments, api_client)
                except (json.JSONDecodeError, TypeError, ValueError) as exc:
                    arguments_json = raw_arguments
                    result = json.dumps({"error": f"Argumentos inválidos para la herramienta: {exc}"}, ensure_ascii=False)

                log_event("agent", arguments_json, tool_name)
                log_event("tool", result, tool_name)

                # ACTUALIZAR: registra el resultado, enlazado al tool_call_id correspondiente.
                messages.append(
                    {"role": "tool", "tool_call_id": tool_call.id, "content": result}
                )
            # REPETIR: vuelve a pensar con las respuestas de las herramientas en el historial.
            continue

        # Respuesta final del LLM, sin tool_calls.
        final_answer = assistant_message.content or "No pude generar una respuesta. ¿Puedes intentarlo de nuevo?"
        log_event("agent", final_answer)
        return final_answer

    final_answer = "No pude completar la solicitud tras varias consultas. ¿Puedes reformularla o intentarlo de nuevo?"
    log_event("agent", final_answer)
    return final_answer


def main() -> None:
    """Comprueba la API y ejecuta la interfaz conversacional de terminal."""
    messages: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=10.0) as api_client:
            try:
                health_response = api_client.get(f"{API_URL}/inventory")
                health_response.raise_for_status()
            except httpx.HTTPError:
                print("La API no está en marcha. Arráncala con: uvicorn api.app:app --reload")
                return

            while True:
                try:
                    user_message = input("Carla > ")
                except EOFError:
                    print()
                    break
                if user_message.strip().casefold() in {"salir", "exit"}:
                    break
                if not user_message.strip():
                    continue
                try:
                    answer = run_agent_turn(user_message, messages, api_client)
                    print(f"Agente > {answer}")
                except Exception as exc:
                    print(f"Agente > No pude completar la solicitud: {exc}")
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
        sys.exit(0)
