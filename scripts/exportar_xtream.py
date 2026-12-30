import urllib.request
import json

BASE = "http://31.43.191.125:8080"
USER = "vip7151790513216"
PASS = "8ae600c643bf"

def fetch_json(action):
    url = f"{BASE}/player_api.php?username={USER}&password={PASS}&action={action}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", errors="ignore"))

# VOD / Películas
vods = fetch_json("get_vod_streams")
vod_lines = ["#EXTM3U"]
if isinstance(vods, list):
    for item in vods:
        sid = item.get("stream_id")
        ext = item.get("container_extension") or "mp4"
        name = item.get("name") or f"Pelicula {sid}"
        logo = item.get("stream_icon") or ""
        grp = item.get("category_name") or "VOD"
        if sid:
            vod_lines.append(f'#EXTINF:-1 tvg-logo="{logo}" group-title="{grp}",{name}')
            vod_lines.append(f"{BASE}/movie/{USER}/{PASS}/{sid}.{ext}")

with open("dnplus_vod.m3u", "w", encoding="utf-8") as f:
    f.write("\n".join(vod_lines) + "\n")

# Series (catálogo base; los episodios se consultan con get_series_info&series_id=ID)
series = fetch_json("get_series")
ser_lines = ["#EXTM3U"]
if isinstance(series, list):
    for item in series:
        sid = item.get("series_id")
        name = item.get("name") or f"Serie {sid}"
        logo = item.get("cover") or ""
        grp = item.get("category_name") or "Series"
        if sid:
            ser_lines.append(f'#EXTINF:-1 tvg-logo="{logo}" group-title="{grp}",{name}')
            ser_lines.append(f"{BASE}/series/{USER}/{PASS}/{sid}.mp4")

with open("dnplus_series.m3u", "w", encoding="utf-8") as f:
    f.write("\n".join(ser_lines) + "\n")

print(f"VOD: {len(vods) if isinstance(vods, list) else 0} | Series: {len(series) if isinstance(series, list) else 0}")
