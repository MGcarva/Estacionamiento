# Prompt maestro — Sistema de Estacionamiento (Claude Code)

## Contexto del proyecto

Estoy automatizando el sistema de estacionamiento de un cliente. Hoy funciona
100% manual: el estacionamiento entrega un papel al llegar el auto y anota la
hora en un cuaderno; al salir, anota de nuevo y calcula el cobro a mano.

El nuevo sistema reemplaza el cuaderno: el operador anota la patente al
ingreso (se guarda la hora automáticamente) y vuelve a anotar la misma
patente al salir (el sistema calcula el cobro solo).

**Regla de cobro:** tarifa fija de $30 por minuto, redondeando cualquier
fracción de minuto hacia arriba, con un mínimo de 1 minuto cobrado.

## Stack

- **Base de datos:** Supabase (PostgreSQL)
- **Backend:** Python + Flask + `supabase-py`
- **Frontend:** HTML + CSS + JS vanilla (sin frameworks), servido por el
  mismo Flask desde `static/`

## Estado actual — ya está construido

La carpeta del proyecto ya tiene estos archivos, no los reescribas desde
cero, revísalos primero:

```
estacionamiento/
├── app.py              # Backend Flask: /api/ingreso, /api/salida, /api/activos
├── schema.sql           # Tabla `estacionamientos` para correr en Supabase SQL Editor
├── requirements.txt      # flask, supabase, python-dotenv
├── .env.example          # Plantilla de credenciales (falta crear el .env real)
└── static/
    ├── index.html         # Formularios de ingreso y salida + tabla de activos
    ├── style.css
    └── script.js           # Llama a la API con fetch()
```

Lógica clave que ya está implementada en `app.py`:
- `normalizar_patente()`: mayúsculas, sin espacios ni guiones.
- `calcular_minutos()`: redondea hacia arriba, mínimo 1 minuto.
- `contar_ocupados()`: cuenta autos con `estado = 'activo'` para calcular
  disponibilidad al vuelo (no se guarda en una columna, se calcula siempre
  desde la tabla real).
- Bloqueo de doble ingreso: no se puede registrar una patente que ya
  tiene un ingreso activo (hay un índice único en Postgres que lo refuerza:
  `idx_una_patente_activa`, filtrado por `estado = 'activo'`).
- Bloqueo por estacionamiento lleno: `CAPACIDAD_TOTAL` (20 por defecto,
  configurable en `.env`) — si ya no quedan lugares, `/api/ingreso`
  responde 409 y no crea el registro.
- El backend usa la `service_role key` de Supabase (llave maestra, nunca
  la `anon key`), así que RLS está activado en la tabla pero sin policies
  públicas: solo el backend puede leer/escribir.

## Lo que necesito que hagas

1. **Revisa el código existente** (`app.py`, `schema.sql`, `static/*`) antes
   de tocar nada, para entender las convenciones ya usadas (nombres de
   columnas, comentarios en español, formato de respuestas JSON).

2. **Prepara el entorno local:**
   - Crea un entorno virtual e instala `requirements.txt`.
   - Si no existe `.env`, cópialo desde `.env.example` y avísame qué datos
     de Supabase (`SUPABASE_URL`, `SUPABASE_SERVICE_KEY`) necesitas que te
     pase — no los inventes ni uses valores de ejemplo como reales.

3. **Verifica que el schema esté aplicado en Supabase.** Si tienes acceso a
   la CLI de Supabase o a un MCP de Supabase, úsalo para confirmar que la
   tabla `estacionamientos` existe con las columnas de `schema.sql`. Si no
   tienes esa forma de verificarlo, dime exactamente qué debo correr yo en
   el SQL Editor.

4. **Levanta el servidor** (`python app.py`) y pruébalo end-to-end con
   `curl` o similar:
   - `POST /api/ingreso` con una patente de prueba → debe crear el registro.
   - Repetir el mismo `POST /api/ingreso` con la misma patente → debe
     devolver error 409 (ingreso duplicado).
   - `POST /api/salida` con esa patente → debe devolver `minutos_cobrados`
     y `valor_cobrado` coherentes con el tiempo transcurrido.
   - `GET /api/activos` → debe reflejar correctamente quién sigue adentro.

