#!/usr/bin/env python3
"""
Verificador de listas M3U (IPTV) - Versión corregida para DNPlusTV
------------------------------------------------------------------
Uso:
    python .script/verificar_m3u.py IPTV-DNPLUS.m3u
    python .script/verificar_m3u.py IPTV-DNPLUS.m3u --salida canales_caidos.txt --solo-ok IPTV-DNPLUS-OK.m3u
"""

import argparse
import re
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import requests
import requests.adapters
import urllib3
from requests.exceptions import (
    ConnectionError as ReqConnectionError,
    SSLError,
    Timeout,
    TooManyRedirects,
    RequestException,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "VLC/3.0.20 LibVLC/3.0.20",
    "Accept": "*/*",
    "Connection": "keep-alive",
}

_SESSION = requests.Session()
_semaforos_lock = threading.Lock()
_semaforos_por_host = {}


def _limpiar_valor_extvlcopt(valor):
    valor = valor.strip()
    if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in ("'", '"'):
        valor = valor[1:-1].strip()
    return valor


def parsear_m3u(ruta):
    """Extrae metadatos, línea #EXTINF original y URL de cada entrada."""
    canales = []
    with open(ruta, "r", encoding="utf-8", errors="ignore") as f:
        lineas = [l.strip() for l in f if l.strip()]

    i = 0
    while i < len(lineas):
        linea = lineas[i]
        if linea.startswith("#EXTINF"):
            extinf_raw = linea
            nombre = linea.split(",", 1)[-1].strip() if "," in linea else "Sin nombre"
            m_grupo = re.search(r'group-title=["\']([^"\']*)["\']', linea)
            categoria = m_grupo.group(1) if m_grupo else "Sin categoría"

            j = i + 1
            url = None
            user_agent = None
            referrer = None
            extras = []

            while j < len(lineas):
                l = lineas[j]
                if l.startswith("#EXTVLCOPT:http-user-agent="):
                    user_agent = _limpiar_valor_extvlcopt(l.split("=", 1)[1])
                    extras.append(l)
                    j += 1
                    continue
                if l.startswith("#EXTVLCOPT:http-referrer=") or l.startswith("#EXTVLCOPT:http-referer="):
                    referrer = _limpiar_valor_extvlcopt(l.split("=", 1)[1])
                    extras.append(l)
                    j += 1
                    continue
                if l.startswith("#"):
                    extras.append(l)
                    j += 1
                    continue
                url = l
                break

            if url:
                canales.append({
                    "extinf": extinf_raw,
                    "extras": extras,
                    "nombre": nombre,
                    "categoria": categoria,
                    "url": url,
                    "user_agent": user_agent,
                    "referrer": referrer,
                })
            i = j + 1
        else:
            i += 1

    return canales


def clasificar_error(exc):
    if isinstance(exc, Timeout):
        return "TIMEOUT (no respondió a tiempo)"
    if isinstance(exc, SSLError):
        return "ERROR SSL/TLS"
    if isinstance(exc, TooManyRedirects):
        return "DEMASIADAS REDIRECCIONES"
    if isinstance(exc, ReqConnectionError):
        return "ERROR DE CONEXIÓN (servidor caído / DNS / rechazado)"
    if isinstance(exc, RequestException):
        return f"ERROR DE RED ({type(exc).__name__})"
    return f"ERROR DESCONOCIDO ({type(exc).__name__})"


def evaluar_contenido(resp, url):
    content_type = resp.headers.get("Content-Type", "").lower()
    ruta_url = url.lower().split("?")[0]
    es_manifiesto = ruta_url.endswith((".m3u8", ".m3u")) or "mpegurl" in content_type

    if es_manifiesto:
        try:
            inicio = next(resp.iter_content(chunk_size=512), b"")
        except Exception:
            inicio = b""
        texto = inicio.decode("utf-8", errors="ignore").strip()

        if texto.startswith("#EXTM3U"):
            return True, None
        if "<html" in texto.lower() or "<!doctype" in texto.lower():
            return False, "responde 200 pero devuelve HTML (no el manifiesto)"
        if not texto:
            return False, "responde 200 pero el cuerpo llegó vacío"
        return False, "responde 200 pero no parece un manifiesto M3U válido"

    if content_type and not any(t in content_type for t in ("video", "mpegurl", "octet-stream", "mp2t")):
        if "html" in content_type or "text/plain" in content_type:
            return False, f"responde 200 pero Content-Type es '{content_type}' (no es video)"

    return True, None


def _semaforo_de(url, max_conexiones):
    host = urlparse(url).netloc
    with _semaforos_lock:
        sem = _semaforos_por_host.get(host)
        if sem is None:
            sem = threading.Semaphore(max_conexiones)
            _semaforos_por_host[host] = sem
    return sem


def _intentar_una_vez(url, headers, timeout, verify=True):
    timeout_conexion = min(4, timeout)
    resp = _SESSION.get(
        url,
        headers=headers,
        timeout=(timeout_conexion, timeout),
        stream=True,
        allow_redirects=True,
        verify=verify,
    )
    try:
        codigo = resp.status_code
        if codigo >= 400:
            return None, f"HTTP {codigo}", codigo
        valido, motivo = evaluar_contenido(resp, resp.url or url)
        if valido:
            return "OK", None, codigo
        return None, f"CONTENIDO INVÁLIDO ({motivo})", codigo
    finally:
        resp.close()


