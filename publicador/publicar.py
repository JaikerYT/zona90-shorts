"""Publica en YouTube los shorts pedidos en publicar/*.json.

Cada petición se atiende una sola vez: el resultado queda en resultados/<nombre>.json.
Para repetir una petición fallida, sube su campo "intento" (1, 2, 3...).
Solo usa la biblioteca estándar. Las claves llegan por variables de entorno (secretos de GitHub).
"""
import datetime as dt, json, os, pathlib, sys, time, urllib.error, urllib.parse, urllib.request

RAIZ = pathlib.Path(os.environ.get("RAIZ", ".")).resolve()
API = os.environ.get("YT_API", "https://www.googleapis.com")
OAUTH = os.environ.get("YT_OAUTH", "https://oauth2.googleapis.com/token")
CANAL = "UChw69lUZEIIfEXPsU33XX9w"          # ZONA 90 ESP: no se publica en ningún otro
ESPERA = float(os.environ.get("ESPERA", "30"))
CLAVES = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")


class Fallo(Exception):
    def __init__(self, msg, codigo=0):
        super().__init__(msg); self.codigo = codigo


def http(metodo, url, datos=None, cab=None, plazo=300):
    r = urllib.request.Request(url, data=datos, headers=cab or {}, method=metodo)
    try:
        with urllib.request.urlopen(r, timeout=plazo) as f:
            return f.headers, f.read()
    except urllib.error.HTTPError as e:
        cuerpo = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(cuerpo); err = j.get("error")
            motivo = (f"{err.get('message')} [{(err.get('errors') or [{}])[0].get('reason')}]"
                      if isinstance(err, dict) else f"{err}: {j.get('error_description')}")
        except ValueError:
            motivo = "respuesta sin detalle"
        raise Fallo(f"HTTP {e.code}: {motivo}", e.code)
    except OSError as e:
        raise Fallo(f"Fallo de red: {type(e).__name__}")


