# -*- coding: utf-8 -*-
"""
Radar de empleo público: oposiciones, concursos-oposición y bolsas de trabajo.

Fuentes (todas públicas y sin clave):
  - BOE, sección II.B "Oposiciones y concursos" (API de datos abiertos del BOE).
  - DOGV, sección II "Autoridades y personal" (API del portal del DOGV).
  - BOP de Alicante (servicio JSON de la sede de la Diputación; el texto sale del PDF de cada edicto).
  - BOP de Castellón (portada del boletín del día).

De cada anuncio se queda solo con las convocatorias (no listas de admitidos, tribunales, nombramientos...)
y saca: tipo de proceso, grupo/titulación, número de plazas y plazo de solicitud. El plazo casi nunca viene
como fecha: se calcula a partir de "veinte días hábiles desde el día siguiente a la publicación en el BOE", con
el calendario de festivos nacional y valenciano, y se marca como estimado.
"""

import datetime
import io
import json
import re
import sqlite3
import time
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

UA = "Mozilla/5.0 (compatible; RadarAyudasCasa/1.0; uso personal)"

# --------------------------------------------------------------------------------------------- utilidades


def norm(s: Any) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s.lower()).strip()


def strip_html(s: str) -> str:
    s = re.sub(r"<(script|style).*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    return re.sub(r"\s+", " ", s).strip()


# Festivos que no cuentan como días hábiles (nacionales + Comunitat Valenciana). Los locales no se conocen.
FESTIVOS = {
    # 2026
    "2026-01-01", "2026-01-06", "2026-03-19", "2026-04-03", "2026-04-06", "2026-05-01", "2026-06-24",
    "2026-08-15", "2026-10-09", "2026-10-12", "2026-11-01", "2026-12-08", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-06", "2027-03-19", "2027-03-26", "2027-03-29", "2027-05-01", "2027-06-24",
    "2027-08-15", "2027-10-09", "2027-10-12", "2027-11-01", "2027-12-06", "2027-12-08", "2027-12-25",
}


def es_habil(d: datetime.date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in FESTIVOS


def sumar_plazo(pub: datetime.date, n: int, unidad: str) -> datetime.date:
    """Último día de un plazo que empieza el día siguiente a `pub` (Ley 39/2015, art. 30)."""
    if unidad == "meses":
        m = pub.month - 1 + n
        y, m = pub.year + m // 12, m % 12 + 1
        import calendar

        d = min(pub.day, calendar.monthrange(y, m)[1])
        fin = datetime.date(y, m, d)
    elif unidad == "habiles":
        fin, cont = pub, 0
        while cont < n:
            fin += datetime.timedelta(days=1)
            if es_habil(fin):
                cont += 1
    else:
        fin = pub + datetime.timedelta(days=n)
    while not es_habil(fin):  # si el último día es inhábil, pasa al siguiente hábil
        fin += datetime.timedelta(days=1)
    return fin


NUMEROS = {
    "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16,
    "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veintiun": 21, "veintiuno": 21,
    "veintidos": 22, "veinticinco": 25, "treinta": 30, "cuarenta": 40, "cuarenta y cinco": 45, "cincuenta": 50,
    # valenciano
    "vint": 20, "deu": 10, "cinc": 5, "trenta": 30, "quaranta": 40, "dotze": 12, "set": 7, "huit": 8,
}
_NUM_RE = r"\b(\d{1,3}|" + "|".join(sorted(NUMEROS, key=len, reverse=True)) + r")"


def a_numero(s: str) -> Optional[int]:
    s = s.strip()
    if s.isdigit():
        return int(s)
    return NUMEROS.get(s)


MESES = {m: i + 1 for i, m in enumerate(
    ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"])}


# ------------------------------------------------------------------------------------------- clasificación

TRAMITE = [
    "admitid", "excluid", "tribunal", "organo de seleccion", "organo tecnico de seleccion", "comision de seleccion",
    "comision de valoracion", "nombramiento", "se nombra", "nombra ", "nombran", "aprobados", "aprobadas",
    "han superado", "superado", "calificacion", "resultado", "adjudica", "desierta", "se proveen", "se provee",
    "toma de posesion", "cese", "fecha de", "fecha del", "fecha y lugar", "lugar y hora", "correccion de errores",
    "corrigen errores", "se corrige", "rectificacion", "modifica la composicion", "oferta de empleo publico",
    "oferta publica de empleo", "relacion de puestos", "plantilla", "lista provisional", "lista definitiva",
    "listado", "listas", "propuesta de", "baremo", "puntuacion", "renuncia", "jubilacion", "ordenanza", "tasa ",
    "acumulacion", "anulacion", "deja sin efecto", "se suspende", "suspension", "integracion", "permuta",
    "reingreso", "excedencia", "comision de servicios de", "funcionarios en practicas", "personal en practicas",
    "relacion definitiva", "relacion provisional", "seleccionad", "licitacion", "carrera profesional",
    "evaluacion del desempeno", "masa salarial", "retribuciones", "declara concluido", "declaran concluidos",
    "se publican", "los nombres", "se modifica", "por la que se modifica", "modificacion de las bases", "aprobacion de la lista",
    # no es empleo: subvenciones, ayudas, premios, presupuestos, asambleas...
    "subvenc", "ayudas", "ayuda econom", "ajudes", "bono ", "bonos ", "beca", "premio", "certamen", "decoracion", "asamblea",
    "presupuest", "pressupost", "ordenanza", "licencia de", "vivienda", "estudiantes", "matricula", "concesion de",
    "contrato de", "obras de", "suministro", "servicio de limpieza viaria",
    "emplazamiento", "procedimiento abreviado", "recurso", "convenio", "adhesion", "acuerdo-marco", "acuerdo marco",
    "ampliacion de", "subsanacion", "error material", "errores", "calendario", "cuadrante",
]
CONVOCA = [
    "convoca", "convocatoria", "convocatoria", "bases", "proceso selectivo", "procesos selectivos", "pruebas selectivas",
    "bolsa", "borsa", "provision", "plaza", "plazas", "placa", "places", "concurso-oposicion", "concurso oposicion",
    "oposicion", "seleccion de personal", "profesorado", "profesor", "empleo temporal", "lista de espera",
    "proces selectiu", "seleccio", "ocupacio", "puesto de trabajo", "puestos de trabajo", "lloc de treball",
]
# Para dar por buena una convocatoria tiene que hablar de personal/puestos, no solo de "bases" o "convocatoria".
EMPLEO = [
    "plaza", "plazas", "placa", "places", "puesto", "puestos", "lloc", "llocs", "proceso selectivo", "procesos selectivos",
    "pruebas selectivas", "proces selectiu", "bolsa", "borsa", "oposicion", "oposicio", "personal", "funcionari",
    "laboral", "cuerpo", "cuerpos", "escala", "profesor", "profesorado", "investigador", "policia", "bomber",
    "ingreso", "acceso", "provision", "empleo temporal", "ocupacio", "tecnic", "auxiliar", "administrativ",
    "conserje", "operari", "agente", "enfermer", "trabajador", "educador", "monitor", "psicolog", "arquitect", "ingenier",
]

AFIN = [
    "biolog", "bioquim", "biotecnolog", "biomedic", "quimic", "laboratorio", "microbiolog", "genetic", "genomic",
    "investigacion", "investigador", "cientific", "salud publica", "sanidad ambiental", "medio ambiente",
    "ambiental", "veterinari", "farmac", "analisis clinic", "inmunolog", "biologia molecular", "csic",
    "instituto de salud carlos iii", "fisabio", "doctor", "doctora", "doctores", "i+d", "ciencias",
    "calidad del agua", "control de calidad", "seguridad alimentaria", "agroaliment",
]

VEGA_BAJA = [
    "albatera", "algorfa", "almoradi", "benejuzar", "benferri", "benijofar", "bigastra", "callosa de segura",
    "catral", "cox", "daya nueva", "daya vieja", "dolores", "formentera del segura", "granja de rocamora",
    "guardamar del segura", "jacarilla", "los montesinos", "montesinos", "orihuela", "pilar de la horadada", "rafal",
    "redovan", "rojales", "san fulgencio", "san isidro", "san miguel de salinas", "torrevieja",
]
ORG_DIPUTACION = [
    "diputacion provincial de alicante", "diputacion de alicante", "suma gestion tributaria", "suma. gestion tributaria",
    "instituto alicantino de cultura juan gil-albert", "gil-albert", "consorcio provincial para el servicio de prevencion y extincion de incendios",
    "consorcio provincial de bomberos de alicante", "caja de credito provincial", "patronato provincial de turismo",
    "costa blanca", "marq", "proaguas", "mubag", "fundacion musical pedro herrero", "agencia provincial de la energia",
]
UNIV_CV = ["universidad de alicante", "universitat d'alacant", "universitat de valencia", "universidad de valencia",
           "politecnica de valencia", "politecnica de valencia", "jaume i", "miguel hernandez"]

GRUPO_POR_PUESTO = [
    ("A1", ["tecnico superior", "tecnica superior", "tecnico de administracion general", "tecnica de administracion general",
            "arquitecto", "arquitecta", "ingeniero de caminos", "ingeniera de caminos", "ingeniero superior", "psicolog",
            "licenciad", "medico", "medica", "abogad", "letrad", "asesor juridico", "asesora juridica", "biolog",
            "quimic", "economista", "secretario-interventor", "secretaria-interventora", "interventor", "tesorer",
            "profesor titular", "catedratic", "profesor ayudante doctor", "profesora ayudante doctora", "veterinari",
            "farmaceutic", "inspector", "facultativo superior", "cuerpo superior", "escala superior"]),
    ("A2", ["tecnico medio", "tecnica media", "tecnico de gestion", "tecnica de gestion", "ingeniero tecnico", "ingeniera tecnica",
            "arquitecto tecnico", "arquitecta tecnica", "trabajador social", "trabajadora social", "educador social",
            "educadora social", "enfermer", "agente de desarrollo local", "graduado social", "fisioterapeut",
            "maestr", "profesor de f.p.a", "profesora de f.p.a", "profesor de fpa", "inspector de policia", "intendente",
            "gestion economic", "cuerpo de gestion", "escala de gestion", "terapeuta ocupacional", "logopeda", "bibliotecari"]),
    ("C1", ["administrativo", "administrativa", "agente de policia local", "agentes de policia local", "policia local",
            "oficial de policia", "tecnico especialista", "tecnica especialista", "delineante", "inspector de obras",
            "tecnico auxiliar", "tecnica auxiliar", "bombero", "agente medioambiental", "monitor deportivo", "cuerpo general administrativo"]),
    ("C2", ["auxiliar administrativ", "auxiliar", "oficial de primera", "oficial de segunda", "oficial de oficios",
            "conductor", "conductora", "notificador", "electricista", "fontaner", "jardiner", "mecanic", "cocinero"]),
    ("AP", ["conserje", "ordenanza", "peon", "operari", "limpiador", "limpiadora", "subalterno", "subalterna",
            "vigilante", "ayudante de oficios", "agrupaciones profesionales", "personal de servicios"]),
]
TITULACION_GRUPO = {
    "A1": "Grado universitario (o licenciatura)",
    "A2": "Grado universitario (o diplomatura)",
    "B": "Técnico superior de FP",
    "C1": "Bachiller o técnico de FP",
    "C2": "Graduado en ESO",
    "AP": "Sin titulación específica",
}


def tipo_proceso(titulo: str, texto: str = "") -> Tuple[str, str]:
    """
    (tipo, acceso). acceso = 'libre' o 'interno' (solo para quien ya es funcionario).
    Manda el título; el texto solo desempata si el título no dice nada, y nunca para "provisión de puestos"
    (aparece en todas las convocatorias, en el nombre del reglamento).
    """
    tipo, acceso = _tipo(titulo)
    if tipo != "Proceso selectivo":
        return tipo, acceso
    tx = texto[:3000]
    acceso = "interno" if ("promocion interna" in titulo + tx and "libre" not in titulo + tx) else "libre"
    if "concurso-oposicion" in tx or "concurso oposicion" in tx:
        return "Concurso-oposición", acceso
    if "sistema de oposicion" in tx or "mediante oposicion" in tx or "por oposicion" in tx:
        return "Oposición", acceso
    if "bolsa de trabajo" in tx or "bolsa de empleo" in tx or "borsa de treball" in tx:
        return "Bolsa de trabajo", "libre"
    return tipo, acceso


def _tipo(t: str) -> Tuple[str, str]:
    if "bolsa" in t or "borsa" in t or "lista de espera" in t or "empleo temporal" in t:
        return "Bolsa de trabajo", "libre"
    if "libre designacion" in t:
        return "Libre designación", "interno"
    if "comision de servicios" in t:
        return "Comisión de servicios", "interno"
    if "concurso de traslados" in t or "concurso general" in t or "concurso especifico" in t or "provision de puestos" in t \
            or "proveer puesto" in t or "provision del puesto" in t or "provision de puesto" in t or "concurso unitario" in t:
        return "Concurso de provisión de puestos", "interno"
    if "movilidad" in t and "libre" not in t:
        return "Movilidad", "interno"
    acceso = "interno" if ("promocion interna" in t and "libre" not in t) else "libre"
    if "concurso-oposicion" in t or "concurso oposicion" in t or "concurso - oposicion" in t:
        return "Concurso-oposición", acceso
    if "oposicion" in t:
        return "Oposición", acceso
    if any(k in t for k in ("profesor", "profesorado", "cuerpos docentes universitarios", "personal docente e investigador",
                             "ayudante doctor", "investigador")):
        return "Plaza docente o de investigación", acceso
    if "concurso" in t:
        return "Concurso de méritos", acceso
    return "Proceso selectivo", acceso


def grupo_de(titulo: str, texto: str) -> Optional[str]:
    m = re.search(r"(?:sub)?grupo\s*:?\s*(a1|a2|c1|c2)\b", titulo) or re.search(r"[\s,(](a1|a2|c1|c2)[\s.,)]", " " + titulo + " ")
    if m:
        return m.group(1).upper()
    if re.search(r"agrupaciones? profesionales?|\bgrupo e\b|\(ap\)", titulo):
        return "AP"
    for g, keys in GRUPO_POR_PUESTO:
        if any(k in titulo for k in keys):
            return g
    src = texto[:20000]
    m = re.search(r"subgrupo\s*(?:de clasificacion\s*(?:profesional)?\s*)?:?\s*(a1|a2|c1|c2)\b", src) or \
        re.search(r"\bgrupo\s*:?\s*(a1|a2|c1|c2)\b", src) or re.search(r"\bgrupo ([abc]), subgrupo ([abc][12])\b", src)
    if m:
        return m.group(m.lastindex).upper()
    if re.search(r"agrupaciones? profesionales?", src[:5000]):
        return "AP"
    for g, keys in GRUPO_POR_PUESTO:
        if any(k in src[:1500] for k in keys):
            return g
    return None


def titulacion_de(texto_original: str) -> Optional[str]:
    t = texto_original
    m = re.search(r"(?:estar en posesi[oó]n|hallarse en posesi[oó]n|poseer|tener)\s+(?:o en condiciones de obtener\s+)?"
                  r"(?:del?|la|el)\s+(t[ií]tulo[^.;:]{5,220})", t, re.I)
    if m:
        s = re.sub(r"\s+", " ", m.group(1)).strip(" ,")
        return s[:200]
    m = re.search(r"Titulaci[oó]n(?: exigida| requerida)?\s*:\s*([^.;\n]{5,200})", t, re.I)
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()[:200]
    return None


def plazas_de(t: str) -> Optional[int]:
    m = re.search(_NUM_RE + r"\s*\(?\d*\)?\s*plazas?\b", t)
    if m:
        return a_numero(m.group(1))
    if re.search(r"\b(una|la) plaza\b|\bplaza de\b|\bplaza numero\b|\bpuesto de\b", t):
        return 1
    return None


def plazo_de(texto: str, fuente: str, fecha_pub: datetime.date) -> Dict[str, Any]:
    """
    Busca el plazo de presentación. Devuelve {inicio, fin, regla, cuenta_desde, estimado}.
    cuenta_desde = boletín cuya publicación abre el plazo (BOE, DOGV, BOP). Si no es el de este anuncio,
    el plazo todavía no se puede calcular (se abrirá cuando salga allí).
    """
    t = norm(texto)
    out: Dict[str, Any] = {"inicio": None, "fin": None, "regla": None, "cuenta_desde": None, "estimado": True}
    # 1) Fecha explícita: "hasta el 15 de enero de 2027"
    m = re.search(r"(?:plazo|solicitudes|instancias)[^.]{0,160}?hasta el(?: dia)? (\d{1,2}) de (" + "|".join(MESES) + r") de (20\d\d)", t)
    if m:
        try:
            out["fin"] = datetime.date(int(m.group(3)), MESES[m.group(2)], int(m.group(1)))
            out["regla"] = f"hasta el {m.group(1)} de {m.group(2)} de {m.group(3)}"
            out["estimado"] = False
            out["inicio"] = fecha_pub
            return out
        except ValueError:
            pass
    # 2) "plazo de presentación de solicitudes será de veinte días hábiles a contar desde el siguiente al de la publicación ... en el BOE"
    U = r"\s*(?:\(\d+\)\s*)?(dias? habiles|dies habils|dias? naturales|dies naturals|dias?|dies|mes(?:es)?|mesos)"
    pats = [
        r"(?:plazo|termini)[^.]{0,140}?(?:solicitudes|instancias|presentacion|admision|inscripcion|participacion|sol.?licituds|instancies)[^.]{0,140}?" + _NUM_RE + U,
        r"(?:solicitudes|instancias|sol.?licituds|instancies)[^.]{0,80}?(?:en el plazo de|dentro del plazo de|plazo de|termini de)\s*" + _NUM_RE + U,
        r"(?:plazo|termini) de " + _NUM_RE + r"\s*(?:\(\d+\)\s*)?(dias? habiles|dies habils|dias? naturales|dies naturals)",
    ]
    malos = re.compile(r"recurso|reposicion|contencioso|alegacion|reclamacion|subsana|recurs |al.legacions|exposicion publica|informacion publica")
    for p in pats:
        m = None
        for cand in re.finditer(p, t):
            if malos.search(t[max(0, cand.start() - 200): cand.end()]):
                continue
            m = cand
            break
        if not m:
            continue
        n = a_numero(m.group(1))
        if not n or n > 90:
            continue
        u = m.group(2)
        unidad = "meses" if u.startswith("mes") else ("naturales" if "natural" in u else "habiles")
        if unidad == "meses" and n > 3:
            continue
        cola = t[m.end(): m.end() + 320]
        ref = None
        mm = re.search(r"boletin oficial del estado|\bboe\b|diari oficial de la generalitat|diario oficial de la generalitat|\bdogv\b|"
                       r"boletin oficial de la provincia|\bbop\b|butlleti oficial de la provincia|tablon|sede electronica", cola)
        if mm:
            k = mm.group(0)
            ref = "BOE" if ("estado" in k or k == "boe") else ("DOGV" if ("generalitat" in k or k == "dogv") else
                                                                ("BOP" if ("provincia" in k or k == "bop") else "sede"))
        out["regla"] = f"{n} {'días hábiles' if unidad == 'habiles' else ('días naturales' if unidad == 'naturales' else ('mes' if n == 1 else 'meses'))}" + \
            (f" desde la publicación en el {ref}" if ref in ("BOE", "DOGV", "BOP") else (" desde la publicación en la sede/tablón" if ref else ""))
        fuente_ref = {"BOE": "BOE", "DOGV": "DOGV", "BOP Alicante": "BOP", "BOP Castellón": "BOP"}.get(fuente)
        out["cuenta_desde"] = ref or fuente_ref
        if ref is None or ref == fuente_ref:
            out["inicio"] = fecha_pub + datetime.timedelta(days=1)
            out["fin"] = sumar_plazo(fecha_pub, n, unidad)
        out["_n"], out["_unidad"] = n, unidad
        return out
    return out


# ------------------------------------------------------------------------------------------------ fuentes


class Http:
    def __init__(self, delay_s: float = 0.35):
        self.delay_s = delay_s
        self.n = 0
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA})

    def get(self, url: str, **kw) -> "requests.Response":
        time.sleep(self.delay_s)
        self.n += 1
        r = self.s.get(url, timeout=kw.pop("timeout", 40), **kw)
        return r


def _as_list(x: Any) -> List[Any]:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def ambito_boe(departamento: str, titulo: str) -> Optional[str]:
    d, t = norm(departamento), norm(titulo)
    if d == "administracion local":
        if any(re.search(r"ayuntamiento de " + re.escape(v) + r"\b", t) for v in VEGA_BAJA):
            return "Vega Baja"
        if "diputacion provincial de alicante" in t:
            return "Diputación de Alicante"
        if re.search(r"\((alicante|alacant)", t) or re.search(r"(ayuntamiento|diputacion provincial) de (alicante|alacant)\b", t):
            return "Provincia de Alicante"
        if re.search(r"\((valencia|castellon|castello)", t) or re.search(
                r"(ayuntamiento|diputacion provincial) de (valencia|castellon|castello de la plana)\b", t):
            return "Municipios CV (Valencia y Castellón)"
        return None
    if d == "universidades":
        return "Universidades CV" if any(u in t for u in UNIV_CV) else None
    if d.startswith("comunitat valenciana") or "comunitat valenciana" in d:
        return "Generalitat Valenciana"
    if d.startswith("comunidad") or d.startswith("ciudad de") or d.startswith("ciudad autonoma"):
        return None
    return "Estado"


def ambito_cv(organismo: str) -> str:
    o = norm(organismo)
    if any(k in o for k in ORG_DIPUTACION):
        return "Diputación de Alicante"
    if any(re.search(r"(ayuntamiento|ajuntament) (de |d')?" + re.escape(v) + r"\b", o) for v in VEGA_BAJA):
        return "Vega Baja"
    if any(u in o for u in UNIV_CV):
        return "Universidades CV"
    if o.startswith("ayuntamiento") or o.startswith("ajuntament") or "mancomunidad" in o or "consorcio" in o \
            or "diputacion" in o or "entidad local" in o:
        return "Municipios CV (Valencia y Castellón)"
    return "Generalitat Valenciana"


class Fuentes:
    def __init__(self, http: Http):
        self.http = http

    # ---------------- BOE
    def boe_dia(self, dia: datetime.date) -> Optional[List[Dict[str, Any]]]:
        r = self.http.get(f"https://www.boe.es/datosabiertos/api/boe/sumario/{dia:%Y%m%d}", headers={"Accept": "application/json"})
        if r.status_code == 404:
            return []  # no hay BOE ese día
        r.raise_for_status()
        diario = _as_list(((r.json() or {}).get("data") or {}).get("sumario", {}).get("diario"))
        out = []
        for di in diario:
            for sec in _as_list(di.get("seccion")):
                if sec.get("codigo") != "2B":
                    continue
                for dep in _as_list(sec.get("departamento")):
                    items = [(None, it) for it in _as_list(dep.get("item"))]
                    for ep in _as_list(dep.get("epigrafe")):
                        items += [(ep.get("nombre"), it) for it in _as_list(ep.get("item"))]
                    for ep_name, it in items:
                        url_pdf = it.get("url_pdf")
                        if isinstance(url_pdf, dict):
                            url_pdf = url_pdf.get("texto")
                        out.append({
                            "id": it.get("identificador"),
                            "fuente": "BOE",
                            "fecha_pub": dia.isoformat(),
                            "organismo": dep.get("nombre"),
                            "epigrafe": ep_name,
                            "titulo": it.get("titulo"),
                            "url": it.get("url_html") or f"https://www.boe.es/diario_boe/txt.php?id={it.get('identificador')}",
                            "url_pdf": url_pdf,
                        })
        return out

    def boe_texto(self, ident: str) -> str:
        r = self.http.get(f"https://www.boe.es/diario_boe/xml.php?id={ident}")
        r.raise_for_status()
        r.encoding = "utf-8"
        m = re.search(r"<texto>(.*)</texto>", r.text, re.S)
        return strip_html(m.group(1)) if m else ""

    # ---------------- DOGV
    DOGV_API = "https://dogv.gva.es/dogv-portal"

    def dogv_numero(self, num: int) -> Optional[Dict[str, Any]]:
        r = self.http.get(f"{self.DOGV_API}/dogv/{num}?ordenSumario=1&lang=es_es")
        if r.status_code != 200:
            return None
        return r.json()

    def dogv_ultimo(self) -> Dict[str, Any]:
        r = self.http.get(f"{self.DOGV_API}/dogv/latest?lang=es_es")
        r.raise_for_status()
        return r.json()

    @staticmethod
    def dogv_items(data: Dict[str, Any]) -> Tuple[Optional[datetime.date], List[Dict[str, Any]]]:
        fecha = None
        for d in data.get("disposiciones") or []:
            fp = d.get("fechaPublicacion")
            if fp:
                fecha = datetime.datetime.strptime(fp, "%d/%m/%Y").date()
                break
        out = []
        for d in data.get("disposiciones") or []:
            sec = norm((d.get("seccion") or {}).get("descripcion"))
            if not sec.startswith("ii."):
                continue
            out.append({
                "id": f"DOGV-{d.get('codigoInsercion')}",
                "dogv_id": d.get("id"),
                "fuente": "DOGV",
                "fecha_pub": (datetime.datetime.strptime(d["fechaPublicacion"], "%d/%m/%Y").date() if d.get("fechaPublicacion") else fecha).isoformat(),
                "organismo": d.get("organismo"),
                "titulo": (d.get("titulo") or "").strip(),
                "url": f"https://dogv.gva.es/datos{d['urlPdf']}" if d.get("urlPdf") else "https://dogv.gva.es",
                "url_pdf": f"https://dogv.gva.es/datos{d['urlPdf']}" if d.get("urlPdf") else None,
            })
        return fecha, out

    def dogv_texto(self, dogv_id: Any) -> str:
        r = self.http.get(f"{self.DOGV_API}/disposicion/{dogv_id}?lang=es_es")
        r.raise_for_status()
        return strip_html((r.json() or {}).get("texto") or "")

    # ---------------- BOP Alicante
    def bop_alicante_dia(self, dia: datetime.date) -> List[Dict[str, Any]]:
        xml = f"<raiz><entrada><registro><fechaPub>{dia:%d/%m/%Y}</fechaPub><tipoorganismo></tipoorganismo></registro></entrada></raiz>"
        r = self.http.get(
            "https://sede.diputacionalicante.es/wp-content/themes/Desarrollo-Diputacion/webservices/wseConsultaAjax.php",
            params={"nemo": "BOP_CON", "param": xml, "usuario": "-"},
        )
        r.raise_for_status()
        try:
            data = json.loads(r.text)
        except ValueError:
            return []
        b = (data or {}).get("boletin") or {}
        out = []
        for bloque in _as_list(b.get("bop")):
            for reg in _as_list(bloque.get("registro")):
                g = lambda k: (reg.get(k) or [""])[0] if isinstance(reg.get(k), list) else (reg.get(k) or "")  # noqa: E731
                out.append({
                    "id": f"BOPA-{g('anyo')}-{g('edicto')}",
                    "fuente": "BOP Alicante",
                    "fecha_pub": datetime.datetime.strptime(g("fechaPublica"), "%d/%m/%Y").date().isoformat() if g("fechaPublica") else dia.isoformat(),
                    "organismo": g("ampliacion") or g("definicion"),
                    "localidad": g("denominacion"),
                    "seccion_bop": f"{g('gndenom')} · {g('desecun')}",
                    "titulo": g("extracto"),
                    "url": g("ubicacion"),
                    "url_pdf": g("ubicacion"),
                })
        return out

    def pdf_texto(self, url: str, max_pages: int = 6) -> str:
        r = self.http.get(url, timeout=60)
        r.raise_for_status()
        from pypdf import PdfReader

        rd = PdfReader(io.BytesIO(r.content))
        partes = []
        for p in rd.pages[:max_pages]:
            try:
                partes.append(p.extract_text() or "")
            except Exception:  # noqa: BLE001
                pass
        return re.sub(r"\s+", " ", " ".join(partes))

    # ---------------- BOP Castellón (solo el último boletín: su portal no tiene API de fechas)
    def bop_castellon_ultimo(self) -> List[Dict[str, Any]]:
        r = self.http.get("https://bop.dipcas.es/PortalBOP/")
        r.raise_for_status()
        t = re.sub(r"<script.*?</script>", "", r.text, flags=re.S)
        mf = re.search(r"Sumario BOP N\S*\s*(\d+)</label>.*?(\d{2}/\d{2}/\d{4})", t, re.S)
        fecha = datetime.datetime.strptime(mf.group(2), "%d/%m/%Y").date() if mf else datetime.date.today()
        out = []
        organismo = ""
        for m in re.finditer(r'<span class="titulo2">([^<]+)</span>|descargarAnuncio/es/(\w+)"', t):
            if m.group(1):
                organismo = strip_html(m.group(1))
                continue
            code = m.group(2)
            cola = t[m.end(): m.end() + 1500]
            txt = re.sub(r"<[^>]+>", "|", cola)
            partes = [p.strip() for p in re.split(r"\|+", txt) if p.strip() and p.strip() != "ui-button" and p.strip() != '">']
            titulo = strip_html(partes[0]) if partes else ""
            out.append({
                "id": f"BOPCS-{code}",
                "fuente": "BOP Castellón",
                "fecha_pub": fecha.isoformat(),
                "organismo": organismo,
                "titulo": titulo,
                "url": f"https://bop.dipcas.es/PortalBOP/api/descargarAnuncio/es/{code}",
                "url_pdf": f"https://bop.dipcas.es/PortalBOP/api/descargarAnuncio/es/{code}",
            })
        return out


# ------------------------------------------------------------------------------------------------ almacén


class EmpleoStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        with self._c() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS empleo (
                    id TEXT PRIMARY KEY,
                    fuente TEXT,
                    fecha_pub TEXT,
                    datos_json TEXT,
                    first_seen_at TEXT,
                    avisos_enviados TEXT DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS empleo_dias (
                    fuente TEXT,
                    clave TEXT,
                    revisado_at TEXT,
                    PRIMARY KEY (fuente, clave)
                );
                """
            )

    def _c(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def count(self) -> int:
        with self._c() as c:
            return c.execute("SELECT COUNT(*) FROM empleo").fetchone()[0]

    def hecho(self, fuente: str, clave: str) -> bool:
        with self._c() as c:
            return c.execute("SELECT 1 FROM empleo_dias WHERE fuente=? AND clave=?", (fuente, clave)).fetchone() is not None

    def marcar(self, fuente: str, clave: str) -> None:
        with self._c() as c:
            c.execute("INSERT OR REPLACE INTO empleo_dias VALUES (?,?,?)", (fuente, clave, datetime.datetime.utcnow().isoformat(timespec="seconds")))

    def existe(self, ident: str) -> bool:
        with self._c() as c:
            return c.execute("SELECT 1 FROM empleo WHERE id=?", (ident,)).fetchone() is not None

    def guardar(self, d: Dict[str, Any]) -> bool:
        """True si es nueva."""
        now = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._c() as c:
            row = c.execute("SELECT first_seen_at FROM empleo WHERE id=?", (d["id"],)).fetchone()
            first = row["first_seen_at"] if row else now
            d["first_seen_at"] = first
            c.execute(
                "INSERT INTO empleo (id, fuente, fecha_pub, datos_json, first_seen_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET datos_json=excluded.datos_json, fecha_pub=excluded.fecha_pub",
                (d["id"], d["fuente"], d["fecha_pub"], json.dumps(d, ensure_ascii=False), first),
            )
        return row is None

    def todas(self) -> List[Dict[str, Any]]:
        with self._c() as c:
            rows = c.execute("SELECT datos_json, avisos_enviados, first_seen_at FROM empleo").fetchall()
        out = []
        for r in rows:
            d = json.loads(r["datos_json"])
            d["first_seen_at"] = r["first_seen_at"]
            d["_avisos"] = json.loads(r["avisos_enviados"] or "[]")
            out.append(d)
        return out

    def antiguedad_como_publicacion(self) -> None:
        """Primera carga: lo que ya estaba publicado no cuenta como novedad en el panel."""
        with self._c() as c:
            c.execute("UPDATE empleo SET first_seen_at = fecha_pub || 'T00:00:00Z'")

    def aviso_pendiente(self, d: Dict[str, Any], umbrales: List[int]) -> Optional[int]:
        dias = d.get("dias_para_cierre")
        if d.get("estado") != "abierta" or dias is None:
            return None
        sent = set(d.get("_avisos") or [])
        for th in sorted(umbrales):
            if dias <= th and th not in sent:
                sent.update(t for t in umbrales if t >= th)
                with self._c() as c:
                    c.execute("UPDATE empleo SET avisos_enviados=? WHERE id=?", (json.dumps(sorted(sent)), d["id"]))
                return th
        return None


# ------------------------------------------------------------------------------------------------ análisis


def es_convocatoria(titulo: str) -> bool:
    t = norm(titulo)
    if any(k in t for k in TRAMITE):
        return False
    return any(k in t for k in CONVOCA) and any(k in t for k in EMPLEO)


def analizar(item: Dict[str, Any], texto: str) -> Dict[str, Any]:
    titulo_n = norm(item.get("titulo"))
    texto_n = norm(texto)
    tipo, acceso = tipo_proceso(titulo_n + " " + norm(item.get("epigrafe")), texto_n)
    grupo = grupo_de(titulo_n + " " + norm(item.get("epigrafe")), texto_n)
    fecha_pub = datetime.date.fromisoformat(item["fecha_pub"])
    pl = plazo_de(texto, item["fuente"], fecha_pub)
    d = dict(item)
    d.update({
        "tipo": tipo,
        "acceso": acceso,
        "grupo": grupo,
        "titulacion": titulacion_de(texto) or (TITULACION_GRUPO.get(grupo) if grupo else None),
        "titulacion_deducida": not bool(titulacion_de(texto)),
        "plazas": plazas_de(titulo_n) or plazas_de(texto_n[:1500]),
        "plazo_inicio": pl["inicio"].isoformat() if pl.get("inicio") else None,
        "plazo_fin": pl["fin"].isoformat() if pl.get("fin") else None,
        "plazo_regla": pl.get("regla"),
        "plazo_cuenta_desde": pl.get("cuenta_desde"),
        "plazo_estimado": pl.get("estimado", True),
        "afin": any(k in titulo_n or k in texto_n[:3000] for k in AFIN),
        "resumen": (texto or "")[:420],
        "sin_texto": not bool(texto),
    })
    return d


def estado(d: Dict[str, Any], hoy: datetime.date) -> Dict[str, Any]:
    d = dict(d)
    fin = datetime.date.fromisoformat(d["plazo_fin"]) if d.get("plazo_fin") else None
    ini = datetime.date.fromisoformat(d["plazo_inicio"]) if d.get("plazo_inicio") else None
    pub = datetime.date.fromisoformat(d["fecha_pub"])
    d["dias_para_cierre"] = None
    if fin:
        if fin < hoy:
            d["estado"] = "cerrada"
        elif ini and ini > hoy:
            d["estado"] = "pendiente"
            d["dias_para_cierre"] = (fin - hoy).days
        else:
            d["estado"] = "abierta"
            d["dias_para_cierre"] = (fin - hoy).days
        d["plazo"] = f"Hasta el {fin:%d/%m/%Y}" + (" (estimado)" if d.get("plazo_estimado") else "")
    elif d.get("plazo_regla") and d.get("plazo_cuenta_desde") and d.get("plazo_cuenta_desde") not in ("sede",):
        # Plazo que se abre cuando se publique en otro boletín (normalmente el extracto en el BOE)
        d["estado"] = "pendiente" if (hoy - pub).days <= 75 else "cerrada"
        d["plazo"] = f"{d['plazo_regla'][0].upper()}{d['plazo_regla'][1:]} (aún no publicado allí)"
    else:
        d["estado"] = "sin_fecha" if (hoy - pub).days <= 45 else "cerrada"
        d["plazo"] = "Consulta las bases: " + (d.get("plazo_regla") or "plazo no indicado en el anuncio")
    return d


def organismo_boe(d: Dict[str, Any]) -> Dict[str, Any]:
    """En el BOE el 'departamento' de los anuncios municipales es 'ADMINISTRACIÓN LOCAL': se saca el nombre del título."""
    if d.get("fuente") == "BOE" and norm(d.get("organismo")) in ("administracion local", "universidades"):
        d["departamento"] = d["organismo"]
        m = re.search(r",\s*(?:del|de la)\s+((?:Ayuntamiento|Diputación|Consell|Consorcio|Mancomunidad|Cabildo|Universi|Entidad|Agencia|Patronato|Instituto)[^,]*?)(?:,|\s+por la que|\s+referente)", d.get("titulo") or "")
        if m:
            d["organismo"] = m.group(1).strip()
    return d


def _tokens(s: str) -> set:
    stop = {"de", "la", "el", "los", "las", "del", "y", "o", "a", "en", "para", "por", "una", "un", "plaza", "plazas",
            "convocatoria", "bases", "proceso", "selectivo", "ayuntamiento", "anuncio", "resolucion", "provision",
            "propiedad", "personal", "funcionario", "funcionaria", "carrera", "turno", "libre", "sistema", "que", "se",
            "referente", "proveer", "varias", "con", "al", "su", "le", "les", "mediante", "como", "dos", "tres"}
    return {w for w in re.findall(r"[a-z]{3,}", norm(s)) if w not in stop}


def _municipio(d: Dict[str, Any]) -> str:
    s = norm(d.get("localidad") or d.get("organismo") or "")
    m = re.search(r"(?:ayuntamiento|ajuntament)(?: de| d'| del)? ([a-z' -]+)", norm(d.get("titulo", "")) if d["fuente"] == "BOE" else s)
    if m:
        return re.split(r"\(|,| referente| por | sobre", m.group(1))[0].strip()
    return s


def enlazar(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Una convocatoria municipal suele salir tres veces: bases en el BOP, anuncio en el DOGV y extracto en el BOE
    (que es el que abre el plazo). Se agrupan por municipio + palabras del puesto, y se toma el plazo del BOE.
    """
    boe_local = [x for x in items if x["fuente"] == "BOE" and norm(x.get("departamento") or x.get("organismo")) == "administracion local"]
    usados = set()
    for x in items:
        if x["fuente"] == "BOE" or x.get("plazo_fin"):
            continue
        if x.get("plazo_cuenta_desde") not in ("BOE", None):
            continue
        mun = _municipio(x)
        tx = _tokens(x["titulo"])
        pub = datetime.date.fromisoformat(x["fecha_pub"])
        best, score = None, 0.0
        for b in boe_local:
            if b["id"] in usados or not mun or mun not in norm(b["titulo"]):
                continue
            bp = datetime.date.fromisoformat(b["fecha_pub"])
            if not (pub - datetime.timedelta(days=10) <= bp <= pub + datetime.timedelta(days=120)):
                continue
            tb = _tokens((b.get("resumen") or "") + " " + b["titulo"])
            sc = len(tx & tb) / max(1, len(tx))
            if sc > score:
                best, score = b, sc
        if best and score >= 0.34:
            usados.add(best["id"])
            x["plazo_inicio"], x["plazo_fin"] = best.get("plazo_inicio"), best.get("plazo_fin")
            x["plazo_regla"] = best.get("plazo_regla") or x.get("plazo_regla")
            x["plazo_estimado"] = True
            x.setdefault("otras_publicaciones", []).append({"fuente": "BOE", "fecha": best["fecha_pub"], "url": best["url"]})
            best["_duplicado_de"] = x["id"]
    return [x for x in items if not x.get("_duplicado_de")]


# ------------------------------------------------------------------------------------------------ orquesta


def run(config: Dict[str, Any], db_path: str, skip_network: bool = False) -> Dict[str, Any]:
    ecfg = config.get("empleo") or {}
    if not ecfg.get("activo", True):
        return {"items": [], "nuevas": [], "avisos": [], "errores": [], "barrido": {}}
    hoy = datetime.date.today()
    dias_atras = int(ecfg.get("dias_atras", 40))
    desde = hoy - datetime.timedelta(days=dias_atras)
    tope = int(ecfg.get("max_textos_por_ejecucion", 900))
    fuentes_on = set(ecfg.get("fuentes", ["BOE", "DOGV", "BOP Alicante", "BOP Castellón"]))
    store = EmpleoStore(db_path)
    primera_vez = store.count() == 0
    http = Http(float(ecfg.get("delay_s", 0.35)))
    F = Fuentes(http)
    errores: List[str] = []
    nuevas_ids: List[str] = []
    stats = {"anuncios_vistos": 0, "convocatorias": 0, "textos_descargados": 0, "dias_revisados": 0}

    def procesar(item: Dict[str, Any], texto_fn) -> None:
        stats["anuncios_vistos"] += 1
        if not item.get("titulo") or not es_convocatoria(item["titulo"]):
            return
        if item["fuente"] == "BOE":
            amb = ambito_boe(item.get("organismo", ""), item["titulo"])
        elif item["fuente"] == "DOGV":
            amb = ambito_cv(item.get("organismo", ""))
        elif item["fuente"] == "BOP Alicante":
            org = norm(item.get("organismo"))
            loc = norm(item.get("localidad"))
            if any(k in org for k in ORG_DIPUTACION) or "diputacion" in norm(item.get("seccion_bop")):
                amb = "Diputación de Alicante"
            elif any(loc == v or loc.startswith(v) or v in org for v in VEGA_BAJA):
                amb = "Vega Baja"
            else:
                amb = "Provincia de Alicante"
        else:
            amb = "Municipios CV (Valencia y Castellón)" if "diputacio" not in norm(item.get("organismo")) else "Municipios CV (Valencia y Castellón)"
        if not amb:
            return
        if store.existe(item["id"]):
            return
        if stats["textos_descargados"] >= tope:
            return
        texto = ""
        try:
            texto = texto_fn(item) or ""
            stats["textos_descargados"] += 1
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] Texto de {item['id']} no disponible: {exc}")
        d = analizar(item, texto)
        d["ambito"] = amb
        stats["convocatorias"] += 1
        if store.guardar(d):
            nuevas_ids.append(d["id"])

    if not skip_network:
        # ---- BOE
        if "BOE" in fuentes_on:
            dia = desde
            while dia <= hoy:
                clave = dia.isoformat()
                if dia.weekday() != 6 and (not store.hecho("BOE", clave) or dia >= hoy - datetime.timedelta(days=1)):
                    try:
                        items = F.boe_dia(dia)
                        for it in items or []:
                            procesar(it, lambda x: F.boe_texto(x["id"]))
                        if dia < hoy:
                            store.marcar("BOE", clave)
                        stats["dias_revisados"] += 1
                    except Exception as exc:  # noqa: BLE001
                        print(f"[WARN] BOE {clave}: {exc}")
                        if dia >= hoy - datetime.timedelta(days=2):
                            errores.append(f"No se pudo leer el BOE del {dia:%d/%m}: {exc}")
                dia += datetime.timedelta(days=1)
        # ---- DOGV (por número, hacia atrás desde el último)
        if "DOGV" in fuentes_on:
            try:
                ultimo = F.dogv_ultimo()
                num = int((ultimo.get("cabecera") or {}).get("numeroDogv"))
                for _ in range(dias_atras):
                    if store.hecho("DOGV", str(num)) and num != int(ultimo["cabecera"]["numeroDogv"]):
                        num -= 1
                        continue
                    data = ultimo if num == int(ultimo["cabecera"]["numeroDogv"]) else F.dogv_numero(num)
                    if not data:
                        num -= 1
                        continue
                    fecha, items = F.dogv_items(data)
                    if fecha and fecha < desde:
                        break
                    for it in items:
                        procesar(it, lambda x: F.dogv_texto(x["dogv_id"]))
                    store.marcar("DOGV", str(num))
                    stats["dias_revisados"] += 1
                    num -= 1
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] DOGV: {exc}")
                errores.append(f"No se pudo leer el DOGV: {exc}")
        # ---- BOP Alicante
        if "BOP Alicante" in fuentes_on:
            dia = desde
            fallos = 0
            while dia <= hoy:
                clave = dia.isoformat()
                if dia.weekday() < 5 and (not store.hecho("BOP Alicante", clave) or dia >= hoy - datetime.timedelta(days=1)):
                    try:
                        for it in F.bop_alicante_dia(dia):
                            procesar(it, lambda x: F.pdf_texto(x["url_pdf"]))
                        if dia < hoy:
                            store.marcar("BOP Alicante", clave)
                        stats["dias_revisados"] += 1
                    except Exception as exc:  # noqa: BLE001
                        fallos += 1
                        print(f"[WARN] BOP Alicante {clave}: {exc}")
                dia += datetime.timedelta(days=1)
            if fallos > 3:
                errores.append(f"El BOP de Alicante falló {fallos} días; se reintentará mañana.")
        # ---- BOP Castellón
        if "BOP Castellón" in fuentes_on:
            try:
                for it in F.bop_castellon_ultimo():
                    procesar(it, lambda x: F.pdf_texto(x["url_pdf"], max_pages=3))
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] BOP Castellón: {exc}")

    stats["peticiones"] = http.n
    if primera_vez:
        store.antiguedad_como_publicacion()
    todas = [organismo_boe(estado(d, hoy)) for d in store.todas() if es_convocatoria(d.get("titulo", ""))]
    todas = enlazar(todas)
    todas = [estado(d, hoy) for d in todas]

    # Correo: las nuevas de tu zona o afines a tu perfil; el resto solo en el panel
    corr = ecfg.get("correo") or {}
    amb_correo = set(corr.get("ambitos", ["Vega Baja", "Diputación de Alicante"]))
    def al_correo(d: Dict[str, Any]) -> bool:
        return d.get("acceso") == "libre" and d.get("estado") in ("abierta", "pendiente", "sin_fecha") and (
            d.get("ambito") in amb_correo or (corr.get("afines", True) and d.get("afin")))

    ids_nuevas = set(nuevas_ids)
    nuevas = [] if primera_vez else [d for d in todas if d["id"] in ids_nuevas and al_correo(d)]
    avisos = []
    for d in todas:
        if al_correo(d) and d["id"] not in ids_nuevas:
            th = store.aviso_pendiente(d, ecfg.get("aviso_cierre_dias", [7, 2]))
            if th is not None:
                avisos.append(d)
    stats["nuevas_hoy"] = len(ids_nuevas)
    stats["primera_carga"] = primera_vez
    return {"items": todas, "nuevas": nuevas, "avisos": avisos, "errores": errores, "barrido": stats}