def verificar_canal(canal, timeout, max_conexiones_por_servidor=1, reintentos=1, espera_reintento=1.5):
    url = canal["url"]
    headers = dict(HEADERS)
    if canal.get("user_agent"):
        headers["User-Agent"] = canal["user_agent"]
    if canal.get("referrer"):
        headers["Referer"] = canal["referrer"]

    sem = _semaforo_de(url, max_conexiones_por_servidor)
    ultimo_error = None

    with sem:
        for intento in range(reintentos + 1):
            fue_error_de_conexion = False
            try:
                estado, error, _ = _intentar_una_vez(url, headers, timeout)
                if estado == "OK":
                    canal["estado"] = "OK"
                    canal["error"] = None
                    return canal
                ultimo_error = error
            except SSLError:
                try:
                    estado, error, _ = _intentar_una_vez(url, headers, timeout, verify=False)
                    if estado == "OK":
                        canal["estado"] = "OK (SSL inválido, pero responde)"
                        canal["error"] = None
                        return canal
                    ultimo_error = f"{error} (con SSL inválido)"
                except Exception as e2:
                    ultimo_error = clasificar_error(e2)
                    fue_error_de_conexion = isinstance(e2, ReqConnectionError)
            except ReqConnectionError as e:
                ultimo_error = clasificar_error(e)
                fue_error_de_conexion = True
            except Exception as e:
                ultimo_error = clasificar_error(e)

            if intento < reintentos and not fue_error_de_conexion:
                time.sleep(espera_reintento * (intento + 1))
            elif fue_error_de_conexion:
                break

    canal["estado"] = "ERROR"
    canal["error"] = ultimo_error
    return canal


def main():
    ap = argparse.ArgumentParser(description="Verificador de listas M3U/IPTV")
    ap.add_argument("archivo", help="Ruta del archivo .m3u a verificar")
    ap.add_argument("--salida", default="canales_caidos.txt", help="Nombre del .txt de salida con caídos")
    ap.add_argument("--solo-ok", default=None, help="Opcional: guarda un .m3u solo con los canales OK")
    ap.add_argument("--hilos", type=int, default=30, help="Cantidad de hilos en paralelo (default 30)")
    ap.add_argument("--timeout", type=int, default=6, help="Timeout de lectura por canal en segundos (default 6)")
    ap.add_argument("--max-por-servidor", type=int, default=1, help="Máx. conexiones simultáneas por host (default 1)")
    ap.add_argument("--reintentos", type=int, default=1, help="Reintentos antes de marcar caído (default 1)")
    ap.add_argument("--espera-reintento", type=float, default=1.0, help="Espera base en segundos entre reintentos")
    args = ap.parse_args()

    print(f"[+] Leyendo lista: {args.archivo}")
    canales = parsear_m3u(args.archivo)
    total = len(canales)
    print(f"[+] Canales encontrados: {total}")

    if total == 0:
        print("[!] No se encontraron canales. Verifica el formato del archivo.")
        sys.exit(1)

    adapter = requests.adapters.HTTPAdapter(pool_connections=args.hilos, pool_maxsize=args.hilos)
    _SESSION.mount("http://", adapter)
    _SESSION.mount("https://", adapter)

    print(f"[+] Verificando con {args.hilos} hilos, timeout {args.timeout}s...\n")

    resultados = []
    completados = 0
    with ThreadPoolExecutor(max_workers=args.hilos) as ex:
        futuros = {
            ex.submit(
                verificar_canal,
                c,
                args.timeout,
                args.max_por_servidor,
                args.reintentos,
                args.espera_reintento,
            ): c
            for c in canales
        }
        for fut in as_completed(futuros):
            r = fut.result()
            resultados.append(r)
            completados += 1
            estado_txt = "OK" if r["estado"].startswith("OK") else "CAÍDO"
            print(f"[{completados}/{total}] {estado_txt:6} - {r['nombre']} ({r['categoria']})")

    caidos = [r for r in resultados if r["estado"] == "ERROR"]
    ok = [r for r in resultados if r["estado"].startswith("OK")]

    por_categoria = {}
    for c in caidos:
        por_categoria.setdefault(c["categoria"], []).append(c)

    with open(args.salida, "w", encoding="utf-8") as f:
        f.write("REPORTE DE VERIFICACIÓN M3U\n")
        f.write(f"Archivo analizado: {args.archivo}\n")
        f.write(f"Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"Total canales: {total}\n")
        f.write(f"OK: {len(ok)}   |   Caídos/Error: {len(caidos)}\n")
        f.write("=" * 60 + "\n\n")

        if not caidos:
            f.write("¡Todos los canales respondieron correctamente!\n")
        else:
            for categoria in sorted(por_categoria.keys()):
                lista = por_categoria[categoria]
                f.write(f"=== CATEGORÍA: {categoria} ({len(lista)} caídos) ===\n\n")
                for c in lista:
                    f.write(f"Nombre : {c['nombre']}\n")
                    f.write(f"Error  : {c['error']}\n")
                    f.write(f"Enlace : {c['url']}\n")
                    f.write("-" * 50 + "\n")
                f.write("\n")

    if args.solo_ok:
        with open(args.solo_ok, "w", encoding="utf-8") as f_ok:
            f_ok.write("#EXTM3U\n")
            for c in ok:
                f_ok.write(f"{c['extinf']}\n")
                for extra in c["extras"]:
                    f_ok.write(f"{extra}\n")
                f_ok.write(f"{c['url']}\n")
        print(f"[+] Lista limpia guardada en: {args.solo_ok}")

    print(f"\n[+] Listo. Reporte guardado en: {args.salida}")
    print(f"[+] Resumen -> OK: {len(ok)}  |  Caídos: {len(caidos)} de {total}")


if __name__ == "__main__":
    main()
