"""
Sistema de estacionamiento — backend Flask
--------------------------------------------
Expone estos endpoints que usa la interfaz web (static/index.html):

  POST /api/ingreso   { "patente": "ABCD12" }  -> registra la hora de entrada
  POST /api/salida     { "patente": "ABCD12" }  -> calcula el valor y cierra el registro
  GET  /api/activos                             -> lista de autos dentro + disponibilidad
  GET  /api/disponibilidad                       -> solo el conteo de lugares libres
  GET  /api/reporte?desde=YYYY-MM-DD&hasta=YYYY-MM-DD -> descarga un Excel con el detalle

La tarifa se cobra por minuto, redondeando cualquier fracción de
segundo hacia arriba (61 segundos = se cobran 2 minutos), con un
mínimo de 1 minuto aunque el auto haya estado adentro solo unos
segundos. Ajusta calcular_minutos() si la regla de cobro cambia.

La disponibilidad NO se guarda en una columna aparte: se calcula
contando cuántos registros de la tabla `estacionamientos` están en
estado 'activo' ahora mismo, y restándolo a CAPACIDAD_TOTAL. Así
nunca se puede desincronizar el número mostrado del dato real.

Todo el sitio (frontend + API) queda detrás de HTTP Basic Auth con un
usuario/clave compartidos (APP_USERNAME / APP_PASSWORD), ya que expone
operaciones que mueven dinero real.
"""

import logging
import math
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from functools import wraps
from io import BytesIO
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request, send_file, send_from_directory
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from postgrest.exceptions import APIError
from supabase import Client, create_client

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_KEY")  # service_role key: solo vive en el servidor
TARIFA_MINUTO = float(os.getenv("TARIFA_MINUTO", "30"))  # $30 por minuto por defecto
CAPACIDAD_TOTAL = int(os.getenv("CAPACIDAD_TOTAL", "20"))  # cantidad de lugares del estacionamiento
ZONA_HORARIA = ZoneInfo(os.getenv("TIMEZONE", "America/Santiago"))  # para interpretar los rangos del reporte

APP_USERNAME = os.getenv("APP_USERNAME", "admin")
APP_PASSWORD = os.getenv("APP_PASSWORD")  # clave compartida para entrar al sistema

MAX_INTENTOS_FALLIDOS = 5
BLOQUEO_MINUTOS = 10

if not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError(
        "Faltan SUPABASE_URL o SUPABASE_SERVICE_KEY. Revisa tu archivo .env"
    )

if not APP_PASSWORD:
    raise RuntimeError("Falta APP_PASSWORD. Revisa tu archivo .env")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("estacionamiento")

app = Flask(__name__, static_folder="static", static_url_path="")


# ---------------------------------------------------------------
# Protección contra fuerza bruta: 5 intentos fallidos bloquean la IP
# por 10 minutos. Se guarda en memoria (alcanza para un solo proceso
# como este; se reinicia si el servidor se reinicia).
# ---------------------------------------------------------------
_intentos_lock = threading.Lock()
_intentos_fallidos: dict[str, dict] = {}  # ip -> {"conteo": int, "bloqueado_hasta": datetime | None}


def _obtener_bloqueo(ip: str) -> datetime | None:
    """Si la IP está bloqueada devuelve hasta cuándo; si el bloqueo ya venció, lo limpia."""
    with _intentos_lock:
        estado = _intentos_fallidos.get(ip)
        if not estado or not estado["bloqueado_hasta"]:
            return None
        if datetime.now(timezone.utc) >= estado["bloqueado_hasta"]:
            del _intentos_fallidos[ip]
            return None
        return estado["bloqueado_hasta"]


def _registrar_intento_fallido(ip: str) -> None:
    with _intentos_lock:
        estado = _intentos_fallidos.setdefault(ip, {"conteo": 0, "bloqueado_hasta": None})
        estado["conteo"] += 1
        if estado["conteo"] >= MAX_INTENTOS_FALLIDOS:
            estado["bloqueado_hasta"] = datetime.now(timezone.utc) + timedelta(minutes=BLOQUEO_MINUTOS)
            logger.warning(f"IP {ip} bloqueada {BLOQUEO_MINUTOS} min por {estado['conteo']} intentos fallidos")


def _limpiar_intentos(ip: str) -> None:
    with _intentos_lock:
        _intentos_fallidos.pop(ip, None)


