# -*- coding: utf-8 -*-
"""
Radar de Ayudas (Jacarilla, Alicante).

En vez de buscar por palabras clave, trae de la Base de Datos Nacional de Subvenciones TODAS las
convocatorias que puede pedir un particular (y, aparte, las de autónomos) con impacto en España,
la Comunitat Valenciana o la provincia de Alicante. Después filtra aquí por ámbito, tema y plazo,
que es lo que garantiza que no se escape ninguna por no haber acertado con el término de búsqueda.

Cada día: actualiza data/ayudas.db, regenera el panel y manda correo solo si hay ayudas nuevas
o alguna abierta que esté a punto de cerrar.
"""

import argparse
import datetime
import json
import os
import sys
from typing import Any, Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src import empleo as Empleo
from src.analyzer import AidAnalyzer
from src.bdns_client import BdnsClient
from src.notifier import AidNotifier
from src.storage import AidStorage


def load_dotenv(base_dir: str) -> None:
    path = os.path.join(base_dir, ".env")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if "tu_correo@" in v or "16_letras" in v:
                continue
            os.environ.setdefault(k.strip(), v)


def pre_registro(item: Dict[str, Any], num: str) -> Dict[str, Any]:
    """Lo que se sabe de una convocatoria solo con el listado, sin descargar su ficha."""
    return {
        "descripcion": item.get("descripcion"),
        "codigoBDNS": num,
        "fechaRecepcion": item.get("fechaRecepcion"),
        "organo": {"nivel1": item.get("nivel1"), "nivel2": item.get("nivel2"), "nivel3": item.get("nivel3")},
    }


