-- ============================================================
-- Esquema: sistema de estacionamiento
-- Ejecutar esto en Supabase → SQL Editor
-- ============================================================

create table if not exists estacionamientos (
    id              bigint generated always as identity primary key,
    patente         text not null,                          -- patente del vehículo, normalizada en mayúsculas
    hora_ingreso    timestamptz not null default now(),      -- se llena al llegar el auto
    hora_salida     timestamptz,                             -- queda vacío hasta que el auto sale
    tarifa_minuto   numeric not null default 30,             -- valor por minuto vigente al momento del ingreso
    minutos_cobrados integer,                                -- minutos cobrados (fracción cuenta como minuto completo)
    valor_cobrado   numeric,                                 -- tarifa_minuto * minutos_cobrados
    estado          text not null default 'activo'
                    check (estado in ('activo', 'finalizado')),
    created_at      timestamptz not null default now()
);

-- Un auto no puede tener dos ingresos "activos" a la vez con la misma patente
create unique index if not exists idx_una_patente_activa
    on estacionamientos (patente)
    where estado = 'activo';

-- Búsqueda rápida por patente (para el historial)
create index if not exists idx_estacionamientos_patente
    on estacionamientos (patente);

-- ============================================================
-- Row Level Security
-- Como el backend (Flask) es el único que habla con Supabase,
-- usando la service_role key, dejamos RLS activado pero SIN
-- policies para clientes públicos: solo el backend (que usa la
-- llave maestra y se salta RLS) puede leer/escribir.
-- ============================================================
alter table estacionamientos enable row level security;
-- No se crean policies para "anon": así nadie puede leer/escribir
-- la tabla directo desde el navegador, todo pasa por tu API Flask.