# ---------------------------------------------------------------
# Autenticación: todo el sitio queda detrás de un usuario/clave
# compartidos, porque las acciones mueven dinero real.
# ---------------------------------------------------------------
@app.before_request
def exigir_autenticacion():
    ip = request.remote_addr or "desconocida"

    bloqueado_hasta = _obtener_bloqueo(ip)
    if bloqueado_hasta:
        segundos_restantes = max(int((bloqueado_hasta - datetime.now(timezone.utc)).total_seconds()), 1)
        return Response(
            f"Demasiados intentos fallidos. Intenta de nuevo en {math.ceil(segundos_restantes / 60)} minutos.",
            429,
            {"Retry-After": str(segundos_restantes)},
        )

    auth = request.authorization
    credenciales_ok = (
        auth
        and secrets.compare_digest(auth.username, APP_USERNAME)
        and secrets.compare_digest(auth.password, APP_PASSWORD)
    )
    if not credenciales_ok:
        # Solo cuenta como intento fallido si mandó credenciales incorrectas;
        # la primera petición sin header Authorization (antes de que el
        # navegador muestre el diálogo) no debe consumir intentos.
        if auth is not None:
            _registrar_intento_fallido(ip)
        return Response(
            "Acceso no autorizado",
            401,
            {"WWW-Authenticate": 'Basic realm="Estacionamiento"'},
        )

    _limpiar_intentos(ip)


