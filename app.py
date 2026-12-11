import streamlit as st
# --- Bitácora de memoria: lo que pasa ENTRE clics (Streamlit, fuera de este código) y en cada parte de la página ---
import bitacora as _bita
_bita_ini = _bita.rss_mb()
_bita_reloj = _bita.reloj()                # cuánto tarda el encabezado (y cuánto esperando a Supabase)
_bita_prev = st.session_state.get("_bita_fin_run")
st.session_state["_bita_fin_run"] = None
if _bita_prev is not None and _bita_ini is not None:
    _bita.anotar("Entre clics (Streamlit, fuera del código)", _bita_prev, _bita_ini)
from supabase import create_client
import json
import os
import re
import math
import hmac
from shopify_borrador import crear_borrador_shopify, actualizar_producto_shopify, marcar_disponibilidad_shopify
# Ventas en desarrollo: poner en True para mostrar la pestaña «Ventas» (y cargar ventas.py)
MOSTRAR_VENTAS = True
if MOSTRAR_VENTAS:
    from ventas import render_ventas
from shopify_descripciones import render_traer_descripciones
from shopify_ventas import sincronizar_en_segundo_plano, aviso_pendiente, render_ventas_shopify
from shopify_lista import render_lista_shopify
from etiquetas import render_etiquetas, render_quitar_en_tienda
from shopify_orden import ordenar_en_segundo_plano, render_orden_colecciones
from casa_palacio import render_casa_palacio
from permisos import puede
from shopify_productos import (sincronizar_productos_en_segundo_plano, conflictos_pendientes, render_sync_productos,
                               registrar_envio, sincronizar_ficha)
import time
from postgrest.exceptions import APIError


# Configuración de la página
_DIR_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets_app")
try:
   from PIL import Image as _PILImage
   # Ícono chico (128 px): el original de 2200×1700 ocupaba 14 MB en memoria EN CADA CLIC
   _icono = _PILImage.open(os.path.join(_DIR_ASSETS, "favicon_128.png"))
except Exception:
   _icono = None
st.set_page_config(
   page_title="VIRIATHUS - INVENTARIO",
   page_icon=_icono,
   layout="wide"
)

# Estilo Viriathus (tema oscuro): Times New Roman, fondo gris carbón #272625, acentos beige #C4BD97, esquinas casi rectas y títulos en mayúsculas.
# (Los colores base están en .streamlit/config.toml; aquí van solo los detalles que el tema no cubre.)
st.markdown("""
<style>
.stApp *:not([data-testid="stIconMaterial"]):not(.material-icons):not([class*="material-symbols"]):not(svg):not(path) {
    font-family: "Times New Roman", Times, serif;
}
h1, h2 { text-transform: uppercase; letter-spacing: .08em; font-weight: 400 !important; }
h3, h4 { font-weight: 500 !important; }
.stButton > button, .stDownloadButton > button, .stLinkButton > a, .stFormSubmitButton > button {
    border-radius: 2px; border: 1px solid #C4BD97; letter-spacing: .03em;
}
.stTextInput input, .stNumberInput input, .stTextArea textarea, [data-baseweb="select"] > div { border-radius: 2px; }
[data-testid="stVerticalBlockBorderWrapper"] { border-radius: 2px; }
hr { border-color: #C4BD97 !important; }
[data-testid="stSidebar"] { border-right: 1px solid #C4BD97; }
/* Sin «palidecer»: mientras Streamlit actualiza, lo de la pantalla queda igual (no se pone semitransparente).
   Sigue el indicador «Running» de arriba a la derecha. */
[data-stale="true"], .stale-element, [data-testid="stElementContainer"][data-stale="true"] {
    opacity: 1 !important; transition: none !important; filter: none !important;
}
/* Ficha (alta / editar): la tarjeta de la foto acompaña el scroll (lo hace _SEGUIR_SCROLL_JS);
   en pantallas angostas va arriba y queda fija ahí */
[class*="st-key-ficha_foto_"] { position: relative; z-index: 3; will-change: transform; }
@media (max-width: 640px) {
    div[data-testid="stColumn"]:has([class*="st-key-ficha_foto_"]),
    div[data-testid="column"]:has([class*="st-key-ficha_foto_"]) { position: static; order: -1; }
}
</style>
""", unsafe_allow_html=True)


# ID principal de la carpeta 'master fotos' en Google Drive
ID_MASTER_FOTOS = "1E6tlqi-W95qupX2Psi6XtgoHPpJo1ZEv"


# Abre tu proyecto en ChatGPT y copia la URL de la barra del navegador
PROYECTO_CHATGPT_URL = "https://chatgpt.com/g/g-p-6acd222151288191b9b5d8deb97b6941/project"


PROMPTS_IA = {
   "Descripción": 'Redacta la DESCRIPCIÓN / FICHA TÉCNICA del producto "{nombre}".',
   "Cédula curatorial": 'Redacta la CÉDULA CURATORIAL del producto "{nombre}".',
}


# Cargar credenciales de Supabase
url = st.secrets["SUPABASE_URL"]
key = st.secrets["SUPABASE_KEY"]


@st.cache_resource
def init_supabase():
   return create_client(url, key)


supabase = init_supabase()


from caches import guardar_en_memoria as _guardar_en_memoria, limpiar as _limpiar_memoria, version as _version_memoria

# Lo único que usan las tarjetas y la ficha. Sin «*»: así no viaja la columna `busqueda` (casi una copia
# de datos_json que solo sirve para buscar) y cada página pesa cerca de la mitad.
COLS_PRODUCTO = "MODELO,datos_json,RUTA_IMAGEN"


@_guardar_en_memoria(ttl=300)
def _modelos_numericos():
   """Lee SOLO la columna MODELO (rápido) y devuelve:
   - "puros": los modelos que son solo dígitos, de mayor a menor como NÚMERO (el MODELO es texto)
   - "maximo": el número de modelo más alto (también cuenta los «123.0»)
   Si la lectura falla, lanza el error: así no se guarda un resultado incompleto."""
   puros, maximo, offset = [], 0, 0
   while True:
       filas = (supabase.table("productos").select("MODELO").order("MODELO")
                .range(offset, offset + 999).execute().data)
       for f in filas:
           m = str(f.get("MODELO", "") or "").strip()
           if m.isdigit():
               puros.append((int(m), m))
           base = m.split(".")[0]
           if base.isdigit():
               maximo = max(maximo, int(base))
       if len(filas) < 1000:
           break
       offset += 1000
   puros.sort(reverse=True)
   return {"puros": [m for _, m in puros], "maximo": maximo}


def ultimos_productos(desde, n):
   """Productos más recientes primero (número de modelo más alto), paginados: devuelve (lista, total)."""
   modelos = _modelos_numericos()["puros"]
   pagina = modelos[desde:desde + n]
   if not pagina:
       return [], len(modelos)
   resp = supabase.table("productos").select(COLS_PRODUCTO).in_("MODELO", pagina).execute()
   orden = {m: i for i, m in enumerate(pagina)}
   datos = sorted(resp.data or [], key=lambda r: orden.get(str(r.get("MODELO", "")).strip(), len(orden)))
   return datos, len(modelos)



@_guardar_en_memoria(ttl=300)
def _modelos_sin_precio():
   """Modelos DISPONIBLES o RESERVADOS cuyo REDONDEO SHOWROOM está en 0 o vacío, del más reciente al más viejo.
   El precio vive dentro de datos_json (texto), así que se revisan todas las fichas; el resultado se guarda 5 min
   y se borra solo al guardar cualquier ficha (así la que ya tiene precio sale del filtro)."""
   modelos, offset = [], 0
   while True:
       filas = (supabase.table("productos").select("MODELO,datos_json").order("MODELO")
                .range(offset, offset + 999).execute().data)
       for f in filas:
           raw = f.get("datos_json")
           try:
               d = raw if isinstance(raw, dict) else json.loads(raw or "{}")
           except (TypeError, ValueError):
               d = {}
           if not isinstance(d, dict):
               d = {}
           disp = str(d.get("DISP", d.get("DISPONIBILIDAD", "")) or "").strip().lower()
           if disp == "v":
               continue                                   # vendido: no hace falta precio
           if to_float(d.get("REDONDEO_SHOWROOM", 0)) > 0:
               continue
           m = str(f.get("MODELO", "") or "").strip()
           base = m.split(".")[0]
           modelos.append((int(base) if base.isdigit() else -1, m))
       if len(filas) < 1000:
           break
       offset += 1000
   modelos.sort(reverse=True)
   return [m for _, m in modelos]


def productos_sin_precio(desde, n):
   """Página de productos sin redondeo showroom (disponibles / reservados): devuelve (lista, total)."""
   modelos = _modelos_sin_precio()
   pagina = modelos[desde:desde + n]
   if not pagina:
       return [], len(modelos)
   resp = supabase.table("productos").select(COLS_PRODUCTO).in_("MODELO", pagina).execute()
   orden = {m: i for i, m in enumerate(pagina)}
   datos = sorted(resp.data or [], key=lambda r: orden.get(str(r.get("MODELO", "")).strip(), len(orden)))
   return datos, len(modelos)



# Filtro «Solo consignaciones» de Consultar / Buscar
# Así queda la marca de consignación dentro de la columna `busqueda` (y de datos_json): sirve para filtrar
# sin abrir cada ficha. ilike no distingue mayúsculas, así que el mismo patrón sirve para las dos columnas.
PATRON_CONSIG = '%"consignacion": true%'


def _clave_modelo(m):
   """Para ordenar del más nuevo al más viejo: el MODELO es texto («999» > «32467»), así que se compara
   como número. Los que no son número (G-020, 1046VTH…) van al final."""
   base = str(m).split(".")[0]
   return (int(base) if base.isdigit() else -1, str(m))


MAX_ORDENAR = 6000          # búsquedas enormes (p. ej. «de»): se ordenan las primeras 6000 coincidencias


def productos_por_nuevos(armar, desde, n):
   """Página de resultados del más nuevo al más viejo (consignaciones). `armar(sel)` devuelve la consulta ya filtrada.
   1) trae SOLO la columna MODELO de todo lo encontrado (liviano), 2) la ordena como número,
   3) trae las fichas completas solo de los 30 de esta página. Devuelve (lista, total).
   La lista de modelos se guarda 60 s para no repetirla al pasar de página."""
   ss = st.session_state
   clave = armar.clave
   guardado = ss.get("_orden_modelos")
   if guardado and guardado[0] == clave and time.time() - guardado[1] < 60:
       modelos = guardado[2]
   else:
       # De a 1000, cada vez «los que siguen después del último que llegó» (no «saltear N»)
       modelos, ultimo = [], None
       while True:
           q = armar("MODELO").order("MODELO")
           if ultimo is not None:
               q = q.gt("MODELO", ultimo)
           filas = q.limit(1000).execute().data or []
           modelos += [str(f.get("MODELO", "")).strip() for f in filas]
           if len(filas) < 1000 or len(modelos) >= MAX_ORDENAR:
               break
           ultimo = filas[-1].get("MODELO")
       modelos.sort(key=_clave_modelo, reverse=True)
       ss["_orden_modelos"] = (clave, time.time(), modelos)
   pagina = modelos[desde:desde + n]
   if not pagina:
       return [], len(modelos)
   resp = supabase.table("productos").select(COLS_PRODUCTO).in_("MODELO", pagina).execute()
   orden = {m: i for i, m in enumerate(pagina)}
   datos = sorted(resp.data or [], key=lambda r: orden.get(str(r.get("MODELO", "")).strip(), len(orden)))
   return datos, len(modelos)


def ventas_de_modelos(modelos):
   """{modelo: texto} con el precio al que se vendió cada modelo (ya con descuento), para la etiqueta roja de VENDIDO.
   Toma el pedido activo (no cancelado) más reciente que lo tiene; si no hay, la venta de Shopify (sin precio por pieza).
   Una sola consulta por tabla para toda la página. Si algo falla devuelve lo que pudo (la etiqueta queda «VENDIDO»)."""
   modelos = [str(m).strip() for m in modelos if str(m or "").strip()]
   out = {}
   if not modelos:
       return out
   try:
       its = (supabase.table("pedido_items").select("numero_pedido,modelo,cantidad,total_linea,descuento_pct")
              .in_("modelo", modelos).execute().data or [])
       nums = sorted({i["numero_pedido"] for i in its})
       activos = set()
       if nums:
           activos = {p["numero_pedido"] for p in (supabase.table("pedidos").select("numero_pedido,status,estado_pedido")
                                                   .in_("numero_pedido", nums).execute().data or [])
                      if p.get("status") != "Cancelado" and p.get("estado_pedido") != "Cancelado"}
       for i in sorted(its, key=lambda x: x["numero_pedido"]):           # el más reciente gana
           if i["numero_pedido"] not in activos:
               continue
           cant = max(int(to_float(i.get("cantidad"), 1.0)), 1)
           precio = to_float(i.get("total_linea")) / cant
           desc = to_float(i.get("descuento_pct"))
           extra = f"pedido {i['numero_pedido']}" + (f", {desc:g}% desc." if desc else "")
           out[str(i["modelo"]).strip()] = f"${precio:,.2f} ({extra})"
   except Exception:
       pass
   faltan = [m for m in modelos if m not in out]
   if faltan:                                   # se lo llevó un cliente de cuenta corriente
       try:
           from remisiones import vendidos_en_cuenta
           out.update(vendidos_en_cuenta(supabase, faltan))
       except Exception:
           pass
   faltan = [m for m in modelos if m not in out]
   if faltan:
       try:
           ords = (supabase.table("shopify_ordenes").select("nombre,marcados").eq("cancelada", False)
                   .order("creado", desc=True).limit(500).execute().data or [])
           for m in faltan:
               o = next((o for o in ords if m in (o.get("marcados") or [])), None)
               if o:
                   out[m] = f"en Shopify ({o.get('nombre')})"
       except Exception:
           pass
   return out



# --- AUTENTICACIÓN Y ROLES ---
# Los usuarios y contraseñas ya no están en el código: viven en los secretos de Streamlit
# (.streamlit/secrets.toml en tu computadora; Settings > Secrets en Streamlit Cloud), sección [usuarios.<nombre>].
def _cargar_usuarios():
   try:
       return {str(u): {"password": str(d["password"]), "role": str(d["role"]), "nombre": str(d["nombre"])}
               for u, d in st.secrets["usuarios"].items()}
   except Exception:
       return {}


USUARIOS = _cargar_usuarios()
import sesion as _sesion
import importlib.util as _ilu
_HAY_CAUDAL = _ilu.find_spec("caudal") is not None      # Caudal se activa solo si está subido caudal.py


def login():
   col1, col2, col3 = st.columns([1, 2, 1])
   with col2:
       _l1, _l2, _l3 = st.columns([1, 1, 1])
       _l2.image(os.path.join(_DIR_ASSETS, "logo_escudo.png"), use_container_width=True)
       if st.session_state.pop("_borrar_llave", False):
           _sesion.olvidar()                # se cerró sesión: este navegador ya no entra solo
       # Dentro de un formulario: con Enter en la contraseña se inicia sesión, sin tocar el botón
       try:
           formulario = st.form("login_form", border=False)
       except TypeError:                     # Streamlit viejo: sin la opción border
           formulario = st.form("login_form")
       with formulario:
           username = st.text_input("Usuario", key="login_user")
           password = st.text_input("Contraseña", type="password", key="login_pass")
           mantener = st.checkbox("Mantener la sesión iniciada en este equipo", value=True, key="login_mantener",
                                  help="No se cierra al suspender la compu o el celular ni con el tiempo; solo con «Cerrar Sesión».")
           btn_login = st.form_submit_button("Iniciar Sesión", use_container_width=True)
      
       if btn_login:
           if not USUARIOS:
               st.error("No hay usuarios configurados. Agrega la sección [usuarios] en los secretos de la app.")
           elif username in USUARIOS and hmac.compare_digest(USUARIOS[username]["password"].encode(), password.encode()):
               st.session_state["logged_in"] = True
               st.session_state["user_info"] = USUARIOS[username]
               st.session_state["login_usuario"] = username
               st.session_state.pop("_sesion_cerrada", None)
               st.session_state["_recordar"] = bool(mantener)   # la llave se deja en el navegador al entrar
               st.success(f"Bienvenido, {USUARIOS[username]['nombre']}")
               st.rerun()
           else:
               st.error("Usuario o contraseña incorrectos")


_sesion.entrar_solo(USUARIOS)          # llave guardada en el navegador → entra sin pedir contraseña
if "logged_in" not in st.session_state or not st.session_state["logged_in"]:
   login()
   st.stop()


user = st.session_state["user_info"]


# --- FUNCIONES AUXILIARES DE CÁLCULO Y LIMPIEZA V2 ---
def hay(v):
   """True si el usuario escribió algo en el campo."""
   return str(v).strip() != ""