5. **Revisa el frontend en el navegador** (`http://localhost:5000`):
   confirma que los dos formularios (ingreso/salida) funcionan, que la
   tabla de "vehículos dentro" se actualiza después de cada acción, y que
   los mensajes de error (patente vacía, patente duplicada, patente sin
   ingreso activo) se muestran bien en pantalla.

6. **Repórtame** cualquier bug que encuentres, cualquier decisión de diseño
   que hayas tenido que tomar por tu cuenta, y qué falta para dejarlo listo
   para producción (por ejemplo: manejo de errores de conexión a Supabase,
   logs, o si conviene agregar autenticación para que no cualquiera con la
   URL pueda usar el sistema).

## Qué NO hacer

- No cambies la tarifa ni la unidad de cobro (minuto) sin que te lo pida.
- No reemplaces Flask por otro framework ni el JS vanilla por un framework
  de frontend — es una elección deliberada para mantenerlo simple para el
  cliente.
- No subas `.env` a git. Confirma que `.gitignore` lo excluye antes de
  cualquier commit.

## Contenerización y despliegue (Docker + Render)

Una vez que el sistema funcione localmente y esté probado end-to-end, el
siguiente paso es empaquetarlo en Docker y desplegarlo en **Render**
(render.com), usando su plan gratuito.

1. **Crea un `Dockerfile`** para el backend Flask:
   - Imagen base `python:3.12-slim` (o la versión de Python que ya se esté
     usando localmente).
   - Copia `requirements.txt` primero e instala dependencias antes de
     copiar el resto del código, para aprovechar la cache de capas de Docker.
   - Copia `app.py` y la carpeta `static/` (Flask ya sirve el frontend
     desde ahí, no hace falta un contenedor aparte para el HTML/CSS/JS).
   - Expón el puerto que Render espera recibir por la variable de entorno
     `PORT` (Render no usa un puerto fijo como el 5000 local) — ajusta
     `app.run()` en `app.py` para leer `PORT` desde `os.getenv("PORT", 5000)`
     en vez de tenerlo hardcodeado.
   - Usa un servidor de producción (`gunicorn`) en vez de `flask run` /
     `app.run(debug=True)` como comando final del contenedor; agrega
     `gunicorn` a `requirements.txt`.

2. **Crea un `.dockerignore`** que excluya `.env`, `__pycache__/`,
   `venv/` y cualquier archivo local que no deba viajar dentro de la imagen.

3. **Prueba el contenedor localmente** antes de subirlo:
   `docker build` y `docker run`, pasando las variables de entorno
   (`SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `TARIFA_MINUTO`) con `--env-file .env`,
   y confirma que `/api/ingreso`, `/api/salida` y `/api/activos` responden
   igual que en local sin Docker.

4. **Despliegue en Render:**
   - Tipo de servicio: *Web Service*, con "Environment: Docker" (Render
     detecta el `Dockerfile` automáticamente si está en la raíz del repo).
   - Plan: **Free**.
   - Configura las variables de entorno (`SUPABASE_URL`,
     `SUPABASE_SERVICE_KEY`, `TARIFA_MINUTO`) en el panel de Render, nunca
     en el repo.
   - Ten en cuenta que el plan gratuito de Render "duerme" el servicio tras
     un rato de inactividad y tarda unos segundos en despertar con la
     primera request — avísame si esto es un problema para el uso real del
     estacionamiento (por ejemplo, si el operador va a notar ese delay al
     anotar el primer ingreso del día).
   - Confirma con el cliente/conmigo si el repo de GitHub para el deploy
     automático va a ser público o privado, ya que afecta cómo Render
     obtiene el código.

5. **Repórtame** la URL final de Render, y si el free tier resultó
   suficiente para el uso real o si conviene planear un upgrade a futuro.
