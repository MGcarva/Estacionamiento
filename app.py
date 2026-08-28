"""
Sistema de estacionamiento — backend Flask
--------------------------------------------
Expone 4 endpoints que usa la interfaz web (static/index.html):

  POST /api/ingreso   { "patente": "ABCD12" }  -> registra la hora de entrada
  POST /api/salida     { "patente": "ABCD12" }  -> calcula el valor y cierra el registro
  GET  /api/activos                             -> lista de autos dentro + disponibilidad
  GET  /api/disponibilidad                       -> solo el conteo de lugares libres

La tarifa se cobra por minuto, redondeando cualquier fracción de
segundo hacia arriba (61 segundos = se cobran 2 minutos), con un
mínimo de 1 minuto aunque el auto haya estado adentro solo unos
segundos. Ajusta calcular_minutos() si la regla de cobro cambia.

La disponibilidad NO se guarda en una columna aparte: se calcula
contando cuántos registros de la tabla `estacionamientos` están en
estado 'activo' ahora mismo, y restándolo a CAPACIDAD_TOTAL. Así
nunca se puede desincronizar el número mostrado del dato real.
"""

import math
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from supabase import Client, create_client

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_KEY")  # service_role key: solo vive en el servidor
TARIFA_MINUTO = float(os.getenv("TARIFA_MINUTO", "30"))  # $30 por minuto por defecto
CAPACIDAD_TOTAL = int(os.getenv("CAPACIDAD_TOTAL", "20"))  # cantidad de lugares del estacionamiento

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError(
        "Faltan SUPABASE_URL o SUPABASE_SERVICE_KEY. Revisa tu archivo .env"
    )

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

app = Flask(__name__, static_folder="static", static_url_path="")


def normalizar_patente(patente: str) -> str:
    """Quita espacios y deja la patente en mayúsculas, así 'abc123' y 'ABC 123' son la misma."""
    return patente.strip().upper().replace(" ", "").replace("-", "")


def calcular_minutos(hora_ingreso: datetime, hora_salida: datetime) -> int:
    """Redondea la permanencia hacia arriba: cualquier fracción de minuto cuenta como minuto completo."""
    segundos = (hora_salida - hora_ingreso).total_seconds()
    minutos = math.ceil(segundos / 60)
    return max(minutos, 1)  # cobro mínimo: 1 minuto, aunque el auto haya estado 5 segundos


def contar_ocupados() -> int:
    """Cuenta cuántos autos están adentro ahora mismo (estado = 'activo')."""
    resultado = (
        supabase.table("estacionamientos")
        .select("id", count="exact")
        .eq("estado", "activo")
        .execute()
    )
    return resultado.count or 0


# ---------------------------------------------------------------
# Servir el frontend (index.html, style.css, script.js)
# ---------------------------------------------------------------
@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---------------------------------------------------------------
# Ingreso: se anota la patente y queda registrada la hora actual
# ---------------------------------------------------------------
@app.route("/api/ingreso", methods=["POST"])
def ingreso():
    body = request.get_json(silent=True) or {}
    patente = normalizar_patente(body.get("patente", ""))

    if not patente:
        return jsonify({"error": "Debes indicar la patente"}), 400

    # ¿ya hay un ingreso activo con esta patente? (evita doble ingreso del mismo auto)
    existente = (
        supabase.table("estacionamientos")
        .select("id, hora_ingreso")
        .eq("patente", patente)
        .eq("estado", "activo")
        .execute()
    )
    if existente.data:
        return jsonify({
            "error": f"La patente {patente} ya tiene un ingreso activo desde "
                     f"{existente.data[0]['hora_ingreso']}"
        }), 409

    # ¿queda algún lugar libre?
    ocupados_antes = contar_ocupados()
    if ocupados_antes >= CAPACIDAD_TOTAL:
        return jsonify({
            "error": f"El estacionamiento está lleno ({CAPACIDAD_TOTAL}/{CAPACIDAD_TOTAL} lugares ocupados)"
        }), 409

    nuevo = (
        supabase.table("estacionamientos")
        .insert({
            "patente": patente,
            "hora_ingreso": datetime.now(timezone.utc).isoformat(),
            "tarifa_minuto": TARIFA_MINUTO,
            "estado": "activo",
        })
        .execute()
    )

    respuesta = nuevo.data[0]
    respuesta["disponibles"] = CAPACIDAD_TOTAL - (ocupados_antes + 1)
    respuesta["capacidad"] = CAPACIDAD_TOTAL

    return jsonify(respuesta), 201


# ---------------------------------------------------------------
# Salida: se vuelve a anotar la patente, se calcula y se cobra
# ---------------------------------------------------------------
@app.route("/api/salida", methods=["POST"])
def salida():
    body = request.get_json(silent=True) or {}
    patente = normalizar_patente(body.get("patente", ""))

    if not patente:
        return jsonify({"error": "Debes indicar la patente"}), 400

    activo = (
        supabase.table("estacionamientos")
        .select("*")
        .eq("patente", patente)
        .eq("estado", "activo")
        .execute()
    )

    if not activo.data:
        return jsonify({
            "error": f"No hay ningún ingreso activo para la patente {patente}"
        }), 404

    registro = activo.data[0]
    hora_ingreso = datetime.fromisoformat(registro["hora_ingreso"])
    hora_salida = datetime.now(timezone.utc)

    minutos = calcular_minutos(hora_ingreso, hora_salida)
    valor = minutos * float(registro["tarifa_minuto"])

    actualizado = (
        supabase.table("estacionamientos")
        .update({
            "hora_salida": hora_salida.isoformat(),
            "minutos_cobrados": minutos,
            "valor_cobrado": valor,
            "estado": "finalizado",
        })
        .eq("id", registro["id"])
        .execute()
    )

    return jsonify({
        **actualizado.data[0],
        "capacidad": CAPACIDAD_TOTAL,
        "disponibles": CAPACIDAD_TOTAL - contar_ocupados(),
    }), 200


# ---------------------------------------------------------------
# Lista de autos actualmente dentro + disponibilidad
# ---------------------------------------------------------------
@app.route("/api/activos", methods=["GET"])
def activos():
    resultado = (
        supabase.table("estacionamientos")
        .select("*")
        .eq("estado", "activo")
        .order("hora_ingreso", desc=False)
        .execute()
    )
    ocupados = len(resultado.data)
    return jsonify({
        "vehiculos": resultado.data,
        "capacidad": CAPACIDAD_TOTAL,
        "ocupados": ocupados,
        "disponibles": max(CAPACIDAD_TOTAL - ocupados, 0),
    }), 200


# ---------------------------------------------------------------
# Solo el conteo de disponibilidad (más liviano si no necesitas la lista)
# ---------------------------------------------------------------
@app.route("/api/disponibilidad", methods=["GET"])
def disponibilidad():
    ocupados = contar_ocupados()
    return jsonify({
        "capacidad": CAPACIDAD_TOTAL,
        "ocupados": ocupados,
        "disponibles": max(CAPACIDAD_TOTAL - ocupados, 0),
    }), 200


if __name__ == "__main__":
    app.run(debug=True, port=int(os.getenv("PORT", 5000)))
