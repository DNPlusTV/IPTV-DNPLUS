#!/usr/bin/env python3
"""
Genera REPORTE.md a partir de los archivos .m3u del repositorio,
reutilizando la lógica de verificar_m3u.py (parseo + verificación).

Uso:
    python .script/generar_reporte.py IPTV-DNPLUS.m3u IPTVSVXtra.m3u PlutoTV-ES.m3u PlutoTV-MX.m3u
"""

import argparse
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from urllib.parse import urlparse

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import requests
import requests.adapters
import verificar_m3u
from verificar_m3u import parsear_m3u, verificar_canal

CODIGOS_POSIBLE_FALSO_POSITIVO = ("HTTP 403", "HTTP 451", "HTTP 401")
ETIQUETAS_GEO_EN_NOMBRE = (
    "geo-blocked",
    "geo blocked",
    "geobloqueado",
    "geo-bloqueado",
    "geo bloqueado",
)
PLATAFORMAS_DE_VIDEO = (
    "twitch.tv", "kick.com", "youtube.com", "youtu.be", "dailymotion.com", "dai.ly",
    "facebook.com", "fb.watch", "vimeo.com", "rumble.com", "odysee.com", "tiktok.com",
    "ok.ru", "vk.com", "vkvideo.ru", "trovo.live", "dlive.tv", "bitchute.com", "x.com", "twitter.com",
)
STREAM_DIRECTO = re.compile(r"\.(m3u8?|mpd|ts)(\?|$)", re.I)


def es_pagina_de_plataforma(url):
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if not any(host == d or host.endswith("." + d) for d in PLATAFORMAS_DE_VIDEO):
        return False
    return not STREAM_DIRECTO.search(u.path or "")


def motivo_falso_positivo(error, nombre="", url=""):
    if url and es_pagina_de_plataforma(url):
        return "plataforma"
    if nombre and any(etiqueta in nombre.lower() for etiqueta in ETIQUETAS_GEO_EN_NOMBRE):
        return "geo"
    if error and any(codigo in error for codigo in CODIGOS_POSIBLE_FALSO_POSITIVO):
        return "geo"
    return None


def es_posible_falso_positivo(error, nombre="", url=""):
    return motivo_falso_positivo(error, nombre, url) is not None


def verificar_archivo(ruta, hilos, timeout, max_por_servidor, reintentos, espera_reintento):
    print(f"\n[+] Procesando {ruta}...")
    canales = parsear_m3u(ruta)
    total = len(canales)
    print(f"    Canales encontrados: {total}")

    if total == 0:
        return []

    resultados = []
    with ThreadPoolExecutor(max_workers=hilos) as ex:
        futuros = {
            ex.submit(
                verificar_canal, c, timeout, max_por_servidor, reintentos, espera_reintento
            ): c
            for c in canales
        }
        completados = 0
        for fut in as_completed(futuros):
            r = fut.result()
            resultados.append(r)
            completados += 1
            if completados % 50 == 0 or completados == total:
                print(f"    [{completados}/{total}] verificados...")

    return resultados


def escapar_markdown(texto):
    return texto.replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")


def escribir_reporte(resultados_por_archivo, ruta_salida):
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")

    total_general = sum(len(r) for r in resultados_por_archivo.values())
    ok_general = sum(
        len([c for c in r if c["estado"].startswith("OK")])
        for r in resultados_por_archivo.values()
    )
    caidos_general = total_general - ok_general

    lineas = [
        "# 📡 Reporte de estado de canales\n",
        f"**Última verificación:** {fecha}\n",
        (
            "> ⚠️ **Nota importante:** este reporte se genera automáticamente desde "
            "servidores de GitHub Actions. Un canal puede aparecer como caído por "
            "geo-bloqueo, restricción de User-Agent/Referer o por ser una página de "
            "plataforma de video.\n"
        ),
        "## Resumen general\n",
        "| Total canales | ✅ OK | ❌ Caídos/Error |",
        "|---|---|---|",
        f"| {total_general} | {ok_general} | {caidos_general} |\n",
    ]

    for archivo, resultados in resultados_por_archivo.items():
        total = len(resultados)
        ok = [c for c in resultados if c["estado"].startswith("OK")]
        caidos = [c for c in resultados if c["estado"] == "ERROR"]

        lineas.append(f"## {archivo}\n")
        lineas.append(f"**Total:** {total} &nbsp;|&nbsp; **OK:** {len(ok)} &nbsp;|&nbsp; **Caídos:** {len(caidos)}\n")

        if not caidos:
            lineas.append("✅ Todos los canales respondieron correctamente.\n")
            continue

        por_categoria = {}
        for c in caidos:
            por_categoria.setdefault(c["categoria"], []).append(c)

        for categoria in sorted(por_categoria.keys()):
            lista = por_categoria[categoria]
            lineas.append(f"<details>\n<summary><strong>{categoria}</strong> ({len(lista)} caídos)</summary>\n")
            lineas.append("| Canal | Motivo |")
            lineas.append("|---|---|")
            for c in lista:
                motivo = motivo_falso_positivo(c["error"], c["nombre"], c.get("url", ""))
                if motivo == "plataforma":
                    marca = "🟡 *(plataforma de video, requiere yt-dlp)*"
                elif motivo == "geo":
                    marca = "🟡 *(posible falso positivo)*"
                else:
                    marca = "🔴"
                lineas.append(f"| {escapar_markdown(c['nombre'])} | {marca} {c['error']} |")
            lineas.append("\n</details>\n")

    with open(ruta_salida, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas))

    print(f"\n[+] Reporte guardado en: {ruta_salida}")
    print(f"[+] Resumen -> OK: {ok_general}  |  Caídos: {caidos_general} de {total_general}")


def main():
    ap = argparse.ArgumentParser(description="Genera REPORTE.md a partir de varios .m3u")
    ap.add_argument("archivos", nargs="+", help="Rutas de los .m3u a verificar")
    ap.add_argument("--salida", default="REPORTE.md", help="Archivo Markdown de salida")
    ap.add_argument("--hilos", type=int, default=30)
    ap.add_argument("--timeout", type=int, default=6)
    ap.add_argument("--max-por-servidor", type=int, default=1)
    ap.add_argument("--reintentos", type=int, default=1)
    ap.add_argument("--espera-reintento", type=float, default=1.0)
    args = ap.parse_args()

    adapter = requests.adapters.HTTPAdapter(pool_connections=args.hilos, pool_maxsize=args.hilos)
    verificar_m3u._SESSION.mount("http://", adapter)
    verificar_m3u._SESSION.mount("https://", adapter)

    resultados_por_archivo = {}
    for archivo in args.archivos:
        resultados_por_archivo[archivo] = verificar_archivo(
            archivo, args.hilos, args.timeout, args.max_por_servidor,
            args.reintentos, args.espera_reintento,
        )

    escribir_reporte(resultados_por_archivo, args.salida)


if __name__ == "__main__":
    main()
