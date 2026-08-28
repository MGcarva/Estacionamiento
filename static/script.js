// ---------------------------------------------------------------
// Formateo de pesos chilenos, sin decimales
// ---------------------------------------------------------------
function formatearPesos(valor) {
  return new Intl.NumberFormat("es-CL", {
    style: "currency",
    currency: "CLP",
  }).format(valor);
}

function formatearHora(isoString) {
  const fecha = new Date(isoString);
  return fecha.toLocaleTimeString("es-CL", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

// ---------------------------------------------------------------
// Indicador de disponibilidad (arriba de todo)
// ---------------------------------------------------------------
const elementoDisponibilidad = document.getElementById("disponibilidad");

function actualizarIndicadorDisponibilidad(disponibles, capacidad) {
  elementoDisponibilidad.textContent = `${disponibles} de ${capacidad} lugares disponibles`;

  let nivel = "nivel-alto";
  if (disponibles === 0) nivel = "nivel-lleno";
  else if (disponibles <= capacidad * 0.2) nivel = "nivel-medio"; // 20% o menos libre

  elementoDisponibilidad.className = `disponibilidad ${nivel}`;
}

// ---------------------------------------------------------------
// INGRESO
// ---------------------------------------------------------------
const formIngreso = document.getElementById("form-ingreso");
const inputIngreso = document.getElementById("patente-ingreso");
const resultadoIngreso = document.getElementById("resultado-ingreso");

formIngreso.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const patente = inputIngreso.value.trim();
  if (!patente) return;

  try {
    const respuesta = await fetch("/api/ingreso", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ patente }),
    });
    const datos = await respuesta.json();

    if (!respuesta.ok) {
      mostrarResultado(resultadoIngreso, datos.error, "error");
      return;
    }

    mostrarResultado(
      resultadoIngreso,
      `✅ Ingreso registrado: ${datos.patente} a las ${formatearHora(datos.hora_ingreso)}`,
      "ok"
    );
    inputIngreso.value = "";
    cargarActivos();
  } catch (error) {
    mostrarResultado(resultadoIngreso, "No se pudo conectar con el servidor.", "error");
  }
});

// ---------------------------------------------------------------
// SALIDA
// ---------------------------------------------------------------
const formSalida = document.getElementById("form-salida");
const inputSalida = document.getElementById("patente-salida");
const resultadoSalida = document.getElementById("resultado-salida");

formSalida.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const patente = inputSalida.value.trim();
  if (!patente) return;

  try {
    const respuesta = await fetch("/api/salida", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ patente }),
    });
    const datos = await respuesta.json();

    if (!respuesta.ok) {
      mostrarResultado(resultadoSalida, datos.error, "error");
      return;
    }

    resultadoSalida.className = "resultado ok";
    resultadoSalida.style.display = "block";
    resultadoSalida.innerHTML = `
      <div>Patente: <strong>${datos.patente}</strong></div>
      <div>Ingreso: ${formatearHora(datos.hora_ingreso)} — Salida: ${formatearHora(datos.hora_salida)}</div>
      <div>Tiempo cobrado: ${datos.minutos_cobrados} minuto(s)</div>
      <div class="valor">${formatearPesos(datos.valor_cobrado)}</div>
    `;
    inputSalida.value = "";
    cargarActivos();
  } catch (error) {
    mostrarResultado(resultadoSalida, "No se pudo conectar con el servidor.", "error");
  }
});

function mostrarResultado(elemento, mensaje, tipo) {
  elemento.className = `resultado ${tipo}`;
  elemento.style.display = "block";
  elemento.textContent = mensaje;
}

// ---------------------------------------------------------------
// LISTA DE VEHÍCULOS DENTRO
// ---------------------------------------------------------------
let hayEdicionActiva = false;

async function cargarActivos({ forzar = false } = {}) {
  if (hayEdicionActiva && !forzar) return; // no pisar una edición en curso con el refresco automático

  const cuerpoTabla = document.querySelector("#tabla-activos tbody");
  const mensajeVacio = document.getElementById("sin-activos");

  try {
    const respuesta = await fetch("/api/activos");
    const datos = await respuesta.json();

    actualizarIndicadorDisponibilidad(datos.disponibles, datos.capacidad);

    cuerpoTabla.innerHTML = "";

    if (datos.vehiculos.length === 0) {
      mensajeVacio.style.display = "block";
      return;
    }
    mensajeVacio.style.display = "none";

    for (const auto of datos.vehiculos) {
      cuerpoTabla.appendChild(crearFilaActivo(auto));
    }
  } catch (error) {
    console.error("No se pudo cargar la lista de vehículos activos:", error);
  }
}

function crearFilaActivo(auto) {
  const fila = document.createElement("tr");
  fila.dataset.id = auto.id;
  fila.innerHTML = `
    <td class="celda-patente">${auto.patente}</td>
    <td>${formatearHora(auto.hora_ingreso)}</td>
    <td class="celda-acciones">
      <button type="button" class="btn-icono btn-editar" title="Corregir patente">✏️</button>
      <button type="button" class="btn-icono btn-anular" title="Anular ingreso">✕</button>
    </td>
  `;
  return fila;
}

