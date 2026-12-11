"""
Bitácora de memoria y velocidad: anota cuánto sube (o baja) la memoria de la app con cada actividad,
cuántos segundos tarda y cuánto de ese tiempo se fue esperando a Supabase.

  * Cada tarea en segundo plano (revisiones de Shopify, vencimiento de cotizaciones) queda anotada sola.
  * Cada vez que alguien usa una sección de la app (Buscar, Ventas › Pedidos, …) también.
  * El usuario Dios la ve en la barra lateral, debajo del medidor de memoria.

La bitácora vive en memoria (se reinicia con el reboot) y es compartida por todas las sesiones.
"""
import collections
import datetime as dt
import threading
import time

_LOCK = threading.Lock()
_REGISTROS = collections.deque(maxlen=200)      # los movimientos notables más recientes
_RESUMEN = {}                                    # actividad -> {veces, subio, max}
_INICIO = {"hora": dt.datetime.now(), "mb": None}
NOTABLE_MB = 3.0                                 # solo se listan los movimientos de 3 MB o más
LENTO_SEG = 3.0                                  # se listan las actividades que tardan 3 s o más
_LENTOS = collections.deque(maxlen=100)          # las actividades lentas más recientes

# --- Tiempo esperando a Supabase: se mide cada llamada de la librería httpx (la que usa supabase) ---
_HILO = threading.local()                        # cada sesión corre en su hilo: el tiempo se cuenta por hilo


def tiempo_bd():
    """(segundos esperando a Supabase, consultas) acumulados en este hilo."""
    return getattr(_HILO, "seg", 0.0), getattr(_HILO, "n", 0)


def _instalar_medidor_bd():
    try:
        import httpx
    except Exception:
        return
    if getattr(httpx.Client.send, "_bitacora", False):
        return                                   # ya instalado (Streamlit vuelve a importar el módulo)
    original = httpx.Client.send

    def send(self, *a, **k):
        t0 = time.perf_counter()
        try:
            return original(self, *a, **k)
        finally:
            _HILO.seg = getattr(_HILO, "seg", 0.0) + (time.perf_counter() - t0)
            _HILO.n = getattr(_HILO, "n", 0) + 1
    send._bitacora = True
    httpx.Client.send = send


_instalar_medidor_bd()

TAREAS = {
    "shopify_ventas": "Shopify: ventas en línea (segundo plano)",
    "shopify_productos": "Shopify: nombre/descripción/precio (segundo plano)",
    "disponibilidad": "Shopify: diferencias de disponibilidad (segundo plano)",
    "shopify_lista": "Shopify: lista de productos (segundo plano)",
    "cotizaciones": "Cotizaciones: vencimientos (segundo plano)",
    "shopify_orden": "Shopify: agotados al fondo (segundo plano)",
}


def rss_mb():
    """Memoria que usa la app ahora (MB). En Mac da el pico (macOS no da el dato actual)."""
    try:
        with open("/proc/self/status") as f:
            for linea in f:
                if linea.startswith("VmRSS:"):
                    return int(linea.split()[1]) / 1024
    except Exception:
        pass
    try:
        import resource
        import sys
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 1048576 if sys.platform == "darwin" else r / 1024
    except Exception:
        return None


def anotar(actividad, antes, despues, seg=None, bd=None):
    """seg: segundos que tardó; bd: (segundos esperando a Supabase, consultas)."""
    if seg is not None:
        _anotar_tiempo(actividad, seg, bd)
    if antes is None or despues is None:
        return
    delta = despues - antes
    with _LOCK:
        if _INICIO["mb"] is None:
            _INICIO["mb"] = antes
        r = _RESUMEN.setdefault(actividad, {"veces": 0, "subio": 0.0, "max": 0.0})
        r["veces"] += 1
        if delta > 0:
            r["subio"] += delta
            r["max"] = max(r["max"], delta)
        if abs(delta) >= NOTABLE_MB:
            _REGISTROS.append({"Hora": dt.datetime.now().strftime("%H:%M:%S"), "Actividad": actividad,
                               "Memoria antes (MB)": round(antes), "Cambio (MB)": round(delta, 1)})


_TIEMPOS = {}                                    # actividad -> {veces, seg, max, bd_seg, bd_n}


