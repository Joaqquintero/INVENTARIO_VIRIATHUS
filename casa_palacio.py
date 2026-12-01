"""
Casa Palacio: alta de SKUs.

Se escriben los números de modelo y la página arma un Excel con las filas YA EN EL ORDEN de columnas de la
plantilla de Casa Palacio (la hoja que se descarga del portal). Se copia el bloque y se pega en la plantilla,
desde la columna «Product ID» (A) de la primera fila libre. El EAN queda vacío: se agrega a mano.

De dónde sale cada dato (de la ficha de la pieza):
  * Modelo                 → MODELO
  * Precio Costo           → PRECIO TOTAL VIRIATHUS SIN IVA        (sección CASA PALACIO / C/P)
  * Precio Venta           → PRECIO CASA PALACIO CON IVA REDONDEADO
  * Altura / Ancho / Fondo → ALTO / LARGO / ANCHO_PROF (cm → metros); con y sin empaque iguales
  * Peso                   → PESO (kg); con y sin empaque igual
  * Descripción SAP / Corta y Name → el NOMBRE de la ficha sin acentos, en mayúsculas y de máx. 35 caracteres
    (si es más largo se corta en palabra entera y se marca para revisar).
  * El resto son valores fijos de cada formato (FORMATOS, abajo).

Para agregar otro formato (muebles, cuadros…): copiar el bloque de «Accesorio Decorativo» en FORMATOS con
las columnas de esa plantilla, en su orden.
"""
import datetime as dt
import io
import re
import unicodedata

import streamlit as st

LARGO_DESC = 35          # Casa Palacio: descripción de máximo 35 caracteres, sin acentos ni signos


def _anio():
    a = dt.date.today().year
    return f"{a} ({a})"


# Cada formato: lista de (encabezado tal cual la plantilla, de dónde sale). «de dónde sale» puede ser:
#   "campo:<clave>"  → dato calculado de la pieza (ver _fila)
#   un texto          → valor fijo
#   None              → vacío
FORMATOS = {
    "Accesorio Decorativo": [
        ("Product ID", "campo:product_id"),
        ("<Name>", "campo:name"),
        ("Modelo", "campo:modelo"),
        ("Descripción SAP", "campo:desc_sap"),
        ("Descripción Corta", "campo:desc_corta"),
        ("Tipo de Artículo", "Básico (HAWA)"),
        ("Temporada", "BASICO (S000)"),
        ("Colección", None),
        ("EAN/UPC", None),                                   # se agrega a mano
        ("Jerarquia Marca-Submarca", "VIRIATHUS_0013_Viriathus (F645_Submarca)"),
        ("País de Origen", "México (MX)"),
        ("Año de Estación", "campo:anio"),
        ("Precio Costo", "campo:precio_costo"),
        ("Precio Venta", "campo:precio_venta"),
        ("Precio Sugerido", None),
        ("Unidad de Medida Básica", "Pieza (PZA)"),
        ("Unidad de Medida de Pedido", "Pieza (PZA)"),
        ("Unidad de Medida de Venta", "Pieza (PZA)"),
        ("Contador", "1"),
        ("Tipo de Inventario", "Consignacion (CS)"),
        ("Jerarquia Externa", None),
        ("Aditamento especial para desempaque", "No (N)"),
        ("Tipo de aditamento", None),
        ("Altura(ConEmpaque)", "campo:alto"),
        ("Altura (Sin Empaque)", "campo:alto"),
        ("Ancho (Con Empaque)", "campo:ancho"),
        ("Ancho (Sin Empaque)", "campo:ancho"),
        ("Fondo (Con Empaque)", "campo:fondo"),
        ("Fondo (Sin Empaque)", "campo:fondo"),
        ("Peso (Con Empaque)", "campo:peso"),
        ("Peso (Sin Empaque)", "campo:peso"),
        ("Tipo de Sensor", "NA"),
        ("Colección del Artículo", None),
        ("Jerarquia eCommerce", None),
        ("INCOTERM parte 2", None),
        ("Grupo De Condiciones (Gastos Import)", None),
    ],
}
# Mueble Auxiliar: las mismas columnas que Accesorio Decorativo + «Big Tickets» después de «Tipo de aditamento»
_acc = FORMATOS["Accesorio Decorativo"]
_i = [c for c, _ in _acc].index("Tipo de aditamento") + 1
FORMATOS["Mueble Auxiliar"] = _acc[:_i] + [("Big Tickets", None)] + _acc[_i:]