def ok(*vals):
   """True si todos los valores ya están calculados (no son None)."""
   return all(v is not None for v in vals)


def mostrar_calculado(label, valor, key, formula=None):
   """Campo de solo lectura que se actualiza solo. Vacío si aún no hay datos."""
   txt = f"{valor:,.2f}" if valor is not None else ""
   # La key incluye el valor: si cambia, Streamlit redibuja el campo con el nuevo número
   st.text_input(label, value=txt, disabled=True,
                 placeholder="— pendiente —", key=f"{key}_{txt}")
   if formula:
       st.caption(f"*{formula}*")


def num(v):
   """Para guardar: None -> 0.0"""
   return float(v) if v is not None else 0.0


# --- FUNCIONES AUXILIARES DE CÁLCULO Y LIMPIEZA ---
def palabras_busqueda(texto):
   """Texto buscado → patrones ilike sin acentos (igual que la app): en las palabras de 4 letras o más cada vocal
   vale por cualquier letra, así «lampara» encuentra «lámpara» y «credénza» encuentra «credenza».
   Hasta 5 palabras; las de 1 letra no cuentan."""
   pals = []
   for w in str(texto).split():
       w = re.sub(r"[%_*\\]", "", w)                  # los comodines de ilike no se pueden buscar
       if len(w) >= 4:
           w = re.sub(r"[aeiouáéíóúü]", "_", w, flags=re.IGNORECASE)
       if len(w) >= 2:
           pals.append(w)
   return pals[:5] or [re.sub(r"[%_*\\]", "", str(texto).strip())]


def palabras_simples(texto):
   """Texto buscado → palabras en minúsculas y sin acentos, para la columna `busqueda` (que también está así).
   Hasta 5 palabras; las de 1 letra no cuentan."""
   import unicodedata
   t = unicodedata.normalize("NFD", str(texto).lower())
   t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
   pals = [w for w in (re.sub(r"[%_*\\(),]", "", x) for x in t.split()) if len(w) >= 2]
   return pals[:5] or [re.sub(r"[%_*\\(),]", "", t.strip())]


# Columna `busqueda` (ficha en minúsculas y sin acentos, con índice de trigramas: búsqueda rápida).
# Si todavía no existe en Supabase, se busca como antes (más lento) en datos_json.
SQL_BUSQUEDA = """
create extension if not exists unaccent with schema extensions;
create extension if not exists pg_trgm with schema extensions;
alter table productos add column if not exists busqueda text;
create or replace function public.productos_busqueda() returns trigger language plpgsql as $$
declare t text;
begin
  begin t := (new.datos_json::jsonb)::text; exception when others then t := new.datos_json; end;
  new.busqueda := lower(extensions.unaccent(coalesce(new."MODELO", '') || ' ' || coalesce(t, '')));
  return new;
end $$;
drop trigger if exists productos_busqueda on productos;
create trigger productos_busqueda before insert or update of datos_json, "MODELO" on productos
  for each row execute function public.productos_busqueda();
update productos set datos_json = datos_json;
create index if not exists productos_busqueda_trgm on productos using gin (busqueda extensions.gin_trgm_ops);
"""


def _falta_col_busqueda(ex):
   m = str(ex)
   return "busqueda" in m and ("42703" in m or "does not exist" in m or "schema cache" in m)


def to_float(val, default=0.0):
   if val is None or val == "":
       return default
   if isinstance(val, (int, float)):
       return float(val)
   val_clean = re.sub(r"[^\d.-]", "", str(val).strip())
   try:
       return float(val_clean)
   except:
       return default


def aplicar_regla_redondeo(valor):
   if valor <= 0:
       return 0.0
   if valor < 500:
       return float(math.ceil(valor))
   elif valor <= 10000:
       return float(math.ceil(valor / 50.0) * 50.0)
   else:
       return float(math.ceil(valor / 100.0) * 100.0)


@st.cache_data(ttl=60, show_spinner=False)
def obtener_siguiente_modelo():
   """Siguiente número de modelo libre. Si no se puede leer la base, devuelve "" (no sugiere uno equivocado)."""
   try:
       maximo = _modelos_numericos()["maximo"]
   except Exception:
       return ""
   return str(maximo + 1) if maximo else "1"


# --- FORMULARIO PRINCIPAL ESTRUCTURADO ---


def _sesiones_abiertas():
   """Cuántas pestañas/computadoras tienen la app abierta ahora (si Streamlit lo permite saber)."""
   try:
       from streamlit.runtime import get_instance
       return len(get_instance()._session_mgr.list_active_sessions())
   except Exception:
       return None


def comprimir_foto(datos, lado_max=1000, calidad=65):
   """Deja la foto liviana antes de subirla: gira según la orientación del celular, la reduce a máximo
   `lado_max` px por lado y la guarda como JPEG (convierte PNG/WEBP de verdad a JPG). 1000 px y calidad 65
   se ven bien en el teléfono y en la página del QR, y pesan ~20% de lo que pesaban con 1600 px / 85
   (~115 KB por foto: ~4,500 fotos en medio GB del plan gratis de Supabase).
   Devuelve (bytes_jpeg, kb_antes, kb_despues)."""
   import io
   from PIL import Image, ImageOps
   im = Image.open(io.BytesIO(datos))
   im = ImageOps.exif_transpose(im)
   if im.mode in ("RGBA", "LA", "P"):
       im = im.convert("RGBA")
       fondo = Image.new("RGB", im.size, (255, 255, 255))     # lo transparente queda blanco
       fondo.paste(im, mask=im.split()[-1])
       im = fondo
   else:
       im = im.convert("RGB")
   im.thumbnail((lado_max, lado_max), Image.LANCZOS)
   out = io.BytesIO()
   im.save(out, "JPEG", quality=calidad, optimize=True, progressive=True)
   nuevo = out.getvalue()
   if len(nuevo) >= len(datos) and Image.open(io.BytesIO(datos)).format == "JPEG" and max(Image.open(io.BytesIO(datos)).size) <= lado_max:
       nuevo = datos            # ya venía liviana: se deja como estaba
   return nuevo, round(len(datos) / 1024), round(len(nuevo) / 1024)


def guardar_producto_db(modelo_key, datos_dict):
   """Guarda o actualiza el producto correctamente en Supabase."""
   # Obtener la URL de Supabase de manera segura desde secrets
   sb_url = st.secrets.get("SUPABASE_URL", "")
   url_img_default = f"{sb_url}/storage/v1/object/public/imagenes/{modelo_key}.jpg"
  
   payload_json = json.dumps(datos_dict, ensure_ascii=False)
  
   registro_db = {
       "MODELO": str(modelo_key).strip(),
       "RUTA_IMAGEN": url_img_default,
       "datos_json": payload_json
   }
  
   # Si Supabase tarda demasiado (statement timeout, código 57014) se reintenta: guardar la misma ficha
   # otra vez no duplica nada (upsert por MODELO).
   for intento in range(3):
       try:
           return supabase.table("productos").upsert(registro_db, on_conflict="MODELO").execute()
       except Exception as ex:
           if "57014" not in str(ex) and "statement timeout" not in str(ex) or intento == 2:
               raise
           time.sleep(1.5 * (intento + 1))






# Al cambiar un campo solo se vuelve a ejecutar el formulario, no toda la página (más rápido).
_fragmento = getattr(st, "fragment", None) or (lambda f: f)


# Hace que la tarjeta de la foto baje junto con el scroll. Con CSS «sticky» no alcanza: Streamlit pone contenedores
# que lo cortan. Este script corre UNA vez en la página (no en el cuadrito invisible donde se carga) y en cada scroll
# mueve la tarjeta lo justo para que quede a la vista, sin salirse de su fila. En pantallas angostas no la mueve.
_SEGUIR_SCROLL_JS = r"""
<script>
(function () {
  const P = window.parent;
  if (P.__fichaFotoScroll) { P.__fichaFotoScroll(); return; }
  P.eval(`
    (function () {
      function scroller(el) {
        for (let e = el.parentElement; e && e !== document.body; e = e.parentElement) {
          const o = getComputedStyle(e).overflowY;
          if ((o === "auto" || o === "scroll") && e.scrollHeight > e.clientHeight) return e;
        }
        return null;
      }
      function ajustar() {
        document.querySelectorAll('[class*="st-key-ficha_foto_"]').forEach(function (card) {
          const col = card.closest('[data-testid="stColumn"],[data-testid="column"]');
          const fila = col && col.parentElement;
          if (!fila || window.innerWidth <= 640) { card.style.transform = ""; return; }
          const sc = scroller(fila);
          const arriba = sc ? sc.getBoundingClientRect().top + 12 : 70;     // debajo de la barra de Streamlit
          const f = fila.getBoundingClientRect();
          const y = Math.max(0, Math.min(arriba - f.top, f.height - card.offsetHeight));
          card.style.transform = "translateY(" + Math.round(y) + "px)";
        });
      }
      let pendiente = false;
      function alMover() {
        if (pendiente) return;
        pendiente = true;
        requestAnimationFrame(function () { pendiente = false; ajustar(); });
      }
      document.addEventListener("scroll", alMover, true);    // también el scroll de la ventana de «Editar»
      window.addEventListener("resize", alMover);
      window.__fichaFotoScroll = alMover;
      alMover();
    })();
  `);
})();
</script>
"""


def _tarjeta_foto(prefix, modelo_existente):
   """Tarjeta de la foto (columna derecha, acompaña el scroll). Devuelve la foto nueva subida o None.
   La foto nueva se sube a Storage al tocar «💾 Guardar»."""
   is_edit = modelo_existente is not None
   st.markdown(f"**Modelo {modelo_existente}**" if is_edit else "**Producto nuevo**")
   lugar = st.empty()                                   # la foto va arriba del botón de subir
   nueva = st.file_uploader("Cambiar foto" if is_edit else "Subir foto",
                            type=["jpg", "jpeg", "png", "webp"], key=f"{prefix}_uploader_foto")
   url = None
   if is_edit:
       from cotizaciones import _url_foto_inventario, _foto_existe
       url = _url_foto_inventario(supabase, modelo_existente)
       if not _foto_existe(url):
           url = None
   if nueva is not None:
       lugar.image(nueva, use_container_width=True)
       st.caption("Foto nueva: se sube al guardar.")
   elif url:
       lugar.image(url, use_container_width=True)
       st.link_button("🔍 Ver en grande", url, use_container_width=True)
   else:
       lugar.info("Sin foto")
   return nueva


# --- SUGERENCIAS DE PROVEEDORES ---
# Al escribir el proveedor de una compra, restauro, flete… aparecen abajo los nombres que ya se usaron antes y
# coinciden («luis» → «Luis Espinoza»). Tocar uno lo pone tal cual: así no queda el mismo proveedor escrito de dos
# formas. Los nombres salen de la vista v_proveedores (SQL en proveedores.sql); si no existe, no se sugiere nada.
def _cargar_proveedores(_sb):
   """{tipo: [nombres, el más usado primero]} sin repetir (mismo nombre con/sin acentos o mayúsculas = uno).
   Corre en segundo plano: la vista recorre todas las fichas y puede tardar varios segundos."""
   import pendientes as _pend
   filas = _sb.table("v_proveedores").select("tipo,nombre,veces").limit(20000).execute().data or []
   por_tipo = {}
   for f in sorted(filas, key=lambda f: -int(f.get("veces") or 0)):
       nombre = " ".join(str(f.get("nombre") or "").split())
       if nombre:
           por_tipo.setdefault(f.get("tipo") or "", {}).setdefault(_pend.clave_nombre(nombre), nombre)
   return {"ok": True, "datos": {t: list(d.values()) for t, d in por_tipo.items()},
           "hora": time.strftime("%H:%M")}


@st.cache_resource(show_spinner=False)
def _tarea_proveedores():
   """Una sola revisión para todas las sesiones, cada 15 min y en segundo plano: nadie espera a la vista."""
   from segundo_plano import TareaPeriodica
   return TareaPeriodica(_cargar_proveedores, 900)


def _proveedores_mem(_sb):
   """Lo último que se cargó, al instante. Mientras carga la primera vez (o si la vista falla): sin sugerencias."""
   try:
       return _tarea_proveedores().obtener(_sb).get("datos") or {}
   except Exception:
       return {}


def _sug_proveedor(col, tipo, k_widget, texto):
   """Debajo del campo de proveedor: los nombres ya usados que coinciden con lo escrito (primero los de ese tipo)."""
   texto = str(texto or "").strip()
   if len(texto) < 3:
       return
   try:
       import pendientes as _pend
       todos = _proveedores_mem(supabase)
       nombres = list(dict.fromkeys(todos.get(tipo, []) + [n for t, ns in todos.items() if t != tipo for n in ns]))
       sug = [n for n in _pend.sugerir(nombres, texto, max_res=4) if n != texto]
   except Exception:
       return
   if not sug:
       return

   def _poner(k, n):
       st.session_state[k] = n
   col.caption("¿Es alguno de estos? Tócalo para usar el mismo nombre:")
   for i, n in enumerate(sug):
       col.button(n, key=f"{k_widget}_sug_{i}", on_click=_poner, args=(k_widget, n))


# --- BORRADORES DE LA FICHA ---
# Lo que se va escribiendo en «Alta manual» o en «Editar ficha» se guarda solo en Supabase (tabla borradores_ficha),
# por usuario. Si la página se reinicia (Streamlit Cloud se reinicia con cada push o si se queda sin memoria) o la
# ventana se cierra sin guardar, al volver a abrir la ficha aparece «Recuperar lo que estabas escribiendo».
# Las fotos no se guardan en el borrador (hay que volver a subirlas). Si la tabla no existe, no hace nada.
_BORR_TABLA = "borradores_ficha"
_BORR_NADA = object()
_BORR_EXCLUIR = ("_btn_", "_guardar", "_sug_", "_uploader_foto", "_tot", "_cisi", "_cp_pct", "_cp_sin_iva",
                 "_cp_util", "_cuv", "_iva_sh", "_pci", "_ps_iva", "_ptv", "_pvcp_iva", "_subtotal", "_total_cp",
                 "_uvc", "_uvsi", "_sugerido")


def _borr_usuario():
   return str(st.session_state.get("login_usuario") or (st.session_state.get("user_info") or {}).get("nombre") or "")


def _borr_form(modelo_existente):
   return f"edit_{modelo_existente}" if modelo_existente is not None else "alta"


def _borr_valor(v):
   import datetime as _dt
   if v is None or isinstance(v, (bool, int, float, str)):
       return v
   if isinstance(v, _dt.date):
       return {"__fecha": v.isoformat()}
   if isinstance(v, (list, tuple)) and all(isinstance(x, (bool, int, float, str)) for x in v):
       return list(v)
   return _BORR_NADA


def _borr_capturar(prefix):
   """Los valores de los campos de la ficha (sin botones, fotos ni campos calculados)."""
   d = {}
   for k, v in list(st.session_state.items()):
       if not isinstance(k, str):
           continue
       if k.startswith(prefix + "_"):
           suf = k[len(prefix):]
           if any(x in suf for x in _BORR_EXCLUIR):
               continue
           val = _borr_valor(v)
           if val is not _BORR_NADA:
               d["c" + suf] = val
       elif k.startswith("num_") and k.endswith("_" + prefix) and isinstance(v, int):
           d["n" + k[: -len(prefix)]] = v              # cuántas compras / restauros / fletes… había
   return d


def _borr_leer(form):
   try:
       r = (supabase.table(_BORR_TABLA).select("datos,actualizado").eq("usuario", _borr_usuario())
            .eq("formulario", form).limit(1).execute().data)
       return r[0] if r else None
   except Exception:
       return None


def _borr_escribir(fila):
   try:
       supabase.table(_BORR_TABLA).upsert(fila).execute()
   except Exception:
       pass


# Un solo ayudante en segundo plano para los borradores: la ficha no espera a Supabase en cada cambio,
# y como es uno solo, los borradores se escriben en orden (el último siempre gana).
@st.cache_resource(show_spinner=False)
def _borr_ayudante():
   from concurrent.futures import ThreadPoolExecutor
   return ThreadPoolExecutor(max_workers=1, thread_name_prefix="borrador")