def _anotar_tiempo(actividad, seg, bd=None):
    bd_seg, bd_n = bd if bd else (0.0, 0)
    with _LOCK:
        t = _TIEMPOS.setdefault(actividad, {"veces": 0, "seg": 0.0, "max": 0.0, "bd_seg": 0.0, "bd_n": 0})
        t["veces"] += 1
        t["seg"] += seg
        t["max"] = max(t["max"], seg)
        t["bd_seg"] += bd_seg
        t["bd_n"] += bd_n
        if seg >= LENTO_SEG:
            _LENTOS.append({"Hora": dt.datetime.now().strftime("%H:%M:%S"), "Actividad": actividad,
                            "Tardó (s)": round(seg, 1), "Esperando a Supabase (s)": round(bd_seg, 1),
                            "Consultas": bd_n})


class reloj:
    """Para medir un tramo a mano: r = reloj() … r.anotar("Encabezado")."""
    def __init__(self):
        self.t0, self.bd0 = time.perf_counter(), tiempo_bd()

    def resultado(self):
        bd = tiempo_bd()
        return time.perf_counter() - self.t0, (bd[0] - self.bd0[0], bd[1] - self.bd0[1])


class medir:
    """with medir("Ventas › Pedidos"): ...  → anota cuánto cambió la memoria en ese bloque.
    Si `contenedor` se da, también entra/sale de él (para usarlo en lugar de un st.container)."""
    def __init__(self, actividad, contenedor=None, al_salir=None):
        self.actividad, self.contenedor, self.al_salir = actividad, contenedor, al_salir

    def __enter__(self):
        self.antes = rss_mb()
        self.reloj = reloj()
        return self.contenedor.__enter__() if self.contenedor is not None else self

    def __exit__(self, *exc):
        res = self.contenedor.__exit__(*exc) if self.contenedor is not None else False
        actividad = self.actividad() if callable(self.actividad) else self.actividad
        despues = rss_mb()
        seg, bd = self.reloj.resultado()
        anotar(actividad, self.antes, despues, seg, bd)
        if self.al_salir is not None:
            try:
                self.al_salir(despues)
            except Exception:
                pass
        return res


def render():
    """Bitácora en la barra lateral (solo Dios)."""
    import pandas as pd
    import streamlit as st
    with st.expander("Bitácora de memoria y velocidad"):
        with _LOCK:
            resumen = [{"Actividad": k, "Veces": v["veces"], "Subió en total (MB)": round(v["subio"], 1),
                        "Mayor subida (MB)": round(v["max"], 1)} for k, v in _RESUMEN.items()]
            registros = list(_REGISTROS)[::-1]
            tiempos = [{"Actividad": k, "Veces": t["veces"],
                        "Promedio (s)": round(t["seg"] / t["veces"], 2),
                        "Máximo (s)": round(t["max"], 1),
                        "Supabase, promedio (s)": round(t["bd_seg"] / t["veces"], 2),
                        "Consultas por vez": round(t["bd_n"] / t["veces"], 1),
                        "Total (s)": round(t["seg"], 1)} for k, t in _TIEMPOS.items() if t["veces"]]
            lentos = list(_LENTOS)[::-1]
        actual = rss_mb()
        if _INICIO["mb"] is not None and actual is not None:
            st.caption(f"Desde las {_INICIO['hora']:%H:%M}: de {_INICIO['mb']:,.0f} MB a {actual:,.0f} MB.")
        if not resumen and not tiempos:
            st.caption("Todavía no hay registros. Se llenan solos a medida que se usa la app.")
            return
        if tiempos:
            st.markdown("**Qué tarda más** (de más a menos tiempo en total)")
            st.caption("«Supabase» es el tiempo esperando a la base de datos. Si es casi todo el promedio, "
                       "lo lento es la base o la conexión; si es poco, lo lento es la página (Streamlit).")
            st.dataframe(pd.DataFrame(tiempos).sort_values("Total (s)", ascending=False),
                         hide_index=True, use_container_width=True)
        if lentos:
            st.markdown(f"**Últimas actividades de {LENTO_SEG:.0f} s o más**")
            st.dataframe(pd.DataFrame(lentos[:30]), hide_index=True, use_container_width=True)
        if resumen:
            st.markdown("**Qué hace subir la memoria** (de más a menos)")
            st.dataframe(pd.DataFrame(resumen).sort_values("Subió en total (MB)", ascending=False),
                         hide_index=True, use_container_width=True)
        if registros:
            st.markdown(f"**Últimos movimientos de {NOTABLE_MB:.0f} MB o más**")
            st.dataframe(pd.DataFrame(registros[:30]), hide_index=True, use_container_width=True)