function iniciarEdicion(fila) {
  hayEdicionActiva = true;

  const celdaPatente = fila.querySelector(".celda-patente");
  const patenteActual = celdaPatente.textContent;
  celdaPatente.innerHTML = `<input type="text" class="input-edicion" value="${patenteActual}" />`;

  const celdaAcciones = fila.querySelector(".celda-acciones");
  celdaAcciones.innerHTML = `
    <button type="button" class="btn-icono btn-guardar" title="Guardar">✔️</button>
    <button type="button" class="btn-icono btn-descartar" title="Descartar">✕</button>
  `;

  celdaPatente.querySelector("input").focus();
}

async function guardarEdicion(fila) {
  const id = fila.dataset.id;
  const input = fila.querySelector(".input-edicion");
  const nuevaPatente = input.value.trim();
  if (!nuevaPatente) return;

  try {
    const respuesta = await fetch(`/api/activos/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ patente: nuevaPatente }),
    });
    const datos = await respuesta.json();

    if (!respuesta.ok) {
      alert(datos.error || "No se pudo corregir la patente.");
      return;
    }
    hayEdicionActiva = false;
    cargarActivos({ forzar: true });
  } catch (error) {
    alert("No se pudo conectar con el servidor.");
  }
}

async function anularIngreso(fila) {
  const id = fila.dataset.id;
  const patente = fila.querySelector(".celda-patente").textContent;

  if (!confirm(`¿Anular el ingreso de ${patente}? Se liberará el lugar sin cobrar y no se puede deshacer.`)) {
    return;
  }

  try {
    const respuesta = await fetch(`/api/activos/${id}`, { method: "DELETE" });

    if (!respuesta.ok) {
      const datos = await respuesta.json();
      alert(datos.error || "No se pudo anular el ingreso.");
      return;
    }
    cargarActivos({ forzar: true });
  } catch (error) {
    alert("No se pudo conectar con el servidor.");
  }
}

document.querySelector("#tabla-activos tbody").addEventListener("click", (evento) => {
  const fila = evento.target.closest("tr");
  if (!fila) return;

  if (evento.target.classList.contains("btn-editar")) {
    iniciarEdicion(fila);
  } else if (evento.target.classList.contains("btn-anular")) {
    anularIngreso(fila);
  } else if (evento.target.classList.contains("btn-guardar")) {
    guardarEdicion(fila);
  } else if (evento.target.classList.contains("btn-descartar")) {
    hayEdicionActiva = false;
    cargarActivos({ forzar: true });
  }
});

// Cargar al abrir la página y refrescar cada 30 segundos
cargarActivos();
setInterval(cargarActivos, 30000);

// ---------------------------------------------------------------
// REPORTE EXCEL
// ---------------------------------------------------------------
const formReporte = document.getElementById("form-reporte");
const inputDesde = document.getElementById("reporte-desde");
const inputHasta = document.getElementById("reporte-hasta");
const resultadoReporte = document.getElementById("resultado-reporte");

function formatearFechaLocal(fecha) {
  const anio = fecha.getFullYear();
  const mes = String(fecha.getMonth() + 1).padStart(2, "0");
  const dia = String(fecha.getDate()).padStart(2, "0");
  return `${anio}-${mes}-${dia}`;
}

// Por defecto el rango es "hoy"
inputDesde.value = formatearFechaLocal(new Date());
inputHasta.value = formatearFechaLocal(new Date());

document.querySelectorAll(".atajos-fecha button").forEach((boton) => {
  boton.addEventListener("click", () => {
    const ahora = new Date();
    if (boton.dataset.rango === "hoy") {
      inputDesde.value = formatearFechaLocal(ahora);
      inputHasta.value = formatearFechaLocal(ahora);
    } else if (boton.dataset.rango === "semana") {
      const diasDesdeLunes = (ahora.getDay() + 6) % 7; // getDay(): domingo = 0
      const inicioSemana = new Date(ahora);
      inicioSemana.setDate(ahora.getDate() - diasDesdeLunes);
      inputDesde.value = formatearFechaLocal(inicioSemana);
      inputHasta.value = formatearFechaLocal(ahora);
    } else if (boton.dataset.rango === "mes") {
      const inicioMes = new Date(ahora.getFullYear(), ahora.getMonth(), 1);
      inputDesde.value = formatearFechaLocal(inicioMes);
      inputHasta.value = formatearFechaLocal(ahora);
    }
  });
});

formReporte.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const desde = inputDesde.value;
  const hasta = inputHasta.value;
  if (!desde || !hasta) return;

  try {
    const respuesta = await fetch(`/api/reporte?desde=${desde}&hasta=${hasta}`);

    if (!respuesta.ok) {
      const datos = await respuesta.json();
      mostrarResultado(resultadoReporte, datos.error, "error");
      return;
    }

    const blob = await respuesta.blob();
    const url = URL.createObjectURL(blob);
    const enlace = document.createElement("a");
    enlace.href = url;
    enlace.download = `reporte_estacionamiento_${desde}_a_${hasta}.xlsx`;
    document.body.appendChild(enlace);
    enlace.click();
    enlace.remove();
    URL.revokeObjectURL(url);

    mostrarResultado(resultadoReporte, "✅ Reporte descargado.", "ok");
  } catch (error) {
    mostrarResultado(resultadoReporte, "No se pudo conectar con el servidor.", "error");
  }
});