# Columna extra al final, solo de referencia (NO va en la plantilla de Casa Palacio):
# la descripción + la cédula curatorial completas, en una sola celda, para copiarlas al portal.
EXTRA = ("DESCRIPCIÓN + CÉDULA CURATORIAL (referencia, no se pega)", "campo:choro")

# Palabras que no sirven para reconocer la pieza en el Product ID
_VACIAS = {"de", "del", "la", "el", "los", "las", "y", "e", "con", "en", "para", "par", "un", "una", "a", "al", "por", "set"}


# ----------------------------------------------------------------------
# Lógica (sin pantalla)
# ----------------------------------------------------------------------
def leer_modelos(texto):
    """«22037, 29172  32442\\n29800.10» → ["22037", "29172", "32442", "29800.10"] (sin repetir, en orden)."""
    return list(dict.fromkeys(m for m in re.split(r"[\s,;]+", str(texto or "")) if m))


def sin_acentos(t):
    t = unicodedata.normalize("NFKD", str(t or ""))
    return "".join(c for c in t if not unicodedata.combining(c))


def descripcion_cp(texto, largo=LARGO_DESC):
    """Mayúsculas, sin acentos ni signos raros, máximo `largo` caracteres (corta en palabra entera)."""
    t = sin_acentos(texto).upper()
    t = re.sub(r"[^A-Z0-9 ./\-]", " ", t)
    t = " ".join(t.split())
    if len(t) <= largo:
        return t
    corte = t[:largo + 1].rsplit(" ", 1)[0]
    return (corte if len(corte) >= largo * 0.6 else t[:largo]).strip()