def _borr_guardar(form, datos):
   fila = {"usuario": _borr_usuario(), "formulario": form, "datos": datos,
           "actualizado": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
   try:
       _borr_ayudante().submit(_borr_escribir, fila)
   except Exception:
       _borr_escribir(fila)                            # si no se puede en segundo plano, como antes


def _borr_quitar(usuario, form):
   try:
       supabase.table(_BORR_TABLA).delete().eq("usuario", usuario).eq("formulario", form).execute()
   except Exception:
       pass


def _borr_borrar(form):
   # Por el mismo ayudante: así nunca se adelanta a un borrador que todavía se está guardando
   usuario = _borr_usuario()
   try:
       _borr_ayudante().submit(_borr_quitar, usuario, form)
   except Exception:
       _borr_quitar(usuario, form)


def _borr_recuperar(prefix, datos):
   """on_click de «Recuperar»: vuelve a poner en los campos lo que se había escrito."""
   import datetime as _dt
   ss = st.session_state
   for k, v in (datos or {}).items():
       if isinstance(v, dict) and "__fecha" in v:
           try:
               v = _dt.date.fromisoformat(v["__fecha"])
           except ValueError:
               continue
       if k.startswith("c"):
           ss[prefix + k[1:]] = v
       elif k.startswith("n"):
           ss[k[1:] + prefix] = v
   ss[f"_borr_visto_{prefix}"] = True
   ss[f"_borr_msg_{prefix}"] = "Se recuperó lo que estabas escribiendo. Revísalo y toca Guardar."


def _borr_descartar(prefix, form):
   _borr_borrar(form)
   st.session_state[f"_borr_visto_{prefix}"] = True


def _borr_aviso(prefix, form):
   """Arriba de la ficha: si hay un borrador sin guardar, ofrece recuperarlo. Devuelve True si está pendiente."""
   ss = st.session_state
   msg = ss.pop(f"_borr_msg_{prefix}", None)
   if msg:
       st.success("📝 " + msg + " (Las fotos no se guardan en el borrador: si habías elegido una, súbela de nuevo.)")
   if ss.get(f"_borr_visto_{prefix}"):
       return False
   b = _borr_leer(form)
   if not b or not b.get("datos"):
       ss[f"_borr_visto_{prefix}"] = True
       return False
   cuando = str(b.get("actualizado") or "")[:16].replace("T", " ")
   try:                                                # hora de México
       import datetime as _dt
       _f = _dt.datetime.fromisoformat(str(b.get("actualizado")).replace("Z", "+00:00"))
       cuando = (_f.astimezone(_dt.timezone(_dt.timedelta(hours=-6)))).strftime("%d/%m %H:%M")
   except Exception:
       pass
   with st.container(border=True):
       st.warning(f"📝 Tienes cambios **sin guardar** en esta ficha (del {cuando}). "
                  "¿Quieres recuperarlos?")
       c1, c2, _ = st.columns([1.2, 1, 2])
       c1.button("Recuperar lo que estaba escribiendo", type="primary", key=f"_borr_rec_{prefix}",
                 on_click=_borr_recuperar, args=(prefix, b["datos"]))
       c2.button("Descartar", key=f"_borr_des_{prefix}", on_click=_borr_descartar, args=(prefix, form))
   return True


def _borr_autoguardar(prefix, form, pendiente):
   """Al final de cada vuelta de la ficha: si algo cambió desde que se abrió, guarda el borrador."""
   ss = st.session_state
   actual = _borr_capturar(prefix)
   firma = json.dumps(actual, sort_keys=True, default=str)
   base_k = f"_borr_base_{prefix}"
   if ss.pop(f"_borr_reset_{prefix}", False) or base_k not in ss:
       ss[base_k] = firma                              # recién abierta o recién guardada: punto de partida
       ss[f"_borr_ult_{prefix}"] = firma
       return
   if pendiente or firma == ss[base_k] or firma == ss.get(f"_borr_ult_{prefix}"):
       return
   _borr_guardar(form, actual)
   ss[f"_borr_ult_{prefix}"] = firma


@_fragmento
def render_formulario_producto(datos_previos={}, modelo_existente=None):
   """Ficha (alta o edición): el formulario a la izquierda y la foto a la derecha, que acompaña el scroll.
   En pantallas angostas la foto queda arriba (CSS «ficha_foto_» al principio del archivo)."""
   version_alta = st.session_state.get("alta_version", 0)
   prefix = f"edit_{modelo_existente}" if modelo_existente is not None else f"nuevo_prod_{version_alta}"
   _borr_f = _borr_form(modelo_existente)
   _borr_pend = _borr_aviso(prefix, _borr_f)
   cuerpo, lado = st.columns([3.3, 1], gap="medium")
   with lado:
       with st.container(key=f"ficha_foto_{prefix}", border=True):
           nueva_foto = _tarjeta_foto(prefix, modelo_existente)
           # «Guardar» fijo debajo de la foto (acompaña el scroll): es el botón para guardar la ficha
           guardar_arriba = st.button("💾 Guardar", type="primary", use_container_width=True,
                                      key=f"{prefix}_guardar_lado")
           lado_guardar = (guardar_arriba, st.container())     # aquí salen los avisos al guardar desde la tarjeta
       import streamlit.components.v1 as _componentes
       _componentes.html(_SEGUIR_SCROLL_JS, height=0)     # mueve la tarjeta con el scroll
   with cuerpo:
       _formulario_producto(datos_previos, modelo_existente, nueva_foto, lado_guardar)
   _borr_autoguardar(prefix, _borr_f, _borr_pend)


def _formulario_producto(datos_previos, modelo_existente, nueva_foto_manual, lado_guardar=None):
   """lado_guardar = (¿se tocó «Guardar» en la tarjeta de la foto?, contenedor de la tarjeta para los avisos)."""
   is_edit = modelo_existente is not None
   # En el alta, el prefijo lleva un número de versión: al guardar bien se sube la versión
   # y todos los campos se crean de nuevo (vacíos). Si hay error, la versión no cambia
   # y el formulario conserva lo que se capturó.
   version_alta = st.session_state.get("alta_version", 0)
   prefix = f"edit_{modelo_existente}" if is_edit else f"nuevo_prod_{version_alta}"
   if not is_edit:
       aviso_ok = st.session_state.pop("alta_aviso_ok", None)
       if aviso_ok:
           st.success(aviso_ok)
           st.balloons()                                   # 🎈 producto nuevo guardado
   siguiente_modelo = obtener_siguiente_modelo() if not is_edit and 'obtener_siguiente_modelo' in globals() else ""
  
   st.header("1. SECCIÓN PRODUCTO")
   col1, col2 = st.columns(2)
   with col1:
       if is_edit:
           modelo = st.text_input("MODELO", value=str(modelo_existente), disabled=True, key=f"{prefix}_modelo")
       else:
           st.session_state.setdefault(f"{prefix}_sugerido", str(siguiente_modelo))   # el número que propuso la página
           modelo = st.text_input("MODELO *", value=str(datos_previos.get("MODELO", siguiente_modelo)), key=f"{prefix}_modelo").strip()
          
       nombre = st.text_input("NOMBRE *", value=str(datos_previos.get("NOMBRE", "")), key=f"{prefix}_nombre")
       st.caption(f"CARACTERES DEL NOMBRE: **{len(nombre)}**")
      
       descripcion = st.text_area("DESCRIPCIÓN / FICHA TÉCNICA", value=str(datos_previos.get("DESCRIPCION", "")), height=100, key=f"{prefix}_desc")
       cedula = st.text_area("CÉDULA CURATORIAL", value=str(datos_previos.get("CEDULA_CURATORIAL", "")), height=100, key=f"{prefix}_cedula")
       st.caption(f"CARACTERES CÉDULA CURATORIAL: **{len(cedula)}**")
       with st.expander("Redactar con ChatGPT"):
           if not nombre.strip():
               st.info("Escribe primero el NOMBRE del producto.")
           else:
               tipo = st.radio("¿Qué quieres redactar?", list(PROMPTS_IA.keys()),
                               horizontal=True, key=f"{prefix}_ia_tipo")
               prompt_ia = PROMPTS_IA[tipo].format(nombre=nombre.strip())


               st.caption("1️⃣ Copia el prompt (icono arriba a la derecha del recuadro)")
               st.code(prompt_ia, language=None)


               st.caption("2️⃣ Abre el proyecto, pega el prompt y agrega la foto")
               st.link_button("Abrir mi proyecto en ChatGPT", PROYECTO_CHATGPT_URL,
                              use_container_width=True, key=f"{prefix}_ia_proj")


               st.caption("3️⃣ Copia la respuesta y pégala en el campo de abajo")


   with col2:
       c_dim1, c_dim2, c_dim3, c_dim4 = st.columns(4)
       with c_dim1:
           alto = st.text_input("ALTO (cm)", value=str(datos_previos.get("ALTO", "")), key=f"{prefix}_alto")
       with c_dim2:
           largo = st.text_input("LARGO (cm)", value=str(datos_previos.get("LARGO", "")), key=f"{prefix}_largo")
       with c_dim3:
           ancho = st.text_input("ANCHO/PROF (cm)", value=str(datos_previos.get("ANCHO_PROF", "")), key=f"{prefix}_ancho")
       with c_dim4:
           peso = st.text_input("PESO (kg)", value=str(datos_previos.get("PESO", "")), key=f"{prefix}_peso")


       disp_opts = ["Disponible (vacío)", "v - VENDIDO", "r - RESERVADO (cotización)"]
       _disp_prev = str(datos_previos.get("DISP", datos_previos.get("DISPONIBILIDAD", "")) or "").strip().lower()
       disp_idx = {"v": 1, "r": 2}.get(_disp_prev, 0)
       c_disp, c_cant = st.columns([3, 1])
       disp_sel = c_disp.selectbox("DISPONIBILIDAD", disp_opts, index=disp_idx, key=f"{prefix}_disp",
                                   help="RESERVADO lo pone solo una cotización vigente; se libera al vencer o cancelarse.")
       disponibilidad = "v" if "VENDIDO" in disp_sel else ("r" if "RESERVADO" in disp_sel else "")
       # CANTIDAD: unidades que quedan. Con más de 1, cada pedido descuenta las que vende; al llegar a 0 queda vendido.
       # Regla: VENDIDO = 0 unidades; disponible o reservado = al menos 1.
       _ped_unid = datos_previos.get("UNIDADES_PEDIDOS") or {}
       _cant_prev = str(datos_previos.get("CANTIDAD", "1") if str(datos_previos.get("CANTIDAD", "")).strip() else "1")
       if _disp_prev == "v" and not _ped_unid and to_float(_cant_prev, 1.0) <= 1:
           _cant_prev = "0"                      # fichas viejas vendidas que quedaron con 1
       # UNIDADES COMPRADAS (reabasto): el campo está junto al costo de la Compra #1 y queda VACÍO después de guardar.
       # Al guardar con un número: se suma a CANTIDAD y a las piezas compradas en total (UNIDADES_COMPRADAS), y
       # Caudal registra esas piezas × el costo por pieza. Ejemplo: quedaban 2, compraste 5 → CANTIDAD 7.
       # Ficha nueva: CANTIDAD = las unidades compradas.
       _tenia_unid = bool(str(datos_previos.get("UNIDADES_COMPRADAS") or "").strip())
       _unid_total_prev = max(int(to_float(datos_previos.get("UNIDADES_COMPRADAS"), 1.0)), 1) if _tenia_unid else 1
       # La clave lleva el total: al guardar el total cambia y el campo aparece vacío otra vez
       _k_agregar = f"{prefix}_unid_agregar_{_unid_total_prev}"
       _k_original = f"{prefix}_unid_original"
       _k_lote = f"{prefix}_costo_lote_{_unid_total_prev}"     # costo por pieza de ESTE reabasto
       # Ficha vieja de un lote (anterior a este campo): Caudal contó su compra como 1 pieza. Se puede corregir una vez.
       _legacy_lote = is_edit and not _tenia_unid and (to_float(_cant_prev, 1.0) > 1 or bool(_ped_unid))
       # Los campos se dibujan más abajo; aquí se lee lo que tienen escrito (Streamlit ya lo trae en session_state)
       unid_agregar = max(int(to_float(st.session_state.get(_k_agregar), 0.0)), 0)
       unid_original = max(int(to_float(st.session_state.get(_k_original), 0.0)), 0) if _legacy_lote else 0
       _base_total = unid_original or (_unid_total_prev if is_edit else 0)
       unidades_compradas = max(_base_total + unid_agregar, 1)
       v_cantidad = c_cant.text_input("CANTIDAD", value=_cant_prev, key=f"{prefix}_cantidad",
                                      help="Unidades disponibles. VENDIDO = 0. Si hay más de una, cada pedido descuenta las "
                                           "que vende y al llegar a 0 la ficha queda VENDIDA sola. Si cancelan el pedido, vuelven.")
       cantidad = max(int(to_float(v_cantidad, 1.0)), 0)
       if _ped_unid:
           c_cant.caption("Vendidas en pedidos: " + ", ".join(f"{n}: {u}" for n, u in sorted(_ped_unid.items())))
       if disponibilidad == "v":
           cantidad = 0                          # vendido: no quedan unidades
       elif cantidad <= 0 and not (disponibilidad == "r" and _disp_prev == "r"):
           if _disp_prev == "v":
               cantidad = 1                      # la pasaron de vendida a disponible: al menos 1
           else:
               disponibilidad = "v"              # pusieron 0 unidades: vendida
       _quedan = 0                               # piezas que había antes del reabasto (para el costo promedio)
       if unid_agregar:                          # reabasto: se suman a lo que queda (si estaba vendida, quedaban 0)
           _quedan = cantidad if (is_edit and disponibilidad != "v") else 0
           cantidad = _quedan + unid_agregar
           disponibilidad = "" if disponibilidad == "v" else disponibilidad
           c_cant.caption(f"Al guardar: **{cantidad}** (+{unid_agregar} compradas)")


       ubicacion_opts = ["1 - Showroom", "2 - Santa Fe", "3 - Antara", "4 - Lilly", "5 - Bodega"]
       ubic_idx = 0
       val_u_prev = str(datos_previos.get("UBICACION", ""))
       for i, u in enumerate(ubicacion_opts):
           if val_u_prev == u or val_u_prev.startswith(u[0]):
               ubic_idx = i
       ubicacion = st.selectbox("UBICACIÓN", ubicacion_opts, index=ubic_idx, key=f"{prefix}_ubic")


       categoria_opts = ["1 - Muebles", "2 - Objetos", "3 - Libros", "4 - Arte", "5 - Grafica"]
       cat_idx = 0
       val_c_prev = str(datos_previos.get("CATEGORIA", ""))
       for i, c in enumerate(categoria_opts):
           if val_c_prev == c or val_c_prev.startswith(c[0]):
               cat_idx = i
       categoria = st.selectbox("CATEGORÍA", categoria_opts, index=cat_idx, key=f"{prefix}_cat")


       subcategoria = st.text_input("SUBCATEGORÍA", value=str(datos_previos.get("SUBCATEGORÍA", "")), key=f"{prefix}_subcat")
       etiquetas = st.text_input("ETIQUETAS", value=str(datos_previos.get("ETIQUETAS", "")), key=f"{prefix}_etiq")


       observaciones = st.text_area(
           "OBSERVACIONES (uso interno)",
           value=str(datos_previos.get("OBSERVACIONES", "")),
           height=100,
           placeholder="Notas internas, recordatorios, pendientes…",
           help="Solo para uso interno. No se publica ni se envía a Shopify.",
           key=f"{prefix}_observaciones"
   )


   st.divider()
   st.header("2. SECCIÓN CONSIGNACIÓN")
   # La sección «Venta» de antes (N° de pedido, vendedor, factura…) era del Excel: ya no se muestra, pero lo que
   # tenían las fichas se conserva tal cual al guardar.
   num_pedido, fecha_pedido = datos_previos.get("NUMERO_PEDIDO", ""), datos_previos.get("FECHA_PEDIDO", "")
   vendedor, factura = datos_previos.get("VENDEDOR", ""), datos_previos.get("FACTURA", "")
   fecha_factura, status_pago_entrega = datos_previos.get("FECHA_FACTURA", ""), datos_previos.get("STATUS_PAGO_ENTREGA", "")

   es_consig = st.checkbox("Este producto es en CONSIGNACIÓN", value=bool(datos_previos.get("CONSIGNACION")),
                           key=f"{prefix}_es_consig",
                           help="El costo base suma al TOTAL COSTO. Cuando la pieza se venda, aparece un aviso y queda en "
                                "Caudal → Pendientes por pagar para pagarle al consignador.")
   consignador = str(datos_previos.get("CONSIGNADOR", "") or "")
   fecha_consig = str(datos_previos.get("FECHA_CONSIGNACION", "") or "")
   costo_consig_txt = "" if to_float(datos_previos.get("COSTO_CONSIGNACION", 0)) == 0 else str(datos_previos.get("COSTO_CONSIGNACION"))
   if es_consig:
       k_consignador = f"{prefix}_consignador"
       cs1, cs2, cs3 = st.columns(3)
       consignador = cs1.text_input("CONSIGNADOR *", value=consignador, key=k_consignador)
       fecha_consig = cs2.text_input("FECHA EN QUE SE RECIBIÓ", value=fecha_consig, placeholder="10/oct/26",
                                     key=f"{prefix}_fecha_consig")
       costo_consig_txt = cs3.text_input("COSTO BASE DE CONSIGNACIÓN ($)", value=costo_consig_txt,
                                         key=f"{prefix}_costo_consig",
                                         help="Lo que se le paga al consignador cuando la pieza se vende.")
       # Nombres que ya existen: para no escribir al mismo consignador de dos formas
       try:
           import pendientes as _pend
           _sug = _pend.sugerir(_pend.consignadores(supabase), consignador)
       except Exception:
           _sug = []
       _sug = [n for n in _sug if n != consignador.strip()]
       if _sug:
           def _usar_consignador(k, n):
               st.session_state[k] = n
           cs1.caption("¿Es alguno de estos? Tócalo para usar el mismo nombre:")
           for _i, _n in enumerate(_sug):
               cs1.button(_n, key=f"{prefix}_sug_consig_{_i}", on_click=_usar_consignador, args=(k_consignador, _n))
   costo_consig = to_float(costo_consig_txt) if es_consig else 0.0


   st.divider()
   st.header("3. SECCIÓN COMPRA")
   pago_opts = ["1 - EFECTIVO", "2 - TRANSFERENCIA"]
   pago_quien_opts = ["1 - CAJA", "2 - ERNESTO", "3 - VIRIATO", "4 - CLAUDIA", "5 - MARY", "6 - ENSALADA DE IDEAS",
                      "7 - CAJA AUXILIAR"]


   def _idx(opciones, valor):
       """Posición de la opción guardada (por el número «1 - …» o el texto); 0 si no se encuentra."""
       v = str(valor or "").strip().upper()
       for i, o in enumerate(opciones):
           if v and (v == o.upper() or v.split(" ")[0] == o.split(" ")[0] or v in o.upper()):
               return i
       return 0

   def _num_bloques(clave, n_inicial):
       if clave not in st.session_state:
           st.session_state[clave] = max(1, n_inicial)
       return st.session_state[clave]

   def _sumar_bloques(clave, n):
       st.session_state[clave] = max(1, st.session_state.get(clave, 1) + n)

   def _botones_bloques(clave, etiqueta):
       # Sin st.rerun(): eso recargaba toda la página, cerraba la ventana de «Editar ficha» y se perdía lo
       # capturado. Con on_click el botón solo vuelve a dibujar el formulario, ya con el bloque nuevo.
       b1, b2, _ = st.columns([2, 2, 4])
       b1.button(f"Añadir otra {etiqueta}" if etiqueta == "compra" else f"Añadir otro {etiqueta}",
                 key=f"{prefix}_btn_add_{etiqueta}", on_click=_sumar_bloques, args=(clave, 1))
       if st.session_state[clave] > 1:
           b2.button(f"Quitar la última" if etiqueta == "compra" else "Quitar el último",
                     key=f"{prefix}_btn_del_{etiqueta}", on_click=_sumar_bloques, args=(clave, -1))

   def _estado_pago(d_b, clave_w):
       """Casilla «Pendiente por pagar» de un costo. Marcada: no se descuenta de nadie al guardar; va a Caudal →
       Pendientes por pagar y se descuenta al pagarlo. Costo nuevo (todavía sin monto) → marcada; uno que ya tenía
       monto → como estaba. Si ya se pagó desde Pendientes, solo se muestra el pago."""
       if d_b.get("pagado_monto") is not None:
           st.caption(f"✅ Pagado desde Pendientes por pagar: ${to_float(d_b['pagado_monto']):,.2f} "
                      f"({d_b.get('pagado_info') or ''}). Cambiar el costo aquí ya no modifica Caudal.")
           return {k: d_b.get(k) for k in ("pagado_monto", "pagado_info", "pagado_cuenta", "pagado_medio")} | {"pend": False}
       # ANTICIPO: se pagó una parte. El anticipo va a Caudal (de quien pagó) y el saldo a Pendientes por pagar;
       # al pagar el saldo desde Pendientes entra a Caudal como otro movimiento. La ficha solo muestra el costo.
       saldo_hecho = {k: d_b.get(k) for k in ("saldo_pagado", "saldo_info", "saldo_cuenta", "saldo_medio")
                      if d_b.get(k) is not None}
       ant_prev = to_float(d_b.get("ant"))
       if ant_prev > 0 and not st.session_state.get(f"{clave_w}_ant_corr"):
           if saldo_hecho:
               st.caption(f"✅ Con anticipo; el saldo ya se pagó desde Pendientes ({d_b.get('saldo_info') or ''}).")
           else:
               st.caption("🕓 Con anticipo: el saldo está en Caudal → Pendientes por pagar.")
           if not saldo_hecho:
               st.checkbox("Corregir el anticipo", key=f"{clave_w}_ant_corr")
           return {"pend": False, "ant": ant_prev, **saldo_hecho}
       defecto = bool(d_b["pend"]) if "pend" in d_b else to_float(d_b.get("costo")) == 0
       e1, e2 = st.columns([3, 1])
       pend = e1.checkbox("Pendiente por pagar (se descuenta en Caudal recién al pagarlo)", value=defecto, key=clave_w)
       ant_txt = e2.text_input("ANTICIPO ($)", value=(f"{ant_prev:g}" if ant_prev else ""), placeholder="0",
                               key=f"{clave_w}_ant",
                               help="Si se pagó solo una parte: el anticipo se descuenta en Caudal de quien pagó y "
                                    "el saldo queda en Pendientes por pagar. En la ficha solo queda el costo.")
       ant = round(to_float(ant_txt), 2)
       if ant > 0:
           return {"pend": False, "ant": ant}
       return {"pend": bool(pend)}

   # ---------- Datos de Compra (puede haber varias; cada una con su costo) ----------
   st.subheader("Datos de Compra")
   lista_compras = datos_previos.get("COMPRAS") or []
   if not lista_compras:      # producto anterior: una sola compra con los campos sueltos
       lista_compras = [{
           "prov": str(datos_previos.get("PROVEEDOR_COMPRA", "")),
           "fp": str(datos_previos.get("FORMA_PAGO_COMPRA", "")),
           "qp": str(datos_previos.get("QUIEN_PAGO_COMPRA", "")),
           "fadq": str(datos_previos.get("FECHA_ADQUISICION", "")),
           "costo": datos_previos.get("COSTO_ADQUISICION", ""),
           "fpago": str(datos_previos.get("FECHA_PAGO_COMPRA", "")),
           "notas": str(datos_previos.get("NOTAS_FORMA_PAGO_COMPRA", "")),
       }]
   num_comp_key = f"num_comp_{prefix}"
   compras_capturadas = []
   for i_c in range(_num_bloques(num_comp_key, len(lista_compras))):
       d_c = lista_compras[i_c] if i_c < len(lista_compras) else {}
       n = i_c + 1
       st.markdown(f"**Compra #{n}**")
       k1, k2, k3 = st.columns(3)
       c_prov = k1.text_input(f"PROVEEDOR DE COMPRA #{n}", value=str(d_c.get("prov", "") or ""), key=f"{prefix}_provcompra_{i_c}")
       _sug_proveedor(k1, "compra", f"{prefix}_provcompra_{i_c}", c_prov)
       c_fp = k2.selectbox(f"FORMA DE PAGO A COMPRA #{n}", pago_opts, index=_idx(pago_opts, d_c.get("fp")), key=f"{prefix}_fp_compra_{i_c}")
       c_qp = k3.selectbox(f"QUIÉN PAGÓ (COMPRA) #{n}", pago_quien_opts, index=_idx(pago_quien_opts, d_c.get("qp")), key=f"{prefix}_qp_compra_{i_c}")
       if i_c == 0:       # UNIDADES COMPRADAS (reabasto) junto al costo de la primera compra
           if is_edit:
               k4, k5, k_u, k_l, k6 = st.columns([1, 1, 0.8, 0.9, 1])
               k_l.text_input("COSTO POR PIEZA DEL REABASTO ($)", value="", placeholder="mismo", key=_k_lote,
                              help="Lo que costó cada pieza de ESTE reabasto. Caudal descuenta unidades × este costo y "
                                   "el costo por pieza de la ficha queda como el PROMEDIO de lo que hay en existencia. "
                                   "Vacío = mismo costo que la Compra #1.")
           else:
               k4, k5, k_u, k6 = st.columns([1, 1, 0.8, 1])
           k_u.text_input("UNIDADES COMPRADAS", value="", placeholder="0", key=_k_agregar,
                          help="Las piezas que compraste ahora. Al guardar se suman a CANTIDAD, Caudal registra "
                               "unidades × costo por pieza y el campo queda vacío para el próximo reabasto.")
       else:
           k4, k5, k6 = st.columns(3)
       c_fadq = k4.text_input(f"FECHA ADQUISICIÓN #{n}", value=str(d_c.get("fadq", "") or ""), placeholder="10/oct/26", key=f"{prefix}_fadq_compra_{i_c}")
       costo_prev = d_c.get("costo", "")
       c_costo = k5.text_input(f"COSTO ADQUISICIÓN #{n} ($)", value="" if costo_prev in (None, "", 0, 0.0) else str(costo_prev), key=f"{prefix}_c_adq_{i_c}")
       c_fpago = k6.text_input(f"FECHA DE PAGO COMPRA #{n}", value=str(d_c.get("fpago", "") or ""), placeholder="10/oct/26", key=f"{prefix}_fpagocompra_{i_c}")
       if i_c == 0:
           if _legacy_lote:
               st.text_input("PIEZAS DE LA COMPRA ORIGINAL (solo corrige Caudal)", value="", placeholder="1",
                             key=_k_original,
                             help="Ficha anterior a «unidades compradas»: Caudal registró la compra como 1 pieza. "
                                  "Escribe cuántas piezas trajo esa compra (p. ej. 5) y Caudal registra la diferencia. "
                                  "No cambia la CANTIDAD.")
           _c_guardado = to_float(d_c.get("costo"), 0.0)
           _c_base = to_float(c_costo, 0.0)
           _costo_u = (to_float(st.session_state.get(_k_lote), 0.0) if is_edit else 0.0)
           if not _costo_u and is_edit and unid_agregar and _c_guardado > 0 and abs(_c_base - _c_guardado) > 0.004:
               _costo_u, _c_base = _c_base, _c_guardado     # cambiaron el costo #1 junto con el reabasto = precio del lote
           _costo_u = _costo_u or _c_base
           _prom_txt = ""
           if unid_agregar and is_edit and abs(_costo_u - _c_base) > 0.004:
               _prom = (_quedan * _c_base + unid_agregar * _costo_u) / (_quedan + unid_agregar)
               _prom_txt = (f" Costo por pieza al guardar: **${_prom:,.2f}** (promedio de {_quedan} que quedan "
                            f"+ {unid_agregar} nuevas).")
           if unid_agregar or unid_original or unidades_compradas > 1:
               st.caption(
                   (f"Reabasto: **+{unid_agregar}** piezas × ${_costo_u:,.2f} = **${unid_agregar * _costo_u:,.2f}** a Caudal. "
                    if unid_agregar else "")
                   + f"Piezas compradas en total: {unidades_compradas}." + _prom_txt)
           if unid_agregar and d_c.get("pagado_monto") is not None:
               st.warning("Esta compra se pagó desde Pendientes por pagar: el reabasto NO se registra solo en Caudal. "
                          "Regístralo a mano en Caudal (Gasto) o agrégalo como otra compra.")
       c_notas = st.text_input(f"NOTAS FORMA PAGO COMPRA #{n}", value=str(d_c.get("notas", "") or ""), key=f"{prefix}_notaspagocompra_{i_c}")
       c_extra = _estado_pago(d_c, f"{prefix}_pend_compra_{i_c}")
       compras_capturadas.append({"prov": c_prov, "fp": c_fp, "qp": c_qp, "fadq": c_fadq, "costo": to_float(c_costo),
                                  "fpago": c_fpago, "notas": c_notas, "_txt": c_costo, **c_extra})
   _botones_bloques(num_comp_key, "compra")
   # Reabasto a otro precio: Caudal descuenta cada lote con su costo (unidades × costo del lote) y la ficha queda con
   # el costo PROMEDIO de lo que hay en existencia. «monto_caudal» (en la Compra #1) = lo que salió en total por todos
   # los lotes; Caudal lo usa en vez de costo × unidades compradas.
   _d0 = lista_compras[0] if lista_compras else {}
   _monto_prev = None if _d0.get("monto_caudal") in (None, "") else to_float(_d0.get("monto_caudal"))
   _costo_lote_reab = compras_capturadas[0]["costo"] if compras_capturadas else None
   if is_edit and compras_capturadas and (unid_agregar or _monto_prev is not None):
       _cc0 = compras_capturadas[0]
       _costo_ant = to_float(_d0.get("costo"), 0.0)       # costo por pieza que estaba guardado
       _costo_hoy = _cc0["costo"]                          # si lo corrigieron, la corrección vale para las piezas de antes
       _costo_lote_campo = to_float(st.session_state.get(_k_lote), 0.0) if unid_agregar else 0.0
       if unid_agregar and not _costo_lote_campo and _costo_ant > 0 and abs(_costo_hoy - _costo_ant) > 0.004:
           # Reabasto sin «costo del reabasto» pero con el COSTO #1 cambiado: ese es el precio del lote nuevo,
           # no una corrección de las piezas de antes
           _costo_lote_campo, _costo_hoy = _costo_hoy, _costo_ant
       _monto = ((_monto_prev if _monto_prev is not None else _costo_ant * _base_total)
                 + (_costo_hoy - _costo_ant) * _base_total)
       if unid_agregar:
           _costo_lote_reab = _costo_lote_campo or _costo_hoy
           _monto += unid_agregar * _costo_lote_reab
           _cc0["costo"] = round((_quedan * _costo_hoy + unid_agregar * _costo_lote_reab) / (_quedan + unid_agregar), 2)
           _cc0["_txt"] = _cc0["_txt"] or str(_cc0["costo"])
       _cc0["monto_caudal"] = round(_monto, 2)
   requerimientos = st.text_input("REQUERIMIENTOS", value=str(datos_previos.get("REQUERIMIENTOS", "")), key=f"{prefix}_req")
   # Campos sueltos de siempre = la primera compra (los usan la búsqueda y las cargas de Excel)
   _c0 = compras_capturadas[0]
   prov_compra, forma_pago_compra, quien_pago_compra = _c0["prov"], _c0["fp"], _c0["qp"]
   fecha_adquisicion_compra, fecha_pago_compra, notas_pago_compra = _c0["fadq"], _c0["fpago"], _c0["notas"]

   # ---------- Datos de Restauro (varios; cada uno con su costo) ----------
   st.subheader("Datos de Restauro")
   lista_restauradores = datos_previos.get("RESTAURADORES", [])
   if not lista_restauradores:
       lista_restauradores = [{
           "prov": str(datos_previos.get("PROVEEDOR_RESTAURO", "")),
           "fp": str(datos_previos.get("FORMA_PAGO_RESTAURO", "1 - EFECTIVO")),
           "qp": str(datos_previos.get("QUIEN_PAGO_RESTAURO", "1 - CAJA")),
           "fecha": str(datos_previos.get("FECHA_PAGO_RESTAURO", "")),
           "notas": str(datos_previos.get("NOTAS_FORMA_PAGO_RESTAURO", ""))
       }]
   # Productos anteriores: el costo de restauro estaba solo en Costos; pasa al primer restaurador
   if not any("costo" in r for r in lista_restauradores) and lista_restauradores:
       lista_restauradores = [dict(r) for r in lista_restauradores]
       lista_restauradores[0]["costo"] = datos_previos.get("COSTO_RESTAURO", "")

   num_rest_key = f"num_rest_{prefix}"
   restauradores_capturados = []
   for idx_r in range(_num_bloques(num_rest_key, len(lista_restauradores))):
       d_r = lista_restauradores[idx_r] if idx_r < len(lista_restauradores) else {}
       n = idx_r + 1
       st.markdown(f"**Restaurador #{n}**")
       cr1, cr2, cr3 = st.columns(3)
       p_rest = cr1.text_input(f"PROVEEDOR DE RESTAURO #{n}", value=str(d_r.get("prov", "") or ""), key=f"{prefix}_pr_{idx_r}")
       _sug_proveedor(cr1, "restauro", f"{prefix}_pr_{idx_r}", p_rest)
       fp_rest = cr2.selectbox(f"FORMA DE PAGO RESTAURO #{n}", pago_opts, index=_idx(pago_opts, d_r.get("fp")), key=f"{prefix}_fpr_{idx_r}")
       qp_rest = cr3.selectbox(f"QUIÉN PAGÓ (RESTAURO) #{n}", pago_quien_opts, index=_idx(pago_quien_opts, d_r.get("qp")), key=f"{prefix}_qpr_{idx_r}")
       cr4, cr5, cr6 = st.columns(3)
       f_rest = cr4.text_input(f"FECHA DE PAGO RESTAURO #{n}", value=str(d_r.get("fecha", "") or ""), placeholder="10/oct/26", key=f"{prefix}_fpr_fecha_{idx_r}")
       costo_prev = d_r.get("costo", "")
       c_rest_txt = cr5.text_input(f"COSTO RESTAURO #{n} ($)", value="" if costo_prev in (None, "", 0, 0.0) else str(costo_prev), key=f"{prefix}_c_rest_{idx_r}")
       n_rest = cr6.text_input(f"NOTAS FORMA PAGO RESTAURO #{n}", value=str(d_r.get("notas", "") or ""), key=f"{prefix}_npr_{idx_r}")
       r_extra = _estado_pago(d_r, f"{prefix}_pend_rest_{idx_r}")
       restauradores_capturados.append({
           "prov": p_rest, "fp": fp_rest, "qp": qp_rest, "fecha": f_rest, "notas": n_rest,
           "costo": to_float(c_rest_txt), "_txt": c_rest_txt, **r_extra,
       })
   _botones_bloques(num_rest_key, "restaurador")

   # ---------- Costo financiero, Fletes y Otros costos (varios; cada uno con quién pagó, para Caudal) ----------
   def _bloques_gasto(titulo, clave_lista, clave_total, nombre, etiqueta, corto):
       """Bloques con los mismos datos que Restauro. Productos anteriores: el monto suelto que tenían (clave_total)
       pasa al primer bloque. Devuelve la lista capturada."""
       st.subheader(titulo)
       lista = datos_previos.get(clave_lista) or []
       if not lista:
           total_viejo = datos_previos.get(clave_total, "")
           lista = [{"costo": "" if to_float(total_viejo) == 0 else total_viejo}]
       clave_n = f"num_{corto}_{prefix}"
       capturados = []
       for i in range(_num_bloques(clave_n, len(lista))):
           d_b = lista[i] if i < len(lista) else {}
           n = i + 1
           st.markdown(f"**{nombre} #{n}**")
           g1, g2, g3 = st.columns(3)
           prov = g1.text_input(f"PROVEEDOR {nombre.upper()} #{n}", value=str(d_b.get("prov", "") or ""), key=f"{prefix}_{corto}_prov_{i}")
           _sug_proveedor(g1, {"fin": "financiero", "otros": "otro"}.get(corto, corto), f"{prefix}_{corto}_prov_{i}", prov)
           fp = g2.selectbox(f"FORMA DE PAGO {nombre.upper()} #{n}", pago_opts, index=_idx(pago_opts, d_b.get("fp")), key=f"{prefix}_{corto}_fp_{i}")
           qp = g3.selectbox(f"QUIÉN PAGÓ ({nombre.upper()}) #{n}", pago_quien_opts, index=_idx(pago_quien_opts, d_b.get("qp")), key=f"{prefix}_{corto}_qp_{i}")
           g4, g5, g6 = st.columns(3)
           fecha_b = g4.text_input(f"FECHA DE PAGO {nombre.upper()} #{n}", value=str(d_b.get("fecha", "") or ""), placeholder="10/oct/26", key=f"{prefix}_{corto}_fecha_{i}")
           costo_prev = d_b.get("costo", "")
           costo_txt = g5.text_input(f"COSTO {nombre.upper()} #{n} ($)", value="" if costo_prev in (None, "", 0, 0.0) else str(costo_prev), key=f"{prefix}_{corto}_costo_{i}")
           notas_b = g6.text_input(f"NOTAS {nombre.upper()} #{n}", value=str(d_b.get("notas", "") or ""), key=f"{prefix}_{corto}_notas_{i}")
           b_extra = _estado_pago(d_b, f"{prefix}_{corto}_pend_{i}")
           capturados.append({"prov": prov, "fp": fp, "qp": qp, "fecha": fecha_b, "notas": notas_b,
                              "costo": to_float(costo_txt), "_txt": costo_txt, **b_extra})
       _botones_bloques(clave_n, etiqueta)
       return capturados

   financieros_capturados = _bloques_gasto("Costo Financiero", "COSTOS_FINANCIEROS", "COSTO_FINANCIERO",
                                           "Costo financiero", "costo financiero", "fin")
   fletes_capturados = _bloques_gasto("Fletes", "FLETES", "COSTO_FLETES", "Flete", "flete", "flete")
   otros_capturados = _bloques_gasto("Otros Costos", "OTROS_COSTOS_DETALLE", "OTROS_COSTOS", "Otro costo",
                                     "costo", "otros")


   st.divider()
   st.header("4. SECCIÓN COSTOS, SHOWROOM Y CASA PALACIO")
   # ---------- COSTOS BASE (manuales) ----------
   st.subheader("Registro de Costos Base")
   col_c1, col_c2, col_c3 = st.columns(3)
   # Totales automáticos: suma de los costos de cada bloque de la sección 3
   def _hay_txt(bloques):
       return "x" if any(hay(b["_txt"]) for b in bloques) else ""

   def _suma(bloques):
       return round(sum(b["costo"] for b in bloques), 2)

   v_costo_adq, v_costo_rest = _hay_txt(compras_capturadas), _hay_txt(restauradores_capturados)
   v_costo_fin, v_costo_fletes = _hay_txt(financieros_capturados), _hay_txt(fletes_capturados)
   v_otros_costos = _hay_txt(otros_capturados)
   tot_adq, tot_rest = _suma(compras_capturadas), _suma(restauradores_capturados)
   tot_fin, tot_fletes, tot_otros = _suma(financieros_capturados), _suma(fletes_capturados), _suma(otros_capturados)
   with col_c1:
       mostrar_calculado("COSTO ADQUISICIÓN TOTAL ($)", tot_adq if v_costo_adq else None, f"{prefix}_c_adq_tot",
                         "Suma de los costos de adquisición de cada compra")
       mostrar_calculado("COSTO FINANCIERO TOTAL ($)", tot_fin if v_costo_fin else None, f"{prefix}_c_fin_tot",
                         "Suma de cada costo financiero (sección 3)")
   with col_c2:
       mostrar_calculado("COSTO RESTAURO TOTAL ($)", tot_rest if v_costo_rest else None, f"{prefix}_c_rest_tot",
                         "Suma de los costos de cada restaurador")
       mostrar_calculado("COSTO FLETES TOTAL ($)", tot_fletes if v_costo_fletes else None, f"{prefix}_c_fletes_tot",
                         "Suma de cada flete (sección 3)")
   v_costo_consig = "x" if es_consig and hay(costo_consig_txt) else ""
   with col_c3:
       mostrar_calculado("OTROS COSTOS TOTAL ($)", tot_otros if v_otros_costos else None, f"{prefix}_c_otros_tot",
                         "Suma de cada otro costo (sección 3)")
       if es_consig:
           mostrar_calculado("COSTO CONSIGNACIÓN TOTAL ($)", costo_consig if v_costo_consig else None,
                             f"{prefix}_c_consig_tot", "Sección 2: lo que se le paga al consignador")
   c_adq, c_fin, c_rest = tot_adq, tot_fin, tot_rest
   c_fletes, c_otros = tot_fletes, tot_otros
   # TOTAL COSTO. Si el producto viejo no tenía desglose pero sí un total (o costo registrado), se respeta.
   hay_costos = any(hay(x) for x in [v_costo_adq, v_costo_fin, v_costo_rest, v_costo_fletes, v_otros_costos,
                                       v_costo_consig])
   suma_costos = c_adq + c_fin + c_rest + c_fletes + c_otros + costo_consig
   total_previo = to_float(datos_previos.get("TOTAL_COSTO", 0)) or to_float(datos_previos.get("COSTO_REGISTRADO", 0))
   if hay_costos and suma_costos > 0:
       total_costo = suma_costos
   elif total_previo > 0:
       total_costo = total_previo
   elif hay_costos:
       total_costo = suma_costos
   else:
       total_costo = None
   mostrar_calculado("TOTAL COSTO ($)", total_costo, f"{prefix}_tot_costo",
                     "COSTO ADQUISICION + COSTO FINANCIERO + COSTO RESTAURO + COSTO FLETES + OTROS COSTOS"
                     + (" + COSTO BASE DE CONSIGNACIÓN" if es_consig else ""))
   if unidades_compradas > 1 and total_costo:
       _m0 = compras_capturadas[0].get("monto_caudal") if compras_capturadas else None
       if _m0 is None:
           st.caption(f"Costo por pieza. Piezas compradas en total: {unidades_compradas} → en Caudal: "
                      f"${total_costo * unidades_compradas:,.2f} (costo × {unidades_compradas}).")
       else:
           st.caption(f"Costo por pieza (la compra es el promedio de lo que hay en existencia). Piezas compradas en "
                      f"total: {unidades_compradas}. En Caudal la compra va por lotes: ${_m0:,.2f} en total.")
   st.divider()
   col_show, col_cp = st.columns(2)
   # ---------- SHOWROOM ----------
   with col_show:
       st.subheader("SHOWROOM")
       # Los espacios se crean en el orden en que se VEN y se llenan en el orden en que se CALCULAN,
       # así UTILIDAD BRUTA (manual) queda abajo aunque los campos de arriba dependan de ella.
       (c_sub, c_pci, c_iva, c_ub, c_psi,
        c_red, c_cisi, c_cuv, c_uvsi, c_uvc) = [st.container() for _ in range(10)]
       with c_ub:
           v_ub = st.text_input("UTILIDAD BRUTA ($)",
                                value=str(datos_previos.get("UTILIDAD_BRUTA", datos_previos.get("UTILIDAD_SHOWROOM", ""))),
                                key=f"{prefix}_ub")
       utilidad_bruta = to_float(v_ub) if hay(v_ub) else None
       subtotal = (total_costo + utilidad_bruta) if ok(total_costo, utilidad_bruta) else None
       with c_sub:
           mostrar_calculado("SUBTOTAL ($)", subtotal, f"{prefix}_subtotal", "TOTAL COSTO + UTILIDAD BRUTA")
       precio_com_int = (subtotal / 0.9) if ok(subtotal) else None
       with c_pci:
           mostrar_calculado("PRECIO COMISION INTERIORISTA ($)", precio_com_int, f"{prefix}_pci", "SUBTOTAL / 0.9")
       iva_sh = (precio_com_int * 0.16) if ok(precio_com_int) else None
       with c_iva:
           mostrar_calculado("IVA SHOWROOM ($)", iva_sh, f"{prefix}_iva_sh", "PRECIO COMISION INTERIORISTA * 16%")
       precio_sh_con_iva = (precio_com_int + iva_sh) if ok(precio_com_int, iva_sh) else None
       with c_psi:
           mostrar_calculado("PRECIO SHOWROOM CON IVA ($)", precio_sh_con_iva, f"{prefix}_ps_iva",
                             "PRECIO COMISION INTERIORISTA + IVA")
       with c_red:
           v_red_sh = st.text_input("REDONDEO SHOWROOM ($)", value=str(datos_previos.get("REDONDEO_SHOWROOM", "")), key=f"{prefix}_red_sh")
           if ok(precio_sh_con_iva):
               st.caption(f"Sugerido por regla de redondeo: **${aplicar_regla_redondeo(precio_sh_con_iva):,.2f}**")
       redondeo_sh = to_float(v_red_sh) if hay(v_red_sh) else None
       com_int_sin_iva = (precio_com_int - subtotal) if ok(precio_com_int, subtotal) else None
       with c_cisi:
           mostrar_calculado("COMISION INTERIORISTA SIN IVA ($)", com_int_sin_iva, f"{prefix}_cisi",
                             "PRECIO COMISION INTERIORISTA - SUBTOTAL")
       costo_mas_uv = (precio_com_int - com_int_sin_iva) if ok(precio_com_int, com_int_sin_iva) else None
       with c_cuv:
           mostrar_calculado("COSTO + UTILIDAD VIRIATHUS ($)", costo_mas_uv, f"{prefix}_cuv",
                             "PRECIO COMISION INTERIORISTA - COMISION INTERIORISTA SIN IVA")
       util_vir_sin_iva = (precio_com_int - com_int_sin_iva - total_costo) if ok(precio_com_int, com_int_sin_iva, total_costo) else None
       with c_uvsi:
           mostrar_calculado("UTILIDAD VIRIATHUS SIN IVA ($)", util_vir_sin_iva, f"{prefix}_uvsi",
                             "PRECIO COMISION INTERIORISTA - COMISION INTERIORISTA SIN IVA - TOTAL COSTO")
       util_vir_con_com = (com_int_sin_iva + util_vir_sin_iva) if ok(com_int_sin_iva, util_vir_sin_iva) else None
       with c_uvc:
           mostrar_calculado("UTILIDAD VIRIATHUS CON COMISION DE INTERIORISTA ($)", util_vir_con_com, f"{prefix}_uvc",
                             "COMISION INTERIORISTA SIN IVA + UTILIDAD VIRIATHUS SIN IVA")
   # ---------- CASA PALACIO ----------
   with col_cp:
       st.subheader("CASA PALACIO / C/P")
       factor_viriathus = st.number_input("FACTOR VIRIATHUS", value=float(to_float(datos_previos.get("FACTOR_VIRIATHUS", 1.4), 1.4)),
                                          min_value=0.0, step=0.05, format="%.2f", key=f"{prefix}_factor_vir")
       ptv_sin_iva = ((utilidad_bruta * factor_viriathus) + total_costo) if ok(utilidad_bruta, total_costo) else None
       mostrar_calculado("PRECIO TOTAL VIRIATHUS SIN IVA ($)", ptv_sin_iva, f"{prefix}_ptv",
                        "(UTILIDAD BRUTA * FACTOR VIRIATHUS) + TOTAL COSTO")






       pvcp_iva = (ptv_sin_iva / 0.65 * 1.16) if ok(ptv_sin_iva) else None
       mostrar_calculado("PRECIO DE VENTA CASA PALACIO CON IVA (I/0.65/1.16) ($)", pvcp_iva, f"{prefix}_pvcp_iva",
                         "PRECIO TOTAL VIRIATHUS SIN IVA / 0.65 * 1.16")
       v_pvcp_red = st.text_input("PRECIO DE VENTA CASA PALACIO CON IVA REDONDEADO ($)",
                                  value=str(datos_previos.get("CP_PRECIO_REDONDEADO", "")), key=f"{prefix}_pvcp_red")
       if ok(pvcp_iva):
           st.caption(f"Sugerido por regla de redondeo: **${aplicar_regla_redondeo(pvcp_iva):,.2f}**")
       pvcp_red = to_float(v_pvcp_red) if hay(v_pvcp_red) and to_float(v_pvcp_red) > 0 else None   # 0 = sin precio de C/P
       cp_sin_iva = (pvcp_red / 1.16) if ok(pvcp_red) else None
       mostrar_calculado("C/P PRECIO SIN IVA ($)", cp_sin_iva, f"{prefix}_cp_sin_iva",
                         "PRECIO CASA PALACIO CON IVA REDONDEADO / 1.16")
       cp_utilidad = (cp_sin_iva - ptv_sin_iva) if ok(cp_sin_iva, ptv_sin_iva) else None
       mostrar_calculado("C/P UTILIDAD ($)", cp_utilidad, f"{prefix}_cp_util",
                         "C/P PRECIO SIN IVA - PRECIO TOTAL VIRIATHUS SIN IVA")
       cp_pct = (cp_utilidad / cp_sin_iva * 100.0) if ok(cp_utilidad, cp_sin_iva) and cp_sin_iva > 0 else None
       mostrar_calculado("C/P % DE UTILIDAD (%)", cp_pct, f"{prefix}_cp_pct",
                         "(C/P UTILIDAD / C/P PRECIO SIN IVA) * 100")
       total_cp = (pvcp_red * cantidad) if ok(pvcp_red) else None
       mostrar_calculado("TOTAL ($)", total_cp, f"{prefix}_total_cp",
                         "PRECIO CASA PALACIO CON IVA REDONDEADO * CANTIDAD")


   # El único botón para guardar es «💾 Guardar», debajo de la foto (acompaña el scroll).
   # Los avisos (errores, «guardado») salen ahí mismo, a la vista.
   if lado_guardar and lado_guardar[0]:
       with lado_guardar[1]:
           if not modelo:
               st.error("El campo MODELO es obligatorio.")
               return
           if not " ".join(str(nombre or "").split()):
               st.error("Escribe el NOMBRE del producto: sin nombre no se guarda.")
               return
           if es_consig and not consignador.strip():
               st.error("Es en consignación: escribe el CONSIGNADOR (sección 2).")
               return

           # En alta: APARTAR el número antes de nada (insert, no upsert). La base no deja dos filas con el mismo
           # MODELO, así que si dos personas guardan el mismo número a la vez, solo una lo consigue: nunca se pisan.
           # Si el número era el que propuso la página y otra persona lo acaba de usar, se toma el siguiente libre.
           apartado = None
           modelo_pedido = modelo
           if not is_edit:
               auto = modelo == st.session_state.get(f"{prefix}_sugerido")
               for _ in range(10):
                   try:
                       supabase.table("productos").insert({"MODELO": modelo, "datos_json": json.dumps(
                           {"MODELO": modelo, "NOMBRE": " ".join(str(nombre or "").split())}, ensure_ascii=False)}).execute()
                       apartado = modelo
                       break
                   except Exception as ex_chk:
                       repetido = "23505" in str(ex_chk) or "duplicate key" in str(ex_chk)
                       if not repetido:
                           st.error(f"No se pudo guardar: {ex_chk}")
                           return
                       if not (auto and modelo.isdigit()):
                           st.error(f"El modelo '{modelo}' ya existe en el inventario. Cambia el número de MODELO; "
                                    "el formulario conserva tus datos.")
                           return
                       modelo = str(int(modelo) + 1)        # lo usó otra persona: probar con el siguiente
               if apartado is None:
                   st.error("No se encontró un número libre. Vuelve a intentar.")
                   return
               if modelo != modelo_pedido:
                   st.warning(f"El {modelo_pedido} lo acaba de usar otra persona: este producto se guarda como "
                              f"**{modelo}**.")

           def _soltar_numero():
               """Si algo falla después de apartar el número, se libera (se borra la fila apartada)."""
               if apartado:
                   try:
                       supabase.table("productos").delete().eq("MODELO", apartado).execute()
                   except Exception:
                       pass


           # SI SE SUBIÓ UNA FOTO NUEVA EN EL FORMULARIO, SUBIRLA PRIMERO A STORAGE
           info_foto = ""
           if nueva_foto_manual is not None:
               with st.spinner("Subiendo foto de portada a Supabase Storage..."):
                   try:
                       bytes_img, kb_antes, kb_despues = comprimir_foto(nueva_foto_manual.read())
                       info_foto = f" Foto comprimida: {kb_antes:,} KB → {kb_despues:,} KB."
                       nombre_remoto = f"{modelo}.jpg"
                       supabase.storage.from_("imagenes").upload(
                           path=nombre_remoto,
                           file=bytes_img,
                           file_options={"content-type": "image/jpeg", "upsert": "true"}
                       )
                   except Exception as ex_foto:
                       _soltar_numero()
                       st.error(f"No se pudo subir la foto: {ex_foto}. El producto NO se guardó; revisa y vuelve a intentar.")
                       return


           datos_guardar = {


               "MODELO": modelo, "NOMBRE": " ".join(str(nombre or "").split()), "DESCRIPCION": descripcion, "CEDULA_CURATORIAL": cedula,
               "OBSERVACIONES": observaciones,
               "ALTO": alto, "LARGO": largo, "ANCHO_PROF": ancho, "PESO": peso,
               "DISPONIBILIDAD": disponibilidad, "DISP": disponibilidad, "UBICACION": ubicacion,
               "CATEGORIA": categoria, "SUBCATEGORÍA": subcategoria, "ETIQUETAS": etiquetas,
               "CONSIGNACION": bool(es_consig), "CONSIGNADOR": " ".join(consignador.split()),
               "FECHA_CONSIGNACION": fecha_consig, "COSTO_CONSIGNACION": round(costo_consig, 2),
               "NUMERO_PEDIDO": num_pedido, "FECHA_PEDIDO": fecha_pedido, "VENDEDOR": vendedor,
               "FACTURA": factura, "FECHA_FACTURA": fecha_factura, "STATUS_PAGO_ENTREGA": status_pago_entrega,
               "PROVEEDOR_COMPRA": prov_compra, "FORMA_PAGO_COMPRA": forma_pago_compra,
               "QUIEN_PAGO_COMPRA": quien_pago_compra, "FECHA_PAGO_COMPRA": fecha_pago_compra,
               "NOTAS_FORMA_PAGO_COMPRA": notas_pago_compra, "FECHA_ADQUISICION": fecha_adquisicion_compra,
               "REQUERIMIENTOS": requerimientos,
               "COMPRAS": [{k: v for k, v in c.items() if k != "_txt"} for c in compras_capturadas],
               "RESTAURADORES": [{k: v for k, v in r.items() if k != "_txt"} for r in restauradores_capturados],
               "COSTOS_FINANCIEROS": [{k: v for k, v in b.items() if k != "_txt"} for b in financieros_capturados],
               "FLETES": [{k: v for k, v in b.items() if k != "_txt"} for b in fletes_capturados],
               "OTROS_COSTOS_DETALLE": [{k: v for k, v in b.items() if k != "_txt"} for b in otros_capturados],
               "COSTO_REGISTRADO": to_float(datos_previos.get("COSTO_REGISTRADO", 0)),  # campo ya no visible; se conserva el dato
               "COSTO_ADQUISICION": c_adq, "COSTO_FINANCIERO": c_fin, "COSTO_RESTAURO": c_rest,
               "COSTO_FLETES": c_fletes, "OTROS_COSTOS": c_otros,
               "TOTAL_COSTO": num(total_costo), "FACTOR_VIRIATHUS": factor_viriathus,
               "UTILIDAD_BRUTA": num(utilidad_bruta),
               "UTILIDAD_SHOWROOM": num(utilidad_bruta),                 # compatibilidad con datos/scripts anteriores
               "PRECIO_TOTAL_VIRIATHUS_SIN_IVA": num(ptv_sin_iva),
               "SUBTOTAL": num(subtotal),
               "PRECIO_SIN_COMISION_INTERIORISTA": num(subtotal),        # compatibilidad con datos/scripts anteriores
               "PRECIO_COMISION_INTERIORISTA": num(precio_com_int),
               "IVA_SHOWROOM": num(iva_sh), "PRECIO_SHOWROOM_CON_IVA": num(precio_sh_con_iva),
               "REDONDEO_SHOWROOM": num(redondeo_sh),
               "COMISION_INTERIORISTA_SIN_IVA": num(com_int_sin_iva),
               "COSTO_MAS_UTILIDAD_VIRIATHUS": num(costo_mas_uv),
               "UTILIDAD_VIRIATHUS_SIN_IVA": num(util_vir_sin_iva),
               "UTILIDAD_VIRIATHUS_CON_COMISION": num(util_vir_con_com),
               "PRECIO_CP_CON_IVA_CALCULADO": num(pvcp_iva), "CP_PRECIO_REDONDEADO": num(pvcp_red),
               "CP_PRECIO_SIN_IVA": num(cp_sin_iva), "CP_UTILIDAD": num(cp_utilidad),
               "CP_PORCENTAJE_UTILIDAD": num(cp_pct), "CANTIDAD": cantidad, "TOTAL_CP": num(total_cp),
               "UNIDADES_COMPRADAS": unidades_compradas,
               "REABASTOS": (list(datos_previos.get("REABASTOS") or [])
                             + ([{"unidades": unid_agregar, "fecha": time.strftime("%d/%m/%Y"),
                                  "costo": num(total_costo), "costo_lote": num(_costo_lote_reab)}]
                                if unid_agregar else [])),
               **({"UNIDADES_PEDIDOS": _ped_unid} if _ped_unid else {})
           }


           with st.spinner("Guardando en la base de datos..."):
               try:
                   res = guardar_producto_db(modelo, datos_guardar)
                   guardado_ok = bool(res.data)
                   error_guardado = None if guardado_ok else "Supabase no confirmó el guardado (respuesta vacía)."
               except Exception as ex:
                   guardado_ok, error_guardado = False, str(ex)

           if guardado_ok:
               try:
                   obtener_siguiente_modelo.clear()
                   _limpiar_memoria()          # que el producto nuevo aparezca ya en «últimos productos»
               except Exception:
                   pass
               # Caudal: los costos de compra / restauro que se cargaron o cambiaron restan a quien pagó
               if _HAY_CAUDAL:
                   try:
                       import caudal
                       caudal.sincronizar_ficha(supabase, modelo, datos_previos, datos_guardar,
                                                user.get("nombre") or user.get("role"))
                   except Exception as ex_caudal:
                       st.warning(f"El producto se guardó, pero no se pudo registrar en Caudal: {ex_caudal}")
               # Costos marcados «Pendiente por pagar» → Caudal · Pendientes por pagar
               try:
                   import pendientes as _pend
                   for _a in _pend.sincronizar_costos_ficha(supabase, modelo, datos_guardar,
                                                            user.get("nombre") or user.get("role")):
                       st.warning(_a)
               except Exception as ex_pend:
                   st.warning(f"El producto se guardó, pero no se pudieron registrar sus costos pendientes por pagar "
                              f"({ex_pend}). ¿Ya corriste en Supabase el SQL de pendientes?")
               # Consignación → Caudal · Pendientes por pagar
               aviso_consig = None
               if es_consig or datos_previos.get("CONSIGNACION"):
                   try:
                       import pendientes as _pend
                       aviso_consig = _pend.sincronizar_consignacion(supabase, modelo, datos_guardar,
                                                                     user.get("nombre") or user.get("role"))
                   except Exception as ex_consig:
                       aviso_consig = (f"El producto se guardó, pero no se pudo registrar la consignación en Pendientes "
                                       f"({ex_consig}). ¿Ya corriste en Supabase el SQL de pendientes?")
                   if aviso_consig:
                       st.warning(aviso_consig)
               _borr_borrar(_borr_form(modelo_existente))          # guardado: el borrador ya no hace falta
               st.session_state[f"_borr_reset_{prefix}"] = True
               if is_edit:
                   st.success(f"¡Producto '{modelo}' actualizado correctamente!{info_foto}")
                   st.balloons()                           # 🎈 ficha guardada
                   # Si el producto ya está en Shopify (SKU = modelo), se mandan los cambios
                   vendido_antes = str(datos_previos.get("DISP", datos_previos.get("DISPONIBILIDAD", ""))).strip().lower() in ("v", "r")
                   with st.spinner("Actualizando Shopify..."):
                       # El nombre y la descripción solo se mandan a Shopify si los cambiaste en esta ficha (y no están vacíos)
                       # Descripción de Shopify = DESCRIPCIÓN + CÉDULA CURATORIAL: se manda si cambió cualquiera de las dos
                       from shopify_borrador import descripcion_con_cedula as _desc_ced
                       _desc_nueva = _desc_ced(datos_guardar)
                       desc_cambio = (_desc_nueva != "" and
                                      " ".join(_desc_nueva.split()) != " ".join(_desc_ced(datos_previos).split()))
                       nombre_cambio = (nombre.strip() != "" and
                                        " ".join(nombre.split()) != " ".join(str(datos_previos.get("NOMBRE", "") or "").split()))
                       precio_cambio = (num(redondeo_sh) > 0 and
                                        round(num(redondeo_sh), 2) != round(to_float(datos_previos.get("REDONDEO_SHOWROOM", 0)), 2))
                       est_sh, msg_sh, _url_sh = actualizar_producto_shopify(
                           modelo, datos_guardar, enviar_descripcion=desc_cambio, enviar_nombre=nombre_cambio,
                           enviar_precio=precio_cambio)
                       if est_sh == "ok":
                           registrar_envio(supabase, modelo, datos_guardar,
                                           [c for c, f in (("nombre", nombre_cambio), ("desc", desc_cambio), ("precio", precio_cambio)) if f])
                       if est_sh == "ok" and (disponibilidad in ("v", "r")) != vendido_antes:
                           est_sh2, msg_sh2 = marcar_disponibilidad_shopify(modelo, disponibilidad in ("v", "r"))
                           if est_sh2 == "error":
                               est_sh, msg_sh = "error", msg_sh2
                           else:
                               msg_sh = msg_sh + " " + msg_sh2
                   if est_sh == "ok":
                       st.info("" + msg_sh)
                   elif est_sh == "error":
                       st.warning("Se guardó en el inventario, pero NO en Shopify: " + msg_sh +
                                  " Puedes reintentarlo con Sincronizar con Shopify en la ficha.")
               else:
                   # Éxito: nueva versión del formulario = campos vacíos para el siguiente producto
                   st.session_state["alta_version"] = version_alta + 1
                   st.session_state["alta_aviso_ok"] = (f"¡Producto '{modelo}' guardado correctamente!{info_foto} Ya puedes capturar el siguiente."
                                                        + (f" (El {modelo_pedido} lo había usado otra persona, por eso quedó como {modelo}.)"
                                                           if modelo != modelo_pedido else "")
                                                        + (f" Ojo: {aviso_consig}" if aviso_consig else ""))
                   st.rerun()
           else:
               _soltar_numero()
               st.error(f"El producto '{modelo}' NO se guardó: {error_guardado} "
                        "Corrige el problema y vuelve a tocar Guardar; el formulario conserva tus datos.")


   st.divider()
  
   # Renderizar el formulario con los datos cargados




# --- MENÚ Y NAVEGACIÓN ---
with st.sidebar:
   st.image(os.path.join(_DIR_ASSETS, "logo_largo.png"), use_container_width=True)
   st.write(f"**Usuario:** {user['nombre']}")
   st.write(f"**Rol:** `{user['role']}`")
   st.divider()
  
   # La llave para no tener que volver a iniciar sesión (se deja en cada recarga; no ocupa lugar)
   if st.session_state.get("_recordar") and st.session_state.get("login_usuario") in USUARIOS:
       _u = st.session_state["login_usuario"]
       _sesion.recordar(_u, USUARIOS[_u]["password"])
   if st.button("Cerrar Sesión", use_container_width=True, key="btn_logout"):
       st.session_state["logged_in"] = False
       st.session_state["_sesion_cerrada"] = True     # que no vuelva a entrar solo en esta pestaña
       st.session_state["_borrar_llave"] = True       # y que el navegador olvide la llave
       st.session_state["_recordar"] = False
       st.rerun()
   if user["role"] == "Dios":
       import bitacora as _bit
       _mem, _tipo = _bit.rss_mb(), ("actual" if os.path.exists("/proc/self/status") else "pico")
       if _mem is not None:
           _sem = "🟢" if _mem < 450 else ("🟡" if _mem < 650 else "🔴")
           _ses = _sesiones_abiertas()
           st.caption(f"{_sem} Memoria de la app: **{_mem:,.0f} MB**" + (" (pico)" if _tipo == "pico" else "")
                      + (f" · {_ses} sesión(es) abierta(s)" if _ses is not None else ""),
                      help="Streamlit Cloud garantiza ~690 MB (a veces da más). Verde < 450 MB, amarillo < 650 MB, "
                           "rojo: cerca del límite. Si se queda en rojo, avisa qué se estaba haciendo.")
       try:
           import bitacora
           bitacora.render()
       except Exception as _ex_bit:
           st.caption(f"Bitácora no disponible: {_ex_bit}")
   st.divider()
   # Ventas de Shopify -> inventario (revisa Shopify como máximo cada 2 minutos)
   _sync = sincronizar_en_segundo_plano(supabase)
   if _sync.get("pendiente"):
       st.caption("Revisando Shopify…")
   elif _sync["ok"]:
       st.caption(f"Shopify revisado a las {_sync['hora']}")
   else:
       st.warning(f"No se pudo revisar Shopify: {_sync['error']}")
   # Cotizaciones vencidas -> los productos reservados vuelven a estar disponibles (en segundo plano, cada 5 min)
   try:
       from cotizaciones import revisar_vencimientos
       revisar_vencimientos(supabase)
   except Exception:
       pass          # si aún no están las tablas de cotizaciones, no pasa nada
   if puede(user, "sync_productos"):
       # Nombre, descripción y precio: se mantienen iguales en inventario y Shopify (revisa como máximo cada 5 min)
       _sync_p = sincronizar_productos_en_segundo_plano(supabase)
       if _sync_p.get("pendiente"):
           st.caption("Revisando productos…")
       elif _sync_p["ok"]:
           st.caption(f"Productos sincronizados a las {_sync_p['hora']}")
       else:
           st.warning(f"No se pudo sincronizar productos: {_sync_p['error']}")
   # Shopify: en las colecciones marcadas, las vendidas al fondo (revisa cada 15 min, en segundo plano)
   _orden = ordenar_en_segundo_plano(supabase)
   if not _orden.get("ok") and puede(user, "shopify_orden"):
       st.warning(f"No se pudieron acomodar las colecciones de Shopify: {_orden['error']}")


st.title("Buscador e Inventario de Productos")
try:
   from segundo_plano import liberar_memoria_cada
   liberar_memoria_cada(60)          # devuelve al servidor la memoria libre (máx. una vez por minuto)
except Exception:
   pass
if st.session_state.get("aviso_foto"):
   st.success(st.session_state.pop("aviso_foto"))
if puede(user, "herramientas"):
   _conf = conflictos_pendientes(supabase)
   if _conf:
       st.warning(f"{len(_conf)} producto(s) con cambios distintos en el inventario y en Shopify. "
                  "Ve a «Herramientas & Scripts» → «Sincronización de productos» para elegir cuál se queda.")
   _avisos_shop = aviso_pendiente(supabase)
   if _avisos_shop:
       st.warning(f"{len(_avisos_shop)} venta(s) de Shopify con avisos por revisar (posible doble venta o SKU sin inventario). "
                  "Ve a «Herramientas & Scripts» → «Ventas de Shopify».")
# Ventas con Ernesto o Viriato a las que les falta el reparto de la comisión (lo define Administración)
if MOSTRAR_VENTAS and puede(user, "reparto_comision"):
   try:
       from ventas import pendientes_reparto as _pend_reparto
       _sin_reparto = _pend_reparto(supabase)
   except Exception:
       _sin_reparto = []
   if _sin_reparto:
       st.warning(f"{len(_sin_reparto)} pedido(s) con Ernesto o Viriato sin el porcentaje de comisión: "
                  + ", ".join(str(n) for n in _sin_reparto[:15]) + ("…" if len(_sin_reparto) > 15 else "")
                  + ". Ve a Ventas › Pedidos, abre cada uno y completa «Reparto de la comisión».")
# Disponibilidad distinta entre inventario y Shopify (con aviso; se resuelve en la pestaña «Shopify»)
if puede(user, "shopify_botones"):
   try:
       from disponibilidad import pendientes as _disp_pendientes
       _difs_disp = _disp_pendientes(supabase)
   except Exception:
       _difs_disp = []
   if _difs_disp:
       st.warning(f"{len(_difs_disp)} pieza(s) con disponibilidad distinta entre el inventario y Shopify. "
                  "Ve a la pestaña «Shopify» para revisarlas.")
# Cambios de precio autorizados (precios.py)
try:
   import precios as _precios
   _precios.render_aviso(supabase, user)
except Exception:
   pass
# Pedidos con saldo de más de 30 días (cobranza.py)
try:
   import cobranza as _cobranza
   _cobranza.render_aviso(supabase, user)
except Exception:
   pass
# Consignaciones vendidas por pagar (pendientes.py)
if puede(user, "consignaciones"):
   try:
       import pendientes as _pendientes
       _pendientes.render_aviso(supabase, user)
   except Exception:
       pass
_bita.anotar("Encabezado y barra lateral (en cada clic)", _bita_ini, _bita.rss_mb(), *_bita_reloj.resultado())
# Las pestañas que el rol no puede usar ni se muestran (ver permisos.py)
_nombres_tabs = ["Consultar / Buscar"]
if puede(user, "alta_manual"):
    _nombres_tabs.append("Alta Manual")
if puede(user, "herramientas") or puede(user, "casa_palacio"):
    _nombres_tabs.append("Herramientas & Scripts")
if puede(user, "shopify_lista"):
    _nombres_tabs.append("Shopify")
if MOSTRAR_VENTAS:
    _nombres_tabs.append("Ventas")
if MOSTRAR_VENTAS and puede(user, "rentas"):
    _nombres_tabs.append("Rentas")
if MOSTRAR_VENTAS and puede(user, "resumen_mensual"):
    _nombres_tabs.append("Reportes")
if _HAY_CAUDAL and puede(user, "caudal"):
    _nombres_tabs.append("Caudal")
# Solo se carga la sección elegida (con st.tabs se cargaban todas en cada clic)
from navegacion import selector as _selector
_seccion = _selector(_nombres_tabs, "nav_principal")
def _nombre_actividad(nombre):
    """«Ventas › Pedidos», «Ventas › Cotizaciones › Guardadas», «Consultar / Buscar»…"""
    def f():
        ss = st.session_state
        partes = [nombre]
        if nombre == "Reportes" and ss.get("nav_reportes__ultimo"):
            partes.append(ss["nav_reportes__ultimo"])
        if nombre == "Ventas" and ss.get("nav_ventas__ultimo"):
            partes.append(ss["nav_ventas__ultimo"])
            if ss["nav_ventas__ultimo"] == "Cotizaciones" and ss.get("nav_cot__ultimo"):
                partes.append(ss["nav_cot__ultimo"])
        return "Página: " + " › ".join(partes)
    return f
def _seccion_si(nombre):
    if _seccion != nombre:
        return None
    try:
        from bitacora import medir
        return medir(_nombre_actividad(nombre), st.container(),
                     al_salir=lambda mb: st.session_state.__setitem__("_bita_fin_run", mb))
    except Exception:
        return st.container()
tab1 = _seccion_si("Consultar / Buscar")
tab2 = _seccion_si("Alta Manual")
tab3 = _seccion_si("Herramientas & Scripts")
tab5 = _seccion_si("Shopify")
tab4 = _seccion_si("Ventas")
tab_caudal = _seccion_si("Caudal")
tab_reportes = _seccion_si("Reportes")
tab_rentas = _seccion_si("Rentas")


# Botón «Editar ficha» dentro de un fragmento: al tocarlo se vuelve a correr SOLO este botón (no todo app.py:
# ni la búsqueda, ni las 30 tarjetas, ni los avisos de arriba) y se abre la ventana de la ficha enseguida.
@_fragmento
def _boton_editar(mod_p, pdata, etiqueta, key, ayuda=None):
   if st.button(etiqueta, key=key, help=ayuda, use_container_width=True):
       modal_editar_completo(mod_p, pdata)


# DIÁLOGO DE EDICIÓN EN MODAL
# Al cerrarla (✕, clic afuera o ESC) la página se recarga: si se guardó algo, la tarjeta muestra lo nuevo;
# si no, la recarga es corta porque la página sale de su memoria. (Streamlit viejo sin on_dismiss: no recarga.)
# Que NO se cierre por un clic afuera o un ESC sin querer: solo con «Cerrar» (y lo escrito queda en el borrador).
try:
   _dialogo_ficha = st.dialog("Editar Producto Completo", width="large", dismissible=False)
   _FICHA_CON_CERRAR = True
except TypeError:
   _FICHA_CON_CERRAR = False
   try:
       _dialogo_ficha = st.dialog("Editar Producto Completo", width="large", on_dismiss="rerun")
   except TypeError:
       _dialogo_ficha = st.dialog("Editar Producto Completo", width="large")


@_dialogo_ficha
def modal_editar_completo(mod_p, pdata):
   _c_cap, _c_cerrar = st.columns([4, 1])
   _c_cap.caption(f"Gestión y edición del modelo: **{mod_p}**")
   if _FICHA_CON_CERRAR and _c_cerrar.button("✖ Cerrar", key=f"cerrar_ficha_{mod_p}", use_container_width=True,
                                             help="Cierra la ficha. Si no guardaste, lo escrito queda como "
                                                  "borrador y te lo ofrece al volver a abrirla."):
       st.rerun()
  
   # Opción para eliminar
   with st.expander("Zona de Peligro: Eliminar Producto"):
       st.warning("Esta acción borrará el producto permanentemente de Supabase.")
       confirm_del = st.checkbox("Confirmo que deseo eliminarlo", key=f"check_del_{mod_p}")
       if confirm_del:
           if st.button("Eliminar Producto Definitivamente", type="primary", use_container_width=True, key=f"btn_confirm_del_{mod_p}"):
               with st.spinner("Eliminando..."):
                   try:
                       supabase.table("productos").delete().eq("MODELO", mod_p).execute()
                       _limpiar_memoria()
                       st.success(f"Producto {mod_p} eliminado.")
                       st.rerun()
                   except Exception as ex_del:
                       st.error(f"Error al eliminar: {ex_del}")


   st.divider()
   render_formulario_producto(pdata, modelo_existente=mod_p)


# ---------- Vista de LISTA de Consultar / Buscar ----------
def _columnas(spec):
   """st.columns con todo centrado a lo alto; si el Streamlit instalado es viejo, sin centrar."""
   try:
       return st.columns(spec, vertical_alignment="center")
   except TypeError:
       return st.columns(spec)


_ANCHOS_LISTA = [0.9, 0.7, 3.2, 1.6, 1.3, 0.45, 0.45, 0.45, 0.45]


def _etiqueta_renta(rentas_pag, mod_p, pdata):
   """(«en_renta» | «futura» | None, texto) de la pieza según las rentas confirmadas (rentas.py)."""
   try:
       import rentas as _rentas
       return _rentas.etiqueta(rentas_pag.get(str(mod_p).strip()), to_float(pdata.get("CANTIDAD", 1), 1.0))
   except Exception:
       return None, ""


def _rentas_de_pagina(productos):
   try:
       import rentas as _rentas
       return _rentas.rentas_de(supabase, [p.get("MODELO") for p in productos])
   except Exception:
       return {}


def _render_lista_busqueda(productos, ventas_pag, rentas_pag=None):
   """Una fila por producto: modelo, foto chica, nombre, estado, redondeo showroom y botones de solo ícono."""
   rentas_pag = rentas_pag or {}
   cab = _columnas(_ANCHOS_LISTA)
   for c, t in zip(cab, ["Modelo", "Foto", "Nombre", "Estado", "Redondeo showroom"]):
       c.caption(t)
   for idx, item in enumerate(productos):
       mod_p = item.get("MODELO")
       img_url = item.get("RUTA_IMAGEN")
       raw = item.get("datos_json", "{}")
       try:
           pdata = json.loads(raw) if isinstance(raw, str) else (raw if isinstance(raw, dict) else {})
       except (TypeError, ValueError):
           pdata = {}
       disp = str(pdata.get("DISP", pdata.get("DISPONIBILIDAD", ""))).strip().lower()
       is_vendido = disp in ("v", "r")             # para Shopify, reservado = agotado (igual que en las tarjetas)

       c_mod, c_foto, c_nom, c_est, c_pre, c_drv, c_edi, c_shp, c_syn = _columnas(_ANCHOS_LISTA)
       c_mod.markdown(f"**{mod_p}**")
       if img_url and str(img_url).startswith("http"):
           c_foto.image(img_url, width=56)
       else:
           c_foto.caption("—")
       c_nom.write(str(pdata.get("NOMBRE") or "Sin nombre").strip())
       if disp == "r":
           c_est.markdown(":orange[**Reservado**]")
       elif disp == "v":
           _venta = ventas_pag.get(str(mod_p).strip())
           c_est.markdown(":red[**Vendido**]" + (f"  \n:gray[{_venta}]" if _venta else ""))
       else:
           _consig = " ".join(str(pdata.get("CONSIGNADOR") or "").split()) if pdata.get("CONSIGNACION") else ""
           c_est.markdown(":green[**Disponible**]" + (f"  \n:gray[Consig. {_consig}]" if _consig else ""))
       _est_r, _txt_r = _etiqueta_renta(rentas_pag, mod_p, pdata)
       if _est_r:
           c_est.markdown((":violet" if _est_r == "en_renta" else ":blue") + f"[**{_txt_r}**]")
       _precio = to_float(pdata.get("REDONDEO_SHOWROOM", 0))
       c_pre.write(f"${_precio:,.2f}" if _precio else "—")

       # Botones de solo ícono (el texto aparece al pasar el mouse)
       c_drv.link_button("📷", f"https://drive.google.com/drive/folders/{ID_MASTER_FOTOS}?q={mod_p}",
                         help="Fotos en Google Drive", use_container_width=True, key=f"l_drv_{mod_p}_{idx}")
       if puede(user, "editar_ficha"):
           with c_edi:
               _boton_editar(mod_p, pdata, "✏️", f"l_edit_{mod_p}_{idx}", "Editar ficha completa")
       mensaje = None                              # lo que respondan Shopify va debajo de la fila, a todo lo ancho
       if puede(user, "shopify_botones"):
           if c_shp.button("🛍️", key=f"l_shop_{mod_p}_{idx}", help="Crear borrador en Shopify", use_container_width=True):
               with st.spinner("Enviando a Shopify..."):
                   ok, msg, url_shop = crear_borrador_shopify(mod_p, pdata)
               if ok:
                   registrar_envio(supabase, mod_p, pdata, ["nombre", "desc", "precio"])
               mensaje = ("success" if ok else "warning", msg, url_shop)
           if c_syn.button("🔄", key=f"l_sync_{mod_p}_{idx}", help="Sincronizar con Shopify", use_container_width=True):
               with st.spinner("Sincronizando con Shopify..."):
                   est_s, msg_s = sincronizar_ficha(supabase, mod_p, is_vendido)
               if est_s == "no_existe":
                   mensaje = ("info", "Este producto aún no está en Shopify: usa 🛍️ «Crear borrador en Shopify».", None)
               else:
                   mensaje = ("success" if est_s == "ok" else "warning", msg_s, None)
       if mensaje:
           tipo, texto, url = mensaje
           getattr(st, tipo)(f"**{mod_p}:** {texto}")
           if url:
               st.link_button("Abrir en Shopify", url, key=f"l_lnk_{mod_p}_{idx}")
       st.markdown("<hr style='margin:2px 0;opacity:.25'>", unsafe_allow_html=True)


# TAB 1: BÚSQUEDA
if tab1 is not None:
   with tab1:
      col_b1, col_b2, col_b3 = st.columns([2, 1, 1])
      with col_b1:
          busqueda_raw = st.text_input("Buscar por modelo o palabra clave:", key="search_bar")
      with col_b2:
          rango_desde = st.text_input("Desde modelo", key="rango_desde").strip()
      with col_b3:
          rango_hasta = st.text_input("Hasta modelo", key="rango_hasta").strip()


      solo_sin_precio = False
      if puede(user, "sin_precio"):
          solo_sin_precio = st.checkbox(
              "Solo sin redondeo (disponibles y reservados)", key="filtro_sin_precio",
              help="Muestra solo los productos disponibles o reservados con el REDONDEO SHOWROOM en 0 o vacío. "
                   "Al ponerle precio y guardar la ficha, el producto sale de esta lista.")

      # Cómo se ven los resultados: tarjetas (3 por fila, con todo) o lista (una fila por producto, compacta)
      c_vista, c_orden = st.columns([2, 1])
      _vista_lista = c_vista.radio("Vista", ["▦ Tarjetas", "☰ Lista"], horizontal=True, key="vista_buscar",
                                   label_visibility="collapsed") == "☰ Lista"
      solo_consig = c_orden.checkbox("🤝 Solo consignaciones", key="solo_consig_buscar",
                                     help="Muestra solo las piezas en consignación, de la más nueva a la más vieja. "
                                          "Se combina con lo que escribas arriba.")
      orden_buscar = "consig" if solo_consig else "normal"
      por_nuevos = solo_consig

      modo_rango = rango_desde.isdigit() and rango_hasta.isdigit()
      busqueda = f"{rango_desde} a {rango_hasta}" if modo_rango else busqueda_raw.strip()
      if solo_sin_precio:
          busqueda = "__sin_precio__"         # la búsqueda de texto no se usa con esta casilla
  
      if busqueda and not modo_rango:
          por_nuevos = True                     # toda búsqueda: del modelo más nuevo al más viejo
      if solo_sin_precio:
          solo_consig = por_nuevos = False      # «sin redondeo» ya viene del más nuevo al más viejo
      mostrar_ultimos = not busqueda and not solo_consig
      if busqueda or mostrar_ultimos or solo_consig:
          if "busqueda_anterior" not in st.session_state or st.session_state["busqueda_anterior"] != busqueda:
              st.session_state["busqueda_anterior"] = busqueda
              st.session_state["pagina_actual"] = 0
              st.session_state.pop("ver_parciales", None)   # búsqueda nueva: otra vez solo el modelo exacto
          if st.session_state.get("orden_anterior") != orden_buscar:
              st.session_state["orden_anterior"] = orden_buscar
              st.session_state["pagina_actual"] = 0        # otro orden: volver a la página 1


          tamano_pagina = 30
          pagina = st.session_state.get("pagina_actual", 0)
          desde = pagina * tamano_pagina
          hasta = desde + tamano_pagina - 1


          # Memoria de la página (1 minuto): si nada cambió (misma búsqueda, orden y página, y nadie guardó nada),
          # al tocar cualquier botón o cerrar la ficha la página se arma con lo que ya tiene, sin ir a Supabase.
          _clave_pag = (busqueda, orden_buscar, bool(st.session_state.get("ver_parciales")), solo_sin_precio,
                        pagina, _version_memoria())
          _memo = st.session_state.get("_pag_memo")
          _usar_memo = bool(_memo and _memo["clave"] == _clave_pag and time.time() - _memo["t"] < 60)

          hay_exacto = _memo["hay_exacto"] if _usar_memo else False   # ¿lo buscado es justo un MODELO que existe?
          if busqueda.isdigit() and not modo_rango and not solo_sin_precio and not _usar_memo:
              # Solo números: si existe ese MODELO exacto se muestra solo ese. Si no existe (o se pide ver
              # también los parecidos), como siempre: modelos que contienen el número o fichas que lo mencionan.
              try:
                  hay_exacto = bool(supabase.table("productos").select("MODELO")
                                    .eq("MODELO", busqueda).limit(1).execute().data)
              except Exception:
                  hay_exacto = False

          def armar(sel=COLS_PRODUCTO, vieja=None):
              """La consulta con todos los filtros elegidos. `sel`: columnas a traer (las de la ficha o solo "MODELO").
              `vieja`: sin la columna `busqueda` (más lento, por si todavía no existe en Supabase)."""
              if vieja is None:
                  vieja = bool(st.session_state.get("_sin_col_busqueda"))
              col = "datos_json" if vieja else "busqueda"
              q = supabase.table("productos").select(sel, count=None if sel == "MODELO" else "exact")
              if modo_rango:
                  q = q.gte("MODELO", rango_desde).lt("MODELO", str(int(rango_hasta) + 1))
              elif busqueda.isdigit():
                  if hay_exacto and not st.session_state.get("ver_parciales"):
                      q = q.eq("MODELO", busqueda)
                  else:
                      q = q.or_(f"MODELO.ilike.%{busqueda}%,{col}.ilike.%{busqueda}%")
              elif busqueda:
                  # Texto: cada palabra tiene que aparecer en la ficha, sin importar acentos ni el orden
                  # («lampara bronce» encuentra «Lámpara de bronce» y «bronce, lámpara»)
                  for _pal in (palabras_busqueda(busqueda) if vieja else palabras_simples(busqueda)):
                      q = q.ilike(col, f"%{_pal}%")
              if solo_consig:
                  q = q.ilike(col, PATRON_CONSIG)
              return q
          # Para guardar la lista de modelos mientras no cambie nada de lo elegido
          armar.clave = (busqueda, orden_buscar, bool(st.session_state.get("ver_parciales")), hay_exacto)

          with st.spinner("Consultando inventario..."):
              resp, ultimo_error = None, None
              if _usar_memo:
                  productos, total_coincidencias = _memo["productos"], _memo["total"]
              elif solo_sin_precio:
                  productos, total_coincidencias = [], 0
                  try:
                      productos, total_coincidencias = productos_sin_precio(desde, tamano_pagina)
                  except Exception as e:
                      st.warning(f"No se pudo armar la lista de productos sin redondeo showroom (la base tardó "
                                 f"demasiado). Recarga en unos segundos. Detalle: {e}")
              elif mostrar_ultimos:
                  productos, total_coincidencias = [], 0
                  for intento in range(2):
                      try:
                          productos, total_coincidencias = ultimos_productos(desde, tamano_pagina)
                          ultimo_error = None
                          break
                      except Exception as e:
                          ultimo_error = e
                          time.sleep(1)
                  if ultimo_error is not None:
                      st.warning(f"No se pudieron cargar los últimos productos (la base tardó demasiado). "
                                 f"Recarga en unos segundos o busca por modelo. Detalle: {ultimo_error}")
              else:
                  productos, total_coincidencias = None, 0
                  for intento in range(3):
                      try:
                          if por_nuevos:
                              productos, total_coincidencias = productos_por_nuevos(armar, desde, tamano_pagina)
                          else:
                              q = armar()
                              if modo_rango:
                                  q = q.order("MODELO")
                              resp = q.range(desde, hasta).execute()
                              productos = resp.data
                              total_coincidencias = resp.count if resp.count is not None else len(productos)
                          break
                      except APIError as e:
                          ultimo_error = e
                          if _falta_col_busqueda(e) and not st.session_state.get("_sin_col_busqueda"):
                              st.session_state["_sin_col_busqueda"] = True     # se reintenta sin `busqueda`
                              continue
                          time.sleep(1)
                  if productos is None:
                      st.error(f"No se pudo consultar la base de datos: {ultimo_error}")
                      productos, total_coincidencias = [], 0
              if productos and not _usar_memo:          # solo se guarda lo que salió bien
                  st.session_state["_pag_memo"] = {"clave": _clave_pag, "t": time.time(), "productos": productos,
                                                   "total": total_coincidencias, "hay_exacto": hay_exacto,
                                                   "ventas": None}

          if productos:
              total_paginas = max(1, ((total_coincidencias - 1) // tamano_pagina) + 1)
          
              col_info, col_pag = st.columns([2, 1])
              with col_info:
                  if solo_sin_precio:
                      st.subheader(f"Sin redondeo showroom ({total_coincidencias})")
                      st.caption(f"Disponibles y reservados con el REDONDEO SHOWROOM en 0, del más reciente al más antiguo · "
                                 f"productos {desde + 1} a {min(hasta + 1, total_coincidencias)} (Página {pagina + 1} de "
                                 f"{total_paginas}). Entra a «Editar Ficha Completa», ponle el precio y guarda.")
                  elif mostrar_ultimos:
                      st.subheader("🆕 Últimos productos agregados")
                      st.caption(f"Del más reciente al más antiguo · productos {desde + 1} a {min(hasta + 1, total_coincidencias)} "
                                 f"(Página {pagina + 1} de {total_paginas}). Escribe un modelo o palabra clave arriba para buscar.")
                  else:
                      if busqueda:
                          st.subheader(f"Resultados para \"{busqueda}\"" + (" en consignación" if solo_consig else "")
                                       + f" ({total_coincidencias} encontrados):")
                      else:
                          st.subheader(f"🤝 Consignaciones ({total_coincidencias})")
                      st.caption(("Del más nuevo al más viejo · " if por_nuevos else "")
                                 + f"Mostrando productos *{desde + 1}* a *{min(hasta + 1, total_coincidencias)}* (Página {pagina + 1} de {total_paginas})")
                      if hay_exacto:
                          st.checkbox(f"Ver también los que contienen «{busqueda}» (otros modelos o fichas que lo mencionan)",
                                      key="ver_parciales")
          
              with col_pag:
                  c_prev, c_next = st.columns(2)
                  with c_prev:
                      if st.button("Anterior", disabled=(pagina == 0), key="btn_prev_top", use_container_width=True):
                          st.session_state["pagina_actual"] -= 1
                          st.rerun()
                  with c_next:
                      if st.button("Siguiente ", disabled=(pagina >= total_paginas - 1), key="btn_next_top", use_container_width=True):
                          st.session_state["pagina_actual"] += 1
                          st.rerun()


              st.divider()
              cols_por_fila = 3
              cols = None if _vista_lista else st.columns(cols_por_fila)
              # Precio al que se vendió (con descuento) de los VENDIDOS de esta página: una consulta para todos
              _vendidos_pag = []
              for _it in productos:
                  _raw = _it.get("datos_json", "{}")
                  try:
                      _d = json.loads(_raw) if isinstance(_raw, str) else (_raw if isinstance(_raw, dict) else {})
                  except (TypeError, ValueError):
                      _d = {}
                  if str((_d or {}).get("DISP", (_d or {}).get("DISPONIBILIDAD", ""))).strip().lower() == "v":
                      _vendidos_pag.append(_it.get("MODELO"))
              _m = st.session_state.get("_pag_memo") or {}
              if _m.get("clave") == _clave_pag and _m.get("ventas") is not None:
                  _ventas_pag = _m["ventas"]                     # ya estaba en la memoria de la página
              else:
                  _ventas_pag = ventas_de_modelos(_vendidos_pag)
                  if _m.get("clave") == _clave_pag:
                      _m["ventas"] = _ventas_pag
          
              _rentas_pag = _rentas_de_pagina(productos)        # piezas en renta (una consulta, con memoria)
              if _vista_lista:
                  _render_lista_busqueda(productos, _ventas_pag, _rentas_pag)

              for idx, item in enumerate([] if _vista_lista else productos):     # vista de tarjetas
                  mod_p = item.get("MODELO")
                  img_url = item.get("RUTA_IMAGEN")
              
                  raw_json = item.get("datos_json", "{}")
                  if isinstance(raw_json, str):
                      try:
                          pdata = json.loads(raw_json)
                      except:
                          pdata = {}
                  else:
                      pdata = raw_json if isinstance(raw_json, dict) else {}
              
                  disp_val = str(pdata.get("DISP", pdata.get("DISPONIBILIDAD", ""))).strip().lower()
                  is_reservado = (disp_val == "r")
                  is_vendido = (disp_val in ("v", "r"))      # para Shopify, reservado = agotado
              
                  col_actual = cols[idx % cols_por_fila]
                  with col_actual:
                      with st.container(border=True):
                          if img_url and (img_url.startswith("http") or os.path.exists(img_url)):
                              try:
                                  st.image(img_url, use_container_width=True)
                              except Exception:
                                  st.caption("Sin imagen asignada")
                          else:
                              st.caption("Sin imagen asignada")
                      
                          st.markdown(f"### *{mod_p}*")
                          st.caption(str(pdata.get('NOMBRE') or 'Sin Nombre').strip())
                      
                          if is_reservado:
                              try:
                                  from ventas import etiqueta_reserva as _etiqueta_reserva
                                  _quien_res = _etiqueta_reserva(supabase, mod_p)
                              except Exception:
                                  _quien_res = "por una cotización"
                              st.warning(f"Estado: RESERVADO {_quien_res}")
                          elif is_vendido:
                              _venta = _ventas_pag.get(str(mod_p).strip())
                              st.error("Estado: VENDIDO" + (f" · {_venta}" if _venta else ""))
                          else:
                              _consig = " ".join(str(pdata.get("CONSIGNADOR") or "").split()) if pdata.get("CONSIGNACION") else ""
                              st.success("Estado: DISPONIBLE" + (f"  \n*Consignación de {_consig}*" if _consig else ""))
                          _est_r, _txt_r = _etiqueta_renta(_rentas_pag, mod_p, pdata)
                          if _est_r:
                              st.info(("🎬 " if _est_r == "en_renta" else "📅 ") + _txt_r
                                      + ("  \n*Se puede cotizar, no vender.*" if _est_r == "en_renta" else ""))
                          
                          st.write(f"*Ubicación:* {pdata.get('UBICACION', 'N/A')}")
                          st.write(f"*Categoría:* {pdata.get('CATEGORIA', 'N/A')}")
                          st.write(f"*Redondeo Showroom:* ${to_float(pdata.get('REDONDEO_SHOWROOM', 0)):,.2f}")
                      
                          # Descripción, cédula curatorial y medidas: las ve cualquier rol (sin costos)
                          with st.expander("Descripción, cédula y medidas"):
                              _desc = str(pdata.get("DESCRIPCION", "") or "").strip()
                              _ced = str(pdata.get("CEDULA_CURATORIAL", "") or "").strip()
                              st.markdown("**Descripción**")
                              st.write(_desc or "—")
                              st.markdown("**Cédula curatorial**")
                              st.write(_ced or "—")
                              _med = [f"{etq} {pdata.get(c)}" for c, etq in (("ALTO", "Alto"), ("LARGO", "Largo"), ("ANCHO_PROF", "Ancho/Prof.")) if str(pdata.get(c, "") or "").strip()]
                              st.markdown("**Medidas**")
                              st.write((" · ".join(_med) + " cm") if _med else "—")
                              # Precio Casa Palacio: solo si la ficha lo tiene (0 o vacío = sin precio de C/P)
                              _pcp = to_float(pdata.get("CP_PRECIO_REDONDEADO", 0))
                              if _pcp > 0:
                                  st.markdown("**Precio de venta Casa Palacio (con IVA)**")
                                  st.write(f"${_pcp:,.2f}")

                          url_drive = f"https://drive.google.com/drive/folders/{ID_MASTER_FOTOS}?q={mod_p}"
                          st.link_button("Fotos en Google Drive", url_drive, use_container_width=True, key=f"drive_btn_{mod_p}_{idx}")
                      
                          if puede(user, "editar_ficha"):
                              _boton_editar(mod_p, pdata, "Editar Ficha Completa", f"btn_edit_{mod_p}_{idx}")
                          if puede(user, "shopify_botones"):
                              if st.button("Sincronizar con Shopify", use_container_width=True, key=f"btn_sync_{mod_p}_{idx}",
                                           help="Revisa este producto contra Shopify (nombre, descripción, precio) y su disponibilidad, y copia lo que haya cambiado hacia donde corresponda."):
                                  with st.spinner("Sincronizando con Shopify..."):
                                      est_s, msg_s = sincronizar_ficha(supabase, mod_p, is_vendido)
                                  if est_s == "ok":
                                      st.success(msg_s)
                                  elif est_s == "no_existe":
                                      st.info("Este producto aún no está en Shopify: usa «Crear borrador en Shopify».")
                                  else:
                                      st.warning(msg_s)
                              if st.button("Crear borrador en Shopify", use_container_width=True, key=f"btn_shop_{mod_p}_{idx}"):
                                  with st.spinner("Enviando a Shopify..."):
                                      ok, mensaje, url_shop = crear_borrador_shopify(mod_p, pdata)
                                  if ok:
                                      st.success(mensaje)
                                      registrar_envio(supabase, mod_p, pdata, ["nombre", "desc", "precio"])
                                  else:
                                      st.warning(mensaje)
                                  if url_shop:
                                      st.link_button("Abrir en Shopify", url_shop, use_container_width=True, key=f"lnk_shop_{mod_p}_{idx}")


              st.divider()
              c_bot_info, c_bot_pag = st.columns([2, 1])
              with c_bot_info:
                  st.caption(f"Página {pagina + 1} de {total_paginas}")
              with c_bot_pag:
                  cp1, cp2 = st.columns(2)
                  with cp1:
                      if st.button("Anterior", disabled=(pagina == 0), key="btn_prev_bot", use_container_width=True):
                          st.session_state["pagina_actual"] -= 1
                          st.rerun()
                  with cp2:
                      if st.button("Siguiente ", disabled=(pagina >= total_paginas - 1), key="btn_next_bot", use_container_width=True):
                          st.session_state["pagina_actual"] += 1
                          st.rerun()
          elif solo_sin_precio:
              st.success("No hay productos disponibles ni reservados sin redondeo showroom.")
          elif solo_consig and not busqueda:
              st.info("No hay piezas en consignación.")
          else:
              st.warning(f"No se encontraron coincidencias para '{busqueda}'" + (" en consignación." if solo_consig else "."))
      else:
          st.info("Escribe un modelo o palabra clave para buscar productos.")
      
# TAB 2: ALTA MANUAL
if tab2 is not None:
   with tab2:
      if puede(user, "alta_manual"):
          render_formulario_producto()
      else:
          st.info("Tu rol no tiene permisos para dar de alta productos.")


# TAB 3: SCRIPTS
if tab3 is not None:
   with tab3:
      if puede(user, "herramientas"):
          with st.container(border=True):
              render_traer_descripciones(supabase)
          st.divider()
          with st.container(border=True):
              render_sync_productos(supabase)
          st.divider()
          with st.container(border=True):
              render_ventas_shopify(supabase)
          st.divider()
          with st.container(border=True):
              render_etiquetas(supabase)
          if puede(user, "quitar_en_tienda"):
              with st.container(border=True):
                  render_quitar_en_tienda(supabase, user)
          if puede(user, "shopify_orden"):
              with st.container(border=True):
                  render_orden_colecciones(supabase)
      # Casa Palacio: también para quien no tiene el resto de Herramientas (p. ej. Claudia)
      if puede(user, "casa_palacio"):
          with st.container(border=True):
              render_casa_palacio(supabase)


# TAB 4: VENTAS
if tab4 is not None:
   with tab4:
       render_ventas(supabase, user)

# RENTAS: cotización de renta, firma, confirmación y devolución (rentas.py)
if tab_rentas is not None:
   with tab_rentas:
       import rentas as _rentas
       _rentas.render_rentas(supabase, user)

# REPORTES: resumen mensual, anual y descuentos
if tab_reportes is not None:
   with tab_reportes:
       try:
           import reportes
           reportes.render(supabase, user)
       except Exception as ex:
           st.error(f"Reportes no disponible: {ex}")

# CAUDAL: dinero por persona
if tab_caudal is not None:
   with tab_caudal:
       try:
           import caudal
           caudal.render(supabase, user)
       except Exception as ex:
           st.error(f"Caudal no disponible: {ex}")


# TAB 5: SHOPIFY
if tab5 is not None:
   with tab5:
      if puede(user, "shopify_lista"):
          if puede(user, "shopify_botones"):
              try:
                  from disponibilidad import render_diferencias
              except Exception as ex:
                  st.caption(f"Revisión de disponibilidad no disponible: {ex}")
              else:
                  with st.container(border=True):
                      render_diferencias(supabase, user)
              st.divider()
          render_lista_shopify(supabase)
      else:
          st.info("Tu rol no tiene acceso a esta sección.")

      #Para iniciar, en terminal : streamlit run app.py