# ---------------------------------------------------------------
# Envuelve cada endpoint para que una caída de Supabase (red, API)
# devuelva un mensaje claro en vez de un 500 crudo.
# ---------------------------------------------------------------
def manejar_errores_db(f):
    @wraps(f)
    def decorador(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except (APIError, httpx.HTTPError) as error:
            logger.error(f"Error de conexión con Supabase en {f.__name__}: {error}")
            return jsonify({
                "error": "No se pudo conectar con la base de datos. Intenta de nuevo en unos segundos."
            }), 503
        except Exception as error:
            logger.error(f"Error inesperado en {f.__name__}: {error}", exc_info=True)
            return jsonify({"error": "Ocurrió un error inesperado. Intenta de nuevo."}), 500

    return decorador


def normalizar_patente(patente: str) -> str:
    """Quita espacios y deja la patente en mayúsculas, así 'abc123' y 'ABC 123' son la misma."""
    return patente.strip().upper().replace(" ", "").replace("-", "")


def calcular_minutos(hora_ingreso: datetime, hora_salida: datetime) -> int:
    """Redondea la permanencia hacia arriba: cualquier fracción de minuto cuenta como minuto completo."""
    segundos = (hora_salida - hora_ingreso).total_seconds()
    minutos = math.ceil(segundos / 60)
    return max(minutos, 1)  # cobro mínimo: 1 minuto, aunque el auto haya estado 5 segundos


def formatear_para_excel(valor_iso: str | None):
    """Convierte un timestamp ISO en UTC a hora local sin tz (openpyxl no acepta datetimes con tz)."""
    if not valor_iso:
        return None
    return datetime.fromisoformat(valor_iso).astimezone(ZONA_HORARIA).replace(tzinfo=None)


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
@manejar_errores_db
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

    logger.info(f"INGRESO patente={patente} hora_ingreso={respuesta['hora_ingreso']}")

    return jsonify(respuesta), 201


# ---------------------------------------------------------------
# Salida: se vuelve a anotar la patente, se calcula y se cobra
# ---------------------------------------------------------------
@app.route("/api/salida", methods=["POST"])
@manejar_errores_db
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

    logger.info(f"SALIDA patente={patente} minutos_cobrados={minutos} valor_cobrado={valor}")

    return jsonify({
        **actualizado.data[0],
        "capacidad": CAPACIDAD_TOTAL,
        "disponibles": CAPACIDAD_TOTAL - contar_ocupados(),
    }), 200


# ---------------------------------------------------------------
# Corrige la patente de un vehículo activo (typo al ingresarlo).
# Solo se puede editar mientras siga activo: una vez que salió, el
# registro pasa a ser historial y no se toca.
# ---------------------------------------------------------------
@app.route("/api/activos/<int:id>", methods=["PATCH"])
@manejar_errores_db
def editar_activo(id):
    body = request.get_json(silent=True) or {}
    nueva_patente = normalizar_patente(body.get("patente", ""))

    if not nueva_patente:
        return jsonify({"error": "Debes indicar la patente"}), 400

    registro = (
        supabase.table("estacionamientos")
        .select("id, estado")
        .eq("id", id)
        .execute()
    )
    if not registro.data:
        return jsonify({"error": "No existe ese registro"}), 404
    if registro.data[0]["estado"] != "activo":
        return jsonify({"error": "Solo se puede corregir la patente de un vehículo activo"}), 409

    duplicado = (
        supabase.table("estacionamientos")
        .select("id")
        .eq("patente", nueva_patente)
        .eq("estado", "activo")
        .neq("id", id)
        .execute()
    )
    if duplicado.data:
        return jsonify({"error": f"Ya hay un vehículo activo con la patente {nueva_patente}"}), 409

    actualizado = (
        supabase.table("estacionamientos")
        .update({"patente": nueva_patente})
        .eq("id", id)
        .execute()
    )

    logger.info(f"EDITAR id={id} patente_nueva={nueva_patente}")

    return jsonify(actualizado.data[0]), 200


# ---------------------------------------------------------------
# Anula un ingreso activo mal registrado: como nunca se cobró, se
# elimina el registro (no queda como "finalizado" con valor $0, que
# ensuciaría el reporte) y el lugar queda libre de inmediato.
# ---------------------------------------------------------------
@app.route("/api/activos/<int:id>", methods=["DELETE"])
@manejar_errores_db
def cancelar_activo(id):
    registro = (
        supabase.table("estacionamientos")
        .select("id, estado, patente")
        .eq("id", id)
        .execute()
    )
    if not registro.data:
        return jsonify({"error": "No existe ese registro"}), 404
    if registro.data[0]["estado"] != "activo":
        return jsonify({"error": "Solo se puede anular un vehículo activo"}), 409

    supabase.table("estacionamientos").delete().eq("id", id).execute()

    logger.info(f"ANULAR id={id} patente={registro.data[0]['patente']}")

    return jsonify({
        "capacidad": CAPACIDAD_TOTAL,
        "disponibles": CAPACIDAD_TOTAL - contar_ocupados(),
    }), 200


# ---------------------------------------------------------------
# Lista de autos actualmente dentro + disponibilidad
# ---------------------------------------------------------------
@app.route("/api/activos", methods=["GET"])
@manejar_errores_db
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
@manejar_errores_db
def disponibilidad():
    ocupados = contar_ocupados()
    return jsonify({
        "capacidad": CAPACIDAD_TOTAL,
        "ocupados": ocupados,
        "disponibles": max(CAPACIDAD_TOTAL - ocupados, 0),
    }), 200


# ---------------------------------------------------------------
# Reporte en Excel: todos los registros cuyo ingreso cae dentro del
# rango de fechas (calendario de ZONA_HORARIA), sea que ya hayan
# salido o sigan activos.
# ---------------------------------------------------------------
@app.route("/api/reporte", methods=["GET"])
@manejar_errores_db
def reporte():
    desde = request.args.get("desde", "")
    hasta = request.args.get("hasta", "")

    try:
        desde_dt = datetime.fromisoformat(desde).replace(tzinfo=ZONA_HORARIA)
        # "hasta" es un día completo: el límite real es el inicio del día siguiente
        hasta_dt = datetime.fromisoformat(hasta).replace(tzinfo=ZONA_HORARIA) + timedelta(days=1)
    except ValueError:
        return jsonify({"error": "Indica 'desde' y 'hasta' con formato YYYY-MM-DD"}), 400

    if hasta_dt <= desde_dt:
        return jsonify({"error": "'hasta' debe ser igual o posterior a 'desde'"}), 400

    resultado = (
        supabase.table("estacionamientos")
        .select("*")
        .gte("hora_ingreso", desde_dt.astimezone(timezone.utc).isoformat())
        .lt("hora_ingreso", hasta_dt.astimezone(timezone.utc).isoformat())
        .order("hora_ingreso")
        .execute()
    )

    libro = Workbook()
    hoja = libro.active
    hoja.title = "Estacionamiento"

    encabezados = ["Patente", "Hora de ingreso", "Hora de salida", "Minutos cobrados", "Valor cobrado", "Estado"]
    hoja.append(encabezados)
    for columna, encabezado in enumerate(encabezados, start=1):
        hoja.column_dimensions[get_column_letter(columna)].width = max(len(encabezado) + 2, 15)

    for registro in resultado.data:
        hoja.append([
            registro["patente"],
            formatear_para_excel(registro["hora_ingreso"]),
            formatear_para_excel(registro["hora_salida"]),
            registro["minutos_cobrados"],
            registro["valor_cobrado"],
            registro["estado"],
        ])

    buffer = BytesIO()
    libro.save(buffer)
    buffer.seek(0)

    logger.info(f"REPORTE desde={desde} hasta={hasta} filas={len(resultado.data)}")

    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"reporte_estacionamiento_{desde}_a_{hasta}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


if __name__ == "__main__":
    app.run(debug=True, port=int(os.getenv("PORT", 5000)))