def _numero(v):
    """«15», «15.5», «15,5 cm», 15 → 15.0; vacío o sin número → None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(v))
    return float(m.group(0).replace(",", ".")) if m else None


def palabra_clave(nombre):
    """«Espejo Luis XV francés» → «espejo»: la primera palabra que sirve para reconocer la pieza."""
    for p in re.findall(r"[A-Za-z0-9]+", sin_acentos(nombre)):
        if p.lower() not in _VACIAS and not p.isdigit():
            return p.lower()
    return ""


def _modelo_salida(m):
    return int(m) if str(m).isdigit() else str(m)


def _fila(modelo, d):
    """(valores calculados de la pieza, lista de avisos para revisar)."""
    avisos = []
    nombre = " ".join(sin_acentos(d.get("NOMBRE") or "").upper().split())
    desc = descripcion_cp(nombre)
    if not desc:
        avisos.append("no tiene nombre")
    elif len(nombre) > LARGO_DESC:
        avisos.append(f"el nombre tiene más de {LARGO_DESC} caracteres: quedó «{desc}», revísalo")

    costo, venta = _numero(d.get("PRECIO_TOTAL_VIRIATHUS_SIN_IVA")), _numero(d.get("CP_PRECIO_REDONDEADO"))
    if not costo:
        avisos.append("sin «Precio total Viriathus sin IVA» (Precio Costo)")
    if not venta:
        avisos.append("sin «Precio Casa Palacio con IVA redondeado» (Precio Venta)")

    medidas = {}
    for clave, campo, nombre in (("alto", "ALTO", "alto"), ("ancho", "LARGO", "largo"), ("fondo", "ANCHO_PROF", "ancho/prof.")):
        cm = _numero(d.get(campo))
        medidas[clave] = round(cm / 100, 3) if cm else None
        if not cm:
            avisos.append(f"sin {nombre}")
    peso = _numero(d.get("PESO"))
    if not peso:
        avisos.append("sin peso")

    disp = str(d.get("DISP", d.get("DISPONIBILIDAD", "")) or "").strip().lower()
    if disp == "v":
        avisos.append("figura VENDIDA")

    choro = " ".join(" ".join(str(d.get(k) or "").split()) for k in ("DESCRIPCION", "CEDULA_CURATORIAL")).strip()
    if not choro:
        avisos.append("sin descripción ni cédula curatorial")

    valores = {
        "product_id": f"{modelo} {palabra_clave(d.get('NOMBRE'))}".strip(),
        "choro": choro or None,
        "modelo": _modelo_salida(modelo),
        "desc_sap": desc, "desc_corta": desc,
        "name": f"{modelo} {desc}".strip(),
        "anio": _anio(),
        "precio_costo": round(costo, 2) if costo else None,
        "precio_venta": round(venta, 2) if venta else None,
        "peso": peso,
        **medidas,
    }
    return valores, avisos


def armar(sb, modelos, formato="Accesorio Decorativo"):
    """(filas en el orden de la plantilla, {modelo: [avisos]})."""
    from ventas import _parse
    columnas = FORMATOS[formato] + [EXTRA]
    datos = {}
    for i in range(0, len(modelos), 200):
        r = sb.table("productos").select("MODELO,datos_json").in_("MODELO", modelos[i:i + 200]).execute()
        for p in r.data or []:
            datos[str(p["MODELO"]).strip()] = _parse(p.get("datos_json"))
    filas, avisos = [], {}
    for m in modelos:
        d = datos.get(str(m).strip())
        if d is None:
            avisos[m] = ["no existe en inventario (no se incluyó)"]
            continue
        valores, av = _fila(m, d)
        filas.append([valores.get(origen[6:]) if isinstance(origen, str) and origen.startswith("campo:") else origen
                      for _, origen in columnas])
        if av:
            avisos[m] = av
    return filas, avisos


def excel(filas, avisos, formato="Accesorio Decorativo"):
    """Excel con la hoja «Para pegar» (encabezados + filas, en el orden de la plantilla) y «Revisar»."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Para pegar"
    columnas = FORMATOS[formato] + [EXTRA]
    ws.append([c for c, _ in columnas])
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="D9E1F2")
    extra = ws.cell(1, len(columnas))          # la columna de referencia, en otro color
    extra.fill = PatternFill("solid", fgColor="FCE4D6")
    for f in filas:
        ws.append(f)
    for i, (enc, _) in enumerate(columnas, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(10, min(45, len(enc) + 2))
    # El texto largo no se ajusta: se ve en un renglón (pisa visualmente las celdas vacías), pero está completo
    for fila in ws.iter_rows(min_row=2, min_col=len(columnas), max_col=len(columnas)):
        for c in fila:
            c.alignment = Alignment(wrap_text=False)
    # EAN y textos como texto (que Excel no los convierta en número / notación científica)
    for fila in ws.iter_rows(min_row=2):
        for c in fila:
            if isinstance(c.value, str):
                c.number_format = "@"

    wr = wb.create_sheet("Revisar")
    wr.append(["Modelo", "Qué revisar"])
    for c in wr[1]:
        c.font = Font(bold=True)
    for m, lista in avisos.items():
        for a in lista:
            wr.append([m, a])
    wr.column_dimensions["A"].width = 12
    wr.column_dimensions["B"].width = 90
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ----------------------------------------------------------------------
# Pantalla (Herramientas)
# ----------------------------------------------------------------------
def render_casa_palacio(sb):
    st.subheader("Casa Palacio: alta de SKUs",
                 help="Escribe los modelos y descarga las filas listas para pegar en la plantilla de Casa Palacio. "
                      "El EAN queda vacío para agregarlo a mano.")
    c1, c2 = st.columns([3, 1])
    texto = c1.text_area("Modelos (separados por coma, espacio o renglón)", key="cp_modelos", height=90,
                         placeholder="22037, 29172, 32442")
    formato = c2.selectbox("Formato", list(FORMATOS), key="cp_formato")
    modelos = leer_modelos(texto)
    if not st.button(f"Armar filas ({len(modelos)})" if modelos else "Armar filas", type="primary",
                     disabled=not modelos, key="cp_armar"):
        return
    try:
        filas, avisos = armar(sb, modelos, formato)
    except Exception as ex:
        st.error(f"No se pudo leer el inventario: {ex}")
        return
    if not filas:
        st.warning("Ninguno de esos modelos está en el inventario.")
        return
    st.download_button(f"⬇️ Descargar Excel ({len(filas)} pieza(s))", data=excel(filas, avisos, formato),
                       file_name=f"CasaPalacio_{formato.replace(' ', '_')}_{dt.date.today():%Y-%m-%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="cp_bajar")
    ultima = len(FORMATOS[formato])
    from openpyxl.utils import get_column_letter
    st.caption(f"En el Excel: hoja «Para pegar» → copia de la celda A2 hasta la columna {get_column_letter(ultima)} "
               "(la última de la plantilla) y pégalo en la plantilla de Casa Palacio en «Product ID» de la primera "
               f"fila libre. La columna {get_column_letter(ultima + 1)} (descripción + cédula) es solo de referencia: "
               "no se pega. La hoja «Revisar» lista lo que hay que mirar antes de subirlo.")
    if avisos:
        st.warning(f"Hay {sum(len(v) for v in avisos.values())} cosa(s) para revisar:")
        for m, lista in avisos.items():
            st.markdown(f"- **{m}**: " + "; ".join(lista))
    else:
        st.success("Todo completo. Solo falta agregar los EAN.")