def run(skip_network: bool = False) -> Dict[str, Any]:
    base = os.path.dirname(os.path.abspath(__file__))
    load_dotenv(base)
    with open(os.path.join(base, "config.json"), "r", encoding="utf-8") as f:
        config = json.load(f)
    bcfg = config.get("bdns", {})
    storage = AidStorage()
    analyzer = AidAnalyzer(config)
    client = BdnsClient(bcfg)
    errores: List[str] = []

    # ------------------------------------------------------------ 1. Barrido
    found: Dict[str, Tuple[Dict[str, Any], bool]] = {}
    fecha_desde = datetime.date.today() - datetime.timedelta(days=int(bcfg.get("dias_atras", 400)))
    regiones = bcfg.get("regiones", [1, 54, 55])
    if not skip_network:
        print("[1/4] Trayendo de la BDNS todo lo que puede pedir un particular (Estado, CV y Alicante)...")
        try:
            for item in client.sweep(bcfg.get("tipos_beneficiario_particular", [1, 5]), regiones, fecha_desde):
                num = str(item.get("numeroConvocatoria") or "")
                if num:
                    found[num] = (item, False)
            print(f"      Para particulares: {len(found)}")
        except Exception as exc:  # noqa: BLE001
            errores.append(f"No se pudo leer la BDNS (particulares): {exc}")
            print(f"[WARN] Barrido de particulares fallido: {exc}")

        if config.get("perfil", {}).get("abierto_a_darse_de_alta") or config.get("perfil", {}).get("es_autonomo"):
            try:
                n0 = len(found)
                for item in client.sweep(bcfg.get("tipos_beneficiario_autonomo", [3]), regiones, fecha_desde):
                    num = str(item.get("numeroConvocatoria") or "")
                    if num and num not in found:
                        found[num] = (item, True)
                print(f"      Solo para autónomos: {len(found) - n0}")
            except Exception as exc:  # noqa: BLE001
                errores.append(f"No se pudo leer la BDNS (autónomos): {exc}")
                print(f"[WARN] Barrido de autónomos fallido: {exc}")

        if not found:
            errores.append(
                "Hoy no se pudo consultar la Base de Datos Nacional de Subvenciones. "
                "El panel muestra los datos de la última revisión correcta."
            )

    # --------------------------------------------- 2. Filtrado y fichas
    print("[2/4] Filtrando por ámbito y tema, y descargando las fichas que lo merecen...")
    nuevas: List[Dict[str, Any]] = []
    avisos: List[Dict[str, Any]] = []
    fuera_ambito = 0
    descartadas_por_titulo = 0
    fichas = 0
    max_age = int(bcfg.get("refrescar_detalle_dias", 3))
    tope = int(bcfg.get("max_fichas_por_ejecucion", 400))

    for num, (item, req_auto) in found.items():
        pre = pre_registro(item, num)
        if not analyzer.ambito(pre)[0]:
            fuera_ambito += 1
            continue
        if not analyzer.worth_detail(pre):
            descartadas_por_titulo += 1
            storage.save(num, pre, analyzer.analyze(pre, requiere_autonomo=req_auto, sin_ficha=True), fetched_now=False)
            continue

        detail = storage.cached_detail(num, max_age)
        fetched_now = False
        if detail is None:
            if fichas >= tope:
                continue
            try:
                detail = client.detail(num)
                fetched_now = True
                fichas += 1
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] Ficha {num} no disponible: {exc}")
                continue
        if not detail.get("descripcion"):
            detail = {**detail, "descripcion": pre["descripcion"], "organo": detail.get("organo") or pre["organo"]}

        analysis = analyzer.analyze(detail, requiere_autonomo=req_auto)
        if storage.save(num, detail, analysis, fetched_now):
            nuevas.append(analysis)
        th = storage.due_reminders(analysis, config.get("aviso_cierre_dias", [10, 3]))
        if th is not None and analysis not in nuevas:
            avisos.append(analysis)

    # Las guardadas que hoy no han salido: el plazo cambia con los días aunque la ficha no cambie
    for num, detail in storage.all_details():
        if num not in found:
            sin_ficha = "fechaFinSolicitud" not in detail
            storage.save(num, detail, analyzer.analyze(detail, sin_ficha=sin_ficha), fetched_now=False)
    analyses = storage.all_analyses()

    # ------------------------------------------- 2b. Empleo público (BOE, DOGV, BOP)
    print("[2b] Revisando convocatorias de empleo público (BOE II.B, DOGV, BOP Alicante y Castellón)...")
    try:
        emp = Empleo.run(config, storage.db_path, skip_network=skip_network)
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] Empleo público fallido: {exc}")
        emp = {"items": [], "nuevas": [], "avisos": [], "errores": [f"No se pudo revisar el empleo público: {exc}"], "barrido": {}}
    errores.extend(emp["errores"])
    emp_payload = Empleo.export(emp["items"], emp["barrido"], storage.docs_data_dir, int((config.get("empleo") or {}).get("ventana_panel_dias", 120)))
    print(f"      Empleo: {emp_payload['stats']['abiertas']} abiertas, {emp_payload['stats']['pendientes']} pendientes de abrir, "
          f"{len(emp['nuevas'])} nuevas para el correo, {emp['barrido'].get('peticiones', 0)} peticiones.")

    # ------------------------------------------------ 3. Panel y 4. Correo
    print("[3/4] Actualizando el panel...")
    meta = {
        "perfil": config.get("perfil", {}),
        "ambito": "Estado, Comunitat Valenciana, Diputación de Alicante y " + ", ".join((config.get("ambito") or {}).get("municipios", [])),
        "categorias": {k: v.get("icono", "•") for k, v in (config.get("categorias") or {}).items() if not k.startswith("_")},
        "desgravaciones": config.get("desgravaciones", {}),
        "errores": errores,
        "barrido": {
            "revisadas": len(found),
            "fuera_de_ambito": fuera_ambito,
            "descartadas_por_titulo": descartadas_por_titulo,
            "fichas_descargadas": fichas,
            "peticiones_bdns": client.requests_made,
        },
    }
    payload = storage.export_web(analyses, meta)
    storage.log_run(
        busquedas=2,
        vistas=len(found),
        detalles=fichas,
        relevantes=payload["stats"]["relevantes"],
        nuevas=len(nuevas),
        errores=errores,
    )

    print("[4/4] Preparando el correo...")
    AidNotifier(config).send(payload, nuevas, avisos, errores, preview_path=os.path.join(base, "docs", "last_email_preview.html"),
                             empleo={"nuevas": emp["nuevas"], "avisos": emp["avisos"], "stats": emp_payload["stats"]})
    st = payload["stats"]
    print(
        f"[OK] {st['relevantes']} ayudas para ti ({st['abiertas']} abiertas, {st['proximas']} próximas, "
        f"{st['sin_fecha']} con plazo por confirmar) + {st['autonomo']} si te dieras de alta de autónomo · "
        f"{len(nuevas)} nuevas hoy · {client.requests_made} peticiones a la BDNS."
    )
    return payload


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Radar de Ayudas")
    p.add_argument("--offline", action="store_true", help="No consultar la BDNS (solo regenerar el panel con lo guardado)")
    run(skip_network=p.parse_args().offline)