def export(items: List[Dict[str, Any]], barrido: Dict[str, Any], docs_data_dir: str, ventana_dias: int = 120) -> Dict[str, Any]:
    import os

    hoy = datetime.date.today()
    orden = {"abierta": 0, "pendiente": 1, "sin_fecha": 2, "cerrada": 3}
    vis = [
        {k: v for k, v in d.items() if not k.startswith("_")}
        for d in items
        if d.get("estado") != "cerrada" or (hoy - datetime.date.fromisoformat(d["fecha_pub"])).days <= 30
    ]
    vis = [d for d in vis if (hoy - datetime.date.fromisoformat(d["fecha_pub"])).days <= ventana_dias or d.get("estado") == "abierta"]
    vis.sort(key=lambda d: (orden.get(d.get("estado"), 9),
                            d.get("dias_para_cierre") if d.get("dias_para_cierre") is not None else 999,
                            d.get("fecha_pub", "")[::-1]))
    abiertas = [d for d in vis if d["estado"] == "abierta"]
    payload = {
        "updated_at": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stats": {
            "abiertas": len(abiertas),
            "pendientes": sum(1 for d in vis if d["estado"] == "pendiente"),
            "sin_fecha": sum(1 for d in vis if d["estado"] == "sin_fecha"),
            "cierran_7": sum(1 for d in abiertas if (d.get("dias_para_cierre") or 99) <= 7),
            "afines": sum(1 for d in vis if d.get("afin") and d["estado"] != "cerrada"),
            "total": len(vis),
        },
        "barrido": barrido,
        "items": vis,
    }
    with open(os.path.join(docs_data_dir, "empleo.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    with open(os.path.join(docs_data_dir, "empleo.js"), "w", encoding="utf-8") as f:
        f.write("window.__EMPLEO_DATA__ = ")
        json.dump(payload, f, ensure_ascii=False)
        f.write(";\n")
    return payload