class YouTube:
    def __init__(self):
        faltan = [c for c in CLAVES if not os.environ.get(c, "").strip()]
        if faltan:
            raise Fallo("Faltan estos secretos en GitHub: " + ", ".join(faltan))
        i, s, r = (os.environ[c].strip() for c in CLAVES)
        q = urllib.parse.urlencode(dict(client_id=i, client_secret=s, refresh_token=r, grant_type="refresh_token"))
        self.t = json.loads(http("POST", OAUTH, q.encode())[1])["access_token"]

    def llama(self, metodo, ruta, datos=None, cab=None, **q):
        c = {"Authorization": "Bearer " + self.t, **(cab or {})}
        if isinstance(datos, dict):
            datos = json.dumps(datos).encode(); c.setdefault("Content-Type", "application/json; charset=UTF-8")
        h, b = http(metodo, f"{API}{ruta}?{urllib.parse.urlencode(q)}", datos, c)
        return h, (json.loads(b) if b.strip() else {})

    def comprueba_canal(self):
        ids = [x["id"] for x in self.llama("GET", "/youtube/v3/channels", part="id", mine="true")[1].get("items", [])]
        if ids != [CANAL]:
            raise Fallo(f"Las claves no son del canal ZONA 90 ESP (canal: {ids or 'ninguno'})")

    def ya_subido(self, titulo):
        """Evita duplicados: mismo título en las últimas 48 horas."""
        its = self.llama("GET", "/youtube/v3/playlistItems", part="snippet", playlistId="UU" + CANAL[2:], maxResults=20)[1]["items"]
        lim = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48)
        for x in its:
            s = x["snippet"]
            if s["title"].strip() == titulo.strip() and dt.datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00")) > lim:
                return s["resourceId"]["videoId"]

    def sube(self, p, video):
        meta = {"snippet": {"title": p["titulo"], "description": p["descripcion"], "tags": p.get("etiquetas", []),
                            "categoryId": "17", "defaultLanguage": p["idioma"], "defaultAudioLanguage": p["idioma"]},
                "status": {"privacyStatus": p.get("privacidad", "public"), "selfDeclaredMadeForKids": False}}
        datos = video.read_bytes()
        h, _ = self.llama("POST", "/upload/youtube/v3/videos", meta,
                          {"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(datos))},
                          uploadType="resumable", part="snippet,status",
                          notifySubscribers="true" if p.get("avisar", True) else "false")
        return json.loads(http("PUT", h["Location"], datos, {"Content-Type": "video/mp4"}, 600)[1])["id"]


def archivo(ruta):
    p = (RAIZ / ruta).resolve()
    if RAIZ not in p.parents or not p.is_file():
        raise Fallo(f"No encuentro el archivo {ruta}")
    return p


def atiende(p):
    r = {"avisos": []}
    yt = YouTube(); yt.comprueba_canal()
    if p.get("modo") == "comprobar":
        return {**r, "ok": True, "mensaje": "Claves correctas: canal ZONA 90 ESP"}
    if p.get("caduca") and dt.datetime.now(dt.timezone.utc) > dt.datetime.fromisoformat(p["caduca"]):
        raise Fallo("La petición ha caducado y no se publica")
    if len(p["titulo"]) > 100:
        raise Fallo("El título pasa de 100 caracteres")
    video, mini = archivo(p["video"]), archivo(p["miniatura"]) if p.get("miniatura") else None
    vid = None
    for n in range(5):
        vid = yt.ya_subido(p["titulo"])           # también tras un fallo dudoso: nunca se sube dos veces
        if vid:
            if n == 0: r["avisos"].append("Ya estaba en el canal: no se ha vuelto a subir")
            break
        try:
            vid = yt.sube(p, video); break
        except Fallo as e:
            if n == 4 or not (e.codigo in (0, 429) or e.codigo >= 500): raise
            print(f"Intento {n + 1}: {e}. Reintento."); time.sleep(ESPERA * 2 ** n)
    r.update(ok=True, id=vid, enlace=f"https://youtube.com/shorts/{vid}")
    for _ in range(40):
        its = yt.llama("GET", "/youtube/v3/videos", part="status,processingDetails", id=vid)[1].get("items", [])
        if its:
            r["privacidad"] = its[0]["status"]["privacyStatus"]
            r["proceso"] = its[0].get("processingDetails", {}).get("processingStatus")
            if r["proceso"] in ("succeeded", "failed", "terminated"): break
        time.sleep(ESPERA / 2)
    if r.get("proceso") != "succeeded": r["avisos"].append(f"Procesado sin terminar: {r.get('proceso')}")
    if r.get("privacidad") != p.get("privacidad", "public"): r["avisos"].append(f"Ha quedado en {r.get('privacidad')}")
    nuevo = "Ya estaba" not in " ".join(r["avisos"])
    if mini and nuevo:
        for n in range(4):                        # los Shorts solo la admiten ya procesados
            try:
                yt.llama("POST", "/upload/youtube/v3/thumbnails/set", mini.read_bytes(), {"Content-Type": "image/jpeg"}, videoId=vid)
                r["miniatura"] = True; break
            except Fallo as e:
                if n == 3: r["avisos"].append(f"Miniatura: {e}")
                else: time.sleep(ESPERA)
    if p.get("comentario") and nuevo:
        try:
            yt.llama("POST", "/youtube/v3/commentThreads", {"snippet": {"videoId": vid, "topLevelComment": {
                "snippet": {"textOriginal": p["comentario"]}}}}, part="snippet")
            r["comentario"] = True
        except Fallo as e:
            r["avisos"].append(f"Comentario: {e}")
    return r


def main():
    mal = False
    for f in sorted((RAIZ / "publicar").glob("*.json")):
        p = json.loads(f.read_text("utf-8")); salida = RAIZ / "resultados" / f.name
        n = p.get("intento", 1)
        if salida.exists() and json.loads(salida.read_text("utf-8")).get("intento", 1) >= n: continue
        try:
            r = atiende(p)
        except Exception as e:
            r = {"ok": False, "error": str(e) if isinstance(e, Fallo) else f"{type(e).__name__}: {e}"}; mal = True
        r.update(intento=n, fecha=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
        salida.parent.mkdir(exist_ok=True)
        salida.write_text(json.dumps(r, ensure_ascii=False, indent=1) + "\n", "utf-8")
        print(f.name, "->", json.dumps(r, ensure_ascii=False))
    return mal


if __name__ == "__main__":
    sys.exit(main())
