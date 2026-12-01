"""
Poczta – klient w stylu Outlooka z asystentem. Działa WYŁĄCZNIE na jednym prywatnym koncie Microsoft (adresy w POCZTA_ALLOWED).

  python poczta/serwer.py            # prawdziwa skrzynka (logowanie w przeglądarce kontem Microsoft)
  python poczta/serwer.py --mock     # dane przykładowe – nic nie łączy się z Microsoft
  python poczta/serwer.py --port 8780

Otwórz w przeglądarce: http://127.0.0.1:8780

Zabezpieczenia:
  * po zalogowaniu sprawdzane jest konto (/me) – każde spoza POCZTA_ALLOWED jest wylogowywane,
  * wszystkie wywołania Microsoft Graph idą tylko na /me/... (żadnych /users/..., żadnych skrzynek współdzielonych),
  * serwer słucha tylko na 127.0.0.1, wymaga tokenu sesji w każdym żądaniu API i sprawdza nagłówek Host,
  * „Usuń” przenosi do Elementów usuniętych – program nie ma funkcji trwałego usuwania.

AI: Claude Haiku 5.5 przez Claude Code (zużycie z planu Claude). Raz: `claude setup-token` i wklej token w Ustawieniach.
Bez AI asystent działa na regułach (pytania, dane, historia).
"""
import argparse
import hashlib
import hmac
from http.cookies import SimpleCookie
import glob
import shutil
import subprocess
import base64
import copy
import json
import os
import re
import secrets
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import msal
import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load_local_env(path):
    """Ustawienia tylko z tego komputera (plik lokalne.env, poza repozytorium): KLUCZ=wartość w każdej linii."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() and not k.strip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip())


load_local_env(HERE / "lokalne.env")
# Tryb chmury (Heroku): włącza się sam na Heroku (zmienna DYNO) albo po ustawieniu POCZTA_PUBLIC_URL.
# Wtedy: logowanie Microsoft tworzy sesję w ciasteczku, serwer słucha na $PORT, dane trzyma w POCZTA_DATA_DIR.
PUBLIC_URL = os.environ.get("POCZTA_PUBLIC_URL", "").rstrip("/")
CLOUD = bool(PUBLIC_URL or os.environ.get("DYNO"))
# adresy jednego konta Microsoft (główny i aliasy), np. "ja@outlook.com,ja@gmail.com" – bez nich nikt się nie zaloguje
ALLOWED = tuple(a.strip().lower() for a in os.environ.get("POCZTA_ALLOWED", "").split(",") if a.strip())
MAIN = ALLOWED[0] if ALLOWED else "ja@example.com"
USER_NAME = os.environ.get("POCZTA_USER_NAME", "")            # imię i nazwisko do podpisu i dla asystenta
AI_CONTEXT = os.environ.get("POCZTA_AI_CONTEXT", "")          # opcjonalnie: czym zajmuje się firma, marki itp.
GRAPH = "https://graph.microsoft.com/v1.0"
# Lokalnie: aplikacja Microsoftu "Microsoft Graph Command Line Tools" (wraca tylko na http://localhost).
# W chmurze: własna rejestracja w Azure (MS_CLIENT_ID + MS_CLIENT_SECRET) z adresem przekierowania https://<aplikacja>/.
# "consumers" = prywatne konta Microsoft (outlook.com), więc logowanie nie wymaga zgody administratora firmy.
CLIENT_ID = os.environ.get("MS_CLIENT_ID", "").strip() or "14d82eec-204b-4c2f-b7e8-296a70dab67e"
CLIENT_SECRET = os.environ.get("MS_CLIENT_SECRET", "").strip()  # spacje/nowe linie z wklejania psują sekret
TENANT = "consumers"
SCOPES = ["Mail.ReadWrite", "Mail.Send", "User.Read"]
DATA = Path(os.environ.get("POCZTA_DATA_DIR") or (HERE / ".data" if CLOUD else ROOT))
CACHE_FILE = DATA / ".auth" / "poczta_osobiste.token_cache.json"
VERIFIED_FILE = DATA / ".auth" / "poczta_osobiste.konto.json"
STATE_FILE = DATA / "data" / "poczta_stan.json"      # ustawienia, notatki, wyniki AI
KB_FILE = Path(os.environ.get("POCZTA_KB_FILE") or ROOT / "demo" / "baza_wiedzy.md")
AI_MODEL = os.environ.get("POCZTA_AI_MODEL", "claude-haiku-5-5")
TOKEN_FILE = DATA / ".auth" / "claude_token.txt"
AI_WORKDIR = DATA / "data" / "poczta_ai_tmp"   # pusty katalog roboczy dla claude -p (bez dostępu do projektu)
SESSION_SECRET = (os.environ.get("POCZTA_SECRET") or secrets.token_hex(32)).encode()
SESSION_DAYS = 30


CLAUDE_BIN = DATA / "bin" / "claude"  # Claude Code pobrany przez program (Heroku)
CLAUDE_PKG = "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/latest"


def install_claude():
    """Heroku/Linux bez Node.js: pobiera natywny Claude Code z oficjalnego rejestru npm (pakiet Anthropic),
    sprawdza sumę SHA-512 podaną przez rejestr i zapisuje plik wykonywalny w DATA/bin."""
    import hashlib as _h
    import tarfile
    meta = requests.get(CLAUDE_PKG, timeout=60).json()
    url, integrity = meta["dist"]["tarball"], meta["dist"]["integrity"]
    if not url.startswith("https://registry.npmjs.org/@anthropic-ai/") or not integrity.startswith("sha512-"):
        raise RuntimeError("Nieoczekiwany adres lub suma pakietu Claude Code")
    CLAUDE_BIN.parent.mkdir(parents=True, exist_ok=True)
    tgz = CLAUDE_BIN.with_suffix(".tgz")
    digest = _h.sha512()
    with requests.get(url, stream=True, timeout=600) as r, open(tgz, "wb") as fh:
        r.raise_for_status()
        for chunk in r.iter_content(1 << 20):
            digest.update(chunk)
            fh.write(chunk)
    if base64.b64encode(digest.digest()).decode() != integrity[len("sha512-"):]:
        tgz.unlink(missing_ok=True)
        raise RuntimeError("Suma kontrolna pobranego Claude Code się nie zgadza")
    tmp = CLAUDE_BIN.with_suffix(".part")
    with tarfile.open(tgz) as tf:
        member = next(m for m in tf.getmembers() if m.isfile() and m.name == "package/claude")
        with tf.extractfile(member) as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
    tgz.unlink(missing_ok=True)
    os.chmod(tmp, 0o755)
    tmp.replace(CLAUDE_BIN)
    return str(CLAUDE_BIN)


def find_claude():
    """Claude Code: POCZTA_CLAUDE_EXE, PATH, node_modules (Heroku), instalacja aplikacji Claude albo ~/.local/bin."""
    cands = [os.environ.get("POCZTA_CLAUDE_EXE"), str(CLAUDE_BIN), shutil.which("claude"),
             str(HERE / "node_modules" / ".bin" / "claude")]
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        found = glob.glob(os.path.join(appdata, "Claude", "claude-code", "*", "**", "claude.exe"), recursive=True)
        cands += sorted(found, key=os.path.getmtime, reverse=True)
    cands += [os.path.expanduser("~/.local/bin/claude.exe"), os.path.expanduser("~/.local/bin/claude"),
              os.environ.get("CLAUDE_CODE_EXECPATH")]
    # na Windows tylko prawdziwy plik .exe: nakładki .cmd/.bat (np. z npm) szłyby przez cmd.exe, który psuje argumenty
    ok = (lambda c: c.lower().endswith(".exe")) if os.name == "nt" else (lambda c: os.access(c, os.X_OK))
    return next((c for c in cands if c and os.path.isfile(c) and ok(c)), None)


LIST_FIELDS = ("id,conversationId,subject,from,toRecipients,ccRecipients,receivedDateTime,sentDateTime,isRead,"
               "hasAttachments,importance,flag,bodyPreview,isDraft,parentFolderId,categories")
FULL_FIELDS = LIST_FIELDS + ",bccRecipients,replyTo,body,uniqueBody,internetMessageId"
HTML_PREF = {"Prefer": 'outlook.body-content-type="html"'}
WELL_KNOWN = ("inbox", "sentitems", "drafts", "deleteditems", "junkemail", "archive", "outbox")
SMALL_ATT = 3 * 1024 * 1024


MY_ADDRS = set(ALLOWED)  # uzupełniane po zalogowaniu (np. outlook_<id>@outlook.com)


def is_mine(r):
    return addr_of(r) in MY_ADDRS


def Q(x):
    """Identyfikator wstawiany do ścieżki Graph – zakodowany, żeby nie dało się nim zmienić adresu."""
    return quote(str(x), safe="")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def addr_of(r):
    return ((r or {}).get("emailAddress") or {}).get("address", "").lower()


def html_to_text(html):
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["style", "script", "head", "title"]):
        t.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for p in soup.find_all(["p", "div", "tr", "li", "h1", "h2", "h3"]):
        p.append("\n")
    txt = soup.get_text()
    txt = re.sub(r"[ \t\xa0]+", " ", txt)
    return re.sub(r"\n\s*\n+", "\n\n", txt).strip()


def text_to_html(text):
    esc = (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return "<div style=\"font-family:Aptos,Calibri,Arial,sans-serif;font-size:11pt\">" + esc.replace("\n", "<br>") + "</div>"


# --------------------------------------------------------------------------- stan lokalny
class State:
    DEFAULT = {"settings": {"name": USER_NAME, "signature": "Pozdrawiam" + ("\n" + USER_NAME if USER_NAME else ""),
                            "ai_auto": True, "kb": True, "undo_seconds": 5},
               "notes": {}, "tasks": {}, "ai": {}}

    def __init__(self, path):
        self.path, self.lock = path, threading.RLock()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self.data = {}
        for k, v in self.DEFAULT.items():
            self.data.setdefault(k, copy.deepcopy(v))
        for k, v in self.DEFAULT["settings"].items():
            self.data["settings"].setdefault(k, v)

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            data = json.dumps(self.data, ensure_ascii=False, indent=1)
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(self.path)


# --------------------------------------------------------------------------- logowanie i Graph
class Auth:
    def __init__(self):
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        self.cache = msal.SerializableTokenCache()
        if CACHE_FILE.exists():
            try:
                self.cache.deserialize(CACHE_FILE.read_text())
            except Exception:  # noqa: BLE001 – uszkodzony plik = po prostu ponowne logowanie
                pass
        authority = f"https://login.microsoftonline.com/{TENANT}"
        if CLIENT_SECRET:  # chmura: własna aplikacja w Azure (aplikacja „web” z sekretem)
            self.app = msal.ConfidentialClientApplication(CLIENT_ID, client_credential=CLIENT_SECRET, authority=authority,
                                                          token_cache=self.cache)
        else:
            self.app = msal.PublicClientApplication(CLIENT_ID, authority=authority, token_cache=self.cache)
        self.state, self.flow, self.error, self.user = "none", None, "", None
        self.lock, self.cache_lock = threading.Lock(), threading.Lock()
        try:  # konto sprawdzone przy logowaniu (/me), na wypadek gdyby MSAL podawał inną nazwę użytkownika
            self.verified = json.loads(VERIFIED_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self.verified = {}
        acc = self._account()
        if acc and self.token():
            mail = acc["username"].lower() if acc["username"].lower() in ALLOWED else self.verified.get("mail", MAIN)
            self.state, self.user = "ok", {"mail": mail, "name": acc.get("name") or ""}

    def _persist(self):
        with self.cache_lock:  # odświeżanie tokenu bywa równoległe (kilka żądań naraz)
            if self.cache.has_state_changed:
                tmp = CACHE_FILE.with_suffix(".tmp")
                tmp.write_text(self.cache.serialize())
                tmp.replace(CACHE_FILE)
                self.cache.has_state_changed = False

    def _account(self):
        for a in self.app.get_accounts():
            if a.get("username", "").lower() in ALLOWED or a.get("home_account_id") == self.verified.get("id"):
                return a
            self.app.remove_account(a)  # inne konto w pamięci podręcznej – usuwamy
        self._persist()
        return None

    def token(self):
        acc = self._account()
        if not acc:
            return None
        res = self.app.acquire_token_silent(SCOPES, account=acc)
        self._persist()
        return res.get("access_token") if res else None

    def start(self, redirect_uri):
        """Logowanie w przeglądarce: Microsoft (lub Google dla kont założonych przez Google) wraca na redirect_uri z kodem.
        Kod urządzenia nie działa dla kont Microsoft logowanych przez Google, dlatego go nie używamy."""
        with self.lock:
            self.flow = self.app.initiate_auth_code_flow(SCOPES, redirect_uri=redirect_uri, prompt="select_account")
            if self.state != "ok":  # ponowne kliknięcie nie wylogowuje już zalogowanego konta
                self.state, self.error = "pending", ""
            return self.flow["auth_uri"]

    def finish(self, params):
        # przyjmujemy tylko powrót z logowania, które sami rozpoczęliśmy (zgodny „state”);
        # obce wejście na /?code=… lub /?error=… niczego nie zmienia
        if not self.flow or params.get("state") != self.flow.get("state"):
            return False
        if "code" not in params:
            self.flow = None
            if self.state != "ok":
                self.state, self.error = "error", "Logowanie przerwane – kliknij „Zaloguj się” jeszcze raz."
            return False
        try:
            res = self.app.acquire_token_by_auth_code_flow(self.flow, params)
        except ValueError as e:
            res = {"error": str(e)}
        self.flow = None
        if "access_token" not in res:
            self.state, self.error = "error", f"Logowanie nieudane: {res.get('error_description') or res.get('error')}"
            return False
        me = requests.get(f"{GRAPH}/me?$select=displayName,mail,userPrincipalName",
                          headers={"Authorization": "Bearer " + res["access_token"]}, timeout=60).json()
        claims = res.get("id_token_claims") or {}
        names = {(x or "").lower() for x in (me.get("mail"), me.get("userPrincipalName"),
                                              claims.get("preferred_username"), claims.get("email"))} - {""}
        mail = next((x for x in names if x in ALLOWED), None)
        if not mail:
            self.logout()
            self.state, self.error = "error", f"Zalogowano jako {', '.join(sorted(names))} – program działa tylko dla {' / '.join(ALLOWED)}."
            return False
        self._persist()
        hid = next((a["home_account_id"] for a in self.app.get_accounts()
                    if a.get("local_account_id") == claims.get("oid")), None) or (self.app.get_accounts() or [{}])[0].get("home_account_id")
        self.verified = {"id": hid, "mail": mail}
        VERIFIED_FILE.write_text(json.dumps(self.verified), encoding="utf-8")
        self.state, self.user = "ok", {"mail": mail, "name": me.get("displayName") or ""}
        return True

    def logout(self):
        for a in self.app.get_accounts():
            self.app.remove_account(a)
        self._persist()
        self.verified = {}
        VERIFIED_FILE.unlink(missing_ok=True)
        self.state, self.user, self.flow = "none", None, None

    def info(self):
        return {"state": "none" if self.state == "pending" else self.state, "error": self.error, "user": self.user,
                "allowed": " / ".join(ALLOWED)}


class GraphError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.draft_id = status, None


class Graph:
    """Klient Graph ograniczony do własnej skrzynki (/me)."""

    def __init__(self, auth):
        self.auth, self.s = auth, requests.Session()

    @staticmethod
    def _url(path):
        url = path if path.startswith("http") else GRAPH + path
        u = urlparse(url)
        p = unquote(u.path).lower()
        if (u.scheme != "https" or u.hostname != "graph.microsoft.com" or ".." in p or "\\" in p or "/users" in p
                or not (p == "/v1.0/me" or p.startswith("/v1.0/me/")) or u.fragment):
            raise PermissionError("Zablokowano: dozwolona jest tylko własna skrzynka (/me)")
        return url

    def call(self, method, path, raw=False, headers=None, **kw):
        url = self._url(path)
        for attempt in range(5):
            tok = self.auth.token()
            if not tok:
                raise GraphError(401, "Wymagane logowanie")
            r = self.s.request(method, url, headers={"Authorization": "Bearer " + tok, **(headers or {})}, timeout=120, **kw)
            if r.status_code in (429, 503, 504):
                ra = r.headers.get("Retry-After", "")
                time.sleep(min(int(ra) if ra.isdigit() else 2 ** attempt, 20))
                continue
            if r.status_code >= 400:
                try:
                    msg = r.json()["error"]["message"]
                except Exception:  # noqa: BLE001
                    msg = r.text[:300]
                raise GraphError(r.status_code, msg)
            if raw:
                return r
            return r.json() if r.content else {}
        raise GraphError(503, "Serwer Microsoft nie odpowiada – spróbuj ponownie")

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def upload_chunk(self, upload_url, chunk, start, total):
        host = urlparse(upload_url).hostname or ""
        if not (host.endswith(".office.com") or host.endswith(".office365.com") or host.endswith(".microsoft.com")):
            raise PermissionError("Nieoczekiwany adres wysyłania załącznika")
        r = requests.put(upload_url, data=chunk, timeout=300, headers={
            "Content-Length": str(len(chunk)), "Content-Range": f"bytes {start}-{start + len(chunk) - 1}/{total}"})
        if r.status_code >= 400:
            raise GraphError(r.status_code, r.text[:300])


# --------------------------------------------------------------------------- skrzynka (Graph)
FOLDER_RANK = {"inbox": 0, "sentitems": 1, "": 2, "archive": 3, "drafts": 4, "outbox": 4, "junkemail": 5, "deleteditems": 6}


def dedupe(msgs, wk_by_id):
    """Ta sama wiadomość (internetMessageId) bywa w kilku folderach – np. mail do samego siebie leży w Wysłanych
    i w Odebranych/Śmieciach. Pokazujemy jedną kopię, a pozostałe zapisujemy w „copies”."""
    groups = {}
    for m in msgs:
        groups.setdefault(m.get("internetMessageId") or m["id"], []).append(m)
    out = []
    for g in groups.values():
        g.sort(key=lambda m: FOLDER_RANK.get(wk_by_id.get(m.get("parentFolderId"), ""), 2))
        g[0]["copies"] = [{"id": c["id"], "folder": c.get("parentFolderId"), "isRead": c.get("isRead", True)} for c in g[1:]]
        out.append(g[0])
    return sorted(out, key=lambda m: m.get("sentDateTime") or m.get("receivedDateTime") or "")


class LiveMailbox:
    def __init__(self, auth):
        self.g, self.wk, self._mine = Graph(auth), {}, None

    def well_known(self):
        if not self.wk:
            for k in WELL_KNOWN:
                try:
                    self.wk[k] = self.g.get(f"/me/mailFolders/{k}?$select=id")["id"]
                except GraphError:
                    pass
        return self.wk

    def folders(self):
        out = []

        def rec(url, path, depth):
            data = self.g.get(url)
            while True:
                for f in data.get("value", []):
                    p = f"{path}/{f['displayName']}" if path else f["displayName"]
                    out.append({"id": f["id"], "name": f["displayName"], "path": p, "depth": depth,
                                "unread": f.get("unreadItemCount", 0), "total": f.get("totalItemCount", 0),
                                "parent": f.get("parentFolderId")})
                    if f.get("childFolderCount"):
                        rec(f"/me/mailFolders/{Q(f['id'])}/childFolders?$top=100", p, depth + 1)
                nxt = data.get("@odata.nextLink")
                if not nxt:
                    break
                data = self.g.get(nxt)

        rec("/me/mailFolders?$top=100", "", 0)
        wk = {v: k for k, v in self.well_known().items()}
        for f in out:
            f["wk"] = wk.get(f["id"], "")
        return out

    def messages(self, folder, q="", nxt=""):
        if nxt:
            data = self.g.get(nxt)
        elif q:
            base = f"/me/mailFolders/{Q(folder)}/messages" if folder and folder != "all" else "/me/messages"
            data = self.g.get(base, params={"$search": f'"{q.replace(chr(34), "")}"', "$select": LIST_FIELDS, "$top": "50"})
        else:
            data = self.g.get(f"/me/mailFolders/{Q(folder)}/messages",
                              params={"$select": LIST_FIELDS, "$orderby": "receivedDateTime desc", "$top": "60"})
        return {"items": data.get("value", []), "next": data.get("@odata.nextLink", "")}

    def thread(self, cid):
        data = self.g.get("/me/messages", headers=HTML_PREF, params={
            "$filter": f"conversationId eq '{cid.replace(chr(39), chr(39) * 2)}'", "$select": FULL_FIELDS, "$top": "200"})
        msgs = dedupe(data.get("value", []), {v: k for k, v in self.well_known().items()})
        for m in msgs:  # załączniki tylko dla pokazywanych kopii
            m["attachments"] = []
            if m.get("hasAttachments") or "cid:" in (m.get("body") or {}).get("content", ""):
                self._attachments(m)
        return msgs

    def my_addresses(self):
        """Adresy, z których wysyła ta skrzynka (konto Microsoft może wysyłać jako outlook_…@outlook.com)."""
        if self._mine is None:
            mine = set(ALLOWED)
            ok = False
            try:
                me = self.g.get("/me", params={"$select": "id,mail,userPrincipalName"})
                mine |= {(me.get(k) or "").lower() for k in ("mail", "userPrincipalName")}
                if me.get("id"):  # konto Microsoft założone na cudzy adres wysyła jako outlook_<id>@outlook.com
                    mine.add(f"outlook_{me['id'].lower()}@outlook.com")
                sent = self.g.get("/me/mailFolders/sentitems/messages", params={"$select": "from", "$top": "20"})
                mine |= {addr_of(m.get("from")) for m in sent.get("value", [])}
                ok = True
            except (GraphError, PermissionError):
                pass
            if not ok:  # nie zapamiętujemy nieudanego odczytu – spróbujemy przy następnym zapytaniu
                return sorted(mine)
            self._mine = sorted(mine - {""})
            MY_ADDRS.update(self._mine)
        return self._mine

    def _attachments(self, m):
        try:
            atts = self.g.get(f"/me/messages/{Q(m['id'])}/attachments",
                              params={"$select": "id,name,contentType,size,isInline"}).get("value", [])
        except GraphError:
            return
        body = (m.get("body") or {}).get("content", "")
        for a in atts:
            if a.get("isInline") and "cid:" in body and a.get("size", 0) < 4_000_000:
                try:
                    full = self.g.get(f"/me/messages/{Q(m['id'])}/attachments/{Q(a['id'])}")
                    if full.get("contentId") and full.get("contentBytes"):
                        uri = f"data:{full.get('contentType') or 'image/png'};base64,{full['contentBytes']}"
                        body = body.replace("cid:" + full["contentId"], uri)
                        continue
                except GraphError:
                    pass
            m["attachments"].append({"id": a["id"], "name": a.get("name"), "contentType": a.get("contentType"),
                                     "size": a.get("size", 0), "inline": a.get("isInline", False)})
        if m.get("body"):
            m["body"]["content"] = body

    def message(self, mid):
        m = self.g.get(f"/me/messages/{Q(mid)}", headers=HTML_PREF, params={"$select": FULL_FIELDS})
        m["attachments"] = []
        self._attachments(m)
        return m

    def attachment(self, mid, aid):
        meta = self.g.get(f"/me/messages/{Q(mid)}/attachments/{Q(aid)}", params={"$select": "name,contentType"})
        r = self.g.call("GET", f"/me/messages/{Q(mid)}/attachments/{Q(aid)}/$value", raw=True)
        return meta.get("name") or "zalacznik", meta.get("contentType") or "application/octet-stream", r.content

    def contact(self, email):
        data = self.g.get("/me/messages", params={"$search": f'"participants:{email}"', "$select": LIST_FIELDS, "$top": "40"})
        return data.get("value", [])

    def action(self, ids, op, folder=""):
        wk, done, moved = self.well_known(), 0, []
        for mid in ids:
            if op in ("read", "unread"):
                self.g.call("PATCH", f"/me/messages/{Q(mid)}", json={"isRead": op == "read"})
            elif op in ("flag", "unflag", "complete"):
                st = {"flag": "flagged", "unflag": "notFlagged", "complete": "complete"}[op]
                self.g.call("PATCH", f"/me/messages/{Q(mid)}", json={"flag": {"flagStatus": st}})
            elif op in ("move", "delete", "archive", "junk", "inbox"):
                dest = folder if op == "move" else wk.get({"delete": "deleteditems", "archive": "archive",
                                                            "junk": "junkemail", "inbox": "inbox"}[op])
                if not dest:
                    raise GraphError(400, "Brak folderu docelowego")
                new = self.g.call("POST", f"/me/messages/{Q(mid)}/move", json={"destinationId": dest})
                moved.append({"old": mid, "new": new.get("id", mid)})  # Graph nadaje przeniesionej wiadomości nowe id
            else:
                raise GraphError(400, f"Nieznana operacja {op}")
            done += 1
        return {"done": done, "moved": moved}

    def send(self, p):
        mode, rec = p.get("mode", "new"), lambda xs: [{"emailAddress": {"address": x}} for x in xs or []]
        fields = {"toRecipients": rec(p.get("to")), "ccRecipients": rec(p.get("cc")), "bccRecipients": rec(p.get("bcc")),
                  "subject": p.get("subject", ""), "importance": p.get("importance", "normal")}
        html = p.get("html", "")
        if p.get("draft_id"):
            did = p["draft_id"]
            self.g.call("PATCH", f"/me/messages/{Q(did)}", json={**fields, "body": {"contentType": "html", "content": html}})
        elif mode in ("reply", "replyAll", "forward"):
            fn = {"reply": "createReply", "replyAll": "createReplyAll", "forward": "createForward"}[mode]
            draft = self.g.call("POST", f"/me/messages/{Q(p['mid'])}/{fn}", headers=HTML_PREF, json={})
            did = draft["id"]
            quoted = (draft.get("body") or {}).get("content", "")
            m = re.search(r"<body[^>]*>", quoted, re.I)
            content = quoted[:m.end()] + html + quoted[m.end():] if m else html + quoted
            self.g.call("PATCH", f"/me/messages/{Q(did)}", json={**fields, "body": {"contentType": "html", "content": content}})
        else:
            did = self.g.call("POST", "/me/messages", json={**fields, "body": {"contentType": "html", "content": html}})["id"]
        try:
            self._finish_send(did, p)
        except GraphError as e:
            e.draft_id = did  # wersja robocza już istnieje – klient ponowi na niej, zamiast tworzyć duplikat
            raise
        return did

    def _finish_send(self, did, p):
        for a in p.get("attachments") or []:
            raw = base64.b64decode(a["b64"])
            if len(raw) < SMALL_ATT:
                self.g.call("POST", f"/me/messages/{Q(did)}/attachments", json={
                    "@odata.type": "#microsoft.graph.fileAttachment", "name": a["name"],
                    "contentType": a.get("contentType") or "application/octet-stream", "contentBytes": a["b64"]})
            else:
                sess = self.g.call("POST", f"/me/messages/{Q(did)}/attachments/createUploadSession", json={
                    "AttachmentItem": {"attachmentType": "file", "name": a["name"], "size": len(raw)}})
                step = 10 * 320 * 1024  # Graph: kawałki będące wielokrotnością 320 KiB
                for i in range(0, len(raw), step):
                    self.g.upload_chunk(sess["uploadUrl"], raw[i:i + step], i, len(raw))
        for aid in p.get("remove_attachments") or []:
            self.g.call("DELETE", f"/me/messages/{Q(did)}/attachments/{Q(aid)}")
        if p.get("send"):
            self.g.call("POST", f"/me/messages/{Q(did)}/send")

    def discard_draft(self, did):
        # wersja robocza trafia do Elementów usuniętych (bez trwałego usuwania)
        self.action([did], "delete")


# --------------------------------------------------------------------------- skrzynka przykładowa (--mock)
class MockMailbox:
    def __init__(self):
        self.f = [("inbox", "Skrzynka odbiorcza"), ("drafts", "Wersje robocze"), ("sentitems", "Elementy wysłane"),
                  ("deleteditems", "Elementy usunięte"), ("archive", "Archiwum"), ("junkemail", "Wiadomości-śmieci"),
                  ("f-klienci", "Klienci"), ("f-dostawcy", "Dostawcy")]
        self.msgs = {}
        now = datetime.now(timezone.utc)

        def t(h):
            return (now - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")

        me = ("Jan Kowalski", MAIN)
        A = ("Anna Nowak", "anna.nowak@hotel-baltyk.pl")
        P = ("Piotr Zieliński", "p.zielinski@zielinski-eventy.pl")
        K = ("Katarzyna Wiśniewska", "k.wisniewska@firma.example")
        M = ("Marek Lewandowski", "marek@cukiernia-lewandowski.pl")
        N = ("Newsletter Allegro", "newsletter@allegro.pl")
        threads = [
            ("c1", "Krówki z logo na konferencję – zapytanie", [
                (A, [me], 70, "Dzień dobry,\n\nprzygotowujemy konferencję dla 400 osób w dniach 18–19 listopada. Interesują nas krówki z logo hotelu (ok. 3 kg) oraz 400 szt. czekoladek w kartonikach z nadrukiem.\n\nCzy jest możliwość przygotowania wyceny? Jaki byłby czas realizacji?\n\nPozdrawiam\nAnna Nowak\nHotel Bałtyk, dział eventów\ntel. 601 222 333", "inbox", True),
                (me, [A], 66, "Dzień dobry Pani Anno,\n\ndziękuję za zapytanie. Krówki z logo: ok. 64 zł netto/kg, czekoladki w kartonikach z nadrukiem: ok. 2,90 zł netto/szt. Czas realizacji to ok. 10–14 dni roboczych od akceptacji projektu.\n\nCzy mogę prosić o logo w wersji wektorowej?\n\nPozdrawiam\nJan Kowalski", "sentitems", True),
                (A, [me], 30, "Dziękuję za szybką odpowiedź.\n\nW załączniku przesyłam logo (PDF). Czy zdążymy, jeśli akceptacja projektu będzie do 31.10? Potrzebujemy towaru najpóźniej 14.11.\n\nI jeszcze pytanie – czy dostawa jest wliczona w cenę, czy liczona osobno?\n\nPozdrawiam\nAnna Nowak", "inbox", False),
                (A, [me], 3, "Dzień dobry,\n\nuprzejmie przypominam się w sprawie terminu – musimy dziś potwierdzić zamówienie u dyrekcji. Proszę o informację, czy 14.11 jest realne.\n\nAnna Nowak", "inbox", False),
            ]),
            ("c2", "Faktura FV/2026/10/118 – korekta", [
                (P, [me], 50, "Dzień dobry,\n\nna fakturze FV/2026/10/118 jest błędny NIP (powinien być 584-26-11-777). Proszę o fakturę korygującą.\n\nKwota 4 870,50 zł brutto została opłacona 22.10.\n\nPiotr Zieliński", "inbox", True),
                (me, [P], 47, "Dzień dobry Panie Piotrze,\n\nprzekazałem do księgowości – korektę prześlę jutro.\n\nPozdrawiam\nJan", "sentitems", True),
                (P, [me], 5, "Dzień dobry, czy korekta już jest? Księgowość zamyka miesiąc 05.11.\n\nPozdrawiam\nPiotr", "inbox", False),
            ]),
            ("c3", "Projekt opakowania – druga poprawka", [
                (K, [me], 26, "Janek, w załączniku druga wersja projektu kartonika dla hotelu. Zmieniłam kolor tła na granat i powiększyłam logo. Daj znać, czy wysyłamy do klienta.\n\nKasia", "inbox", True),
                (me, [K], 25, "Wygląda dobrze, tylko logo jeszcze 10% mniejsze i będzie OK. Wyślij mi poprawioną wersję.\n\nW.", "sentitems", True),
                (K, [me], 2, "Poprawione, w załączniku. Wysyłasz sam do klienta?\n\nK.", "inbox", False),
            ]),
            ("c4", "Dostawa surowca – zmiana terminu", [
                (M, [me], 100, "Dzień dobry,\n\ninformuję, że dostawa masy krówkowej (200 kg) przesunie się z 03.11 na 07.11 z powodu awarii linii. Przepraszam za utrudnienia.\n\nMarek Lewandowski", "inbox", True),
                (me, [M], 98, "Dzień dobry,\n\nprzyjąłem. Czy możliwa jest częściowa dostawa 80 kg do 04.11? Mamy pilne zamówienie.\n\nPozdrawiam\nJan Kowalski", "sentitems", True),
            ]),
            ("c5", "Mega promocje listopada!", [
                (N, [me], 12, "Sprawdź najnowsze promocje – do -50% na wybrane produkty. Oferta ważna do 10.11.", "inbox", True),
            ]),
        ]
        self.atts = {}
        for cid, subj, items in threads:
            for i, (frm, to, h, text, fold, read) in enumerate(items):
                mid = f"{cid}-{i}"
                prev = items[i - 1][3] if i else ""
                quote_html = (f"<hr><div style='color:#666'><b>Od:</b> {items[i - 1][0][0]}<br>" + text_to_html(prev) + "</div>") if i else ""
                m = {"id": mid, "conversationId": cid, "subject": ("RE: " if i else "") + subj,
                     "from": {"emailAddress": {"name": frm[0], "address": frm[1]}},
                     "toRecipients": [{"emailAddress": {"name": x[0], "address": x[1]}} for x in to], "ccRecipients": [],
                     "bccRecipients": [], "receivedDateTime": t(h), "sentDateTime": t(h), "isRead": read,
                     "hasAttachments": "załącznik" in text, "importance": "normal", "flag": {"flagStatus": "notFlagged"},
                     "bodyPreview": text[:200].replace("\n", " "), "isDraft": False, "parentFolderId": fold, "categories": [],
                     "body": {"contentType": "html", "content": "<html><body>" + text_to_html(text) + quote_html + "</body></html>"},
                     "uniqueBody": {"contentType": "html", "content": text_to_html(text)}, "attachments": []}
                if m["hasAttachments"]:
                    aid = "a-" + mid
                    m["attachments"] = [{"id": aid, "name": "projekt.pdf" if cid != "c1" else "logo_hotel.pdf",
                                         "contentType": "application/pdf", "size": 182_000, "inline": False}]
                    self.atts[aid] = b"%PDF-1.4\n% plik przykladowy\n"
                self.msgs[mid] = m

    def folders(self):
        return [{"id": k, "name": n, "path": n, "depth": 0, "wk": k if not k.startswith("f-") else "",
                 "unread": sum(1 for m in self.msgs.values() if m["parentFolderId"] == k and not m["isRead"]),
                 "total": sum(1 for m in self.msgs.values() if m["parentFolderId"] == k)} for k, n in self.f]

    def _list(self, m):
        return {k: v for k, v in m.items() if k not in ("body", "uniqueBody", "attachments", "bccRecipients")}

    def messages(self, folder, q="", nxt=""):
        ms = [m for m in self.msgs.values() if folder in ("all", "") or m["parentFolderId"] == folder or (q and folder == "all")]
        if q:
            ql = q.lower()
            ms = [m for m in self.msgs.values() if ql in (m["subject"] + m["bodyPreview"] + json.dumps(m["from"], ensure_ascii=False)).lower()]
        ms.sort(key=lambda m: m["receivedDateTime"], reverse=True)
        return {"items": [self._list(m) for m in ms], "next": ""}

    def thread(self, cid):
        return dedupe([copy.deepcopy(m) for m in self.msgs.values() if m["conversationId"] == cid], {k: k for k, _ in self.f})

    def my_addresses(self):
        return [MAIN]

    def message(self, mid):
        return copy.deepcopy(self.msgs[mid])

    def attachment(self, mid, aid):
        return "przyklad.pdf", "application/pdf", self.atts.get(aid, b"")

    def contact(self, email):
        return [self._list(m) for m in self.msgs.values()
                if email in [addr_of(m["from"])] + [addr_of(r) for r in m["toRecipients"]]]

    def action(self, ids, op, folder=""):
        if op not in ("read", "unread", "flag", "unflag", "complete", "move", "delete", "archive", "junk", "inbox"):
            raise GraphError(400, f"Nieznana operacja {op}")
        for mid in ids:
            m = self.msgs[mid]
            if op in ("read", "unread"):
                m["isRead"] = op == "read"
            elif op in ("flag", "unflag", "complete"):
                m["flag"] = {"flagStatus": {"flag": "flagged", "unflag": "notFlagged", "complete": "complete"}[op]}
            else:
                m["parentFolderId"] = folder if op == "move" else {"delete": "deleteditems", "archive": "archive",
                                                                   "junk": "junkemail", "inbox": "inbox"}[op]
        moving = op in ("move", "delete", "archive", "junk", "inbox")
        return {"done": len(ids), "moved": [{"old": i, "new": i} for i in ids] if moving else []}

    def send(self, p):
        did = p.get("draft_id") or "d-" + uuid.uuid4().hex[:8]
        src = self.msgs.get(p.get("mid") or "")
        rec = [{"emailAddress": {"name": x, "address": x}} for x in p.get("to") or []]
        prefix = {"reply": "RE: ", "replyAll": "RE: ", "forward": "PD: "}.get(p.get("mode"), "")
        subj = p.get("subject") or (prefix + re.sub(r"^(RE|PD|FW|Odp):\s*", "", src["subject"], flags=re.I) if src else "")
        m = {"id": did, "conversationId": (src or {}).get("conversationId") or self.msgs.get(did, {}).get("conversationId") or "c-" + did,
             "subject": subj, "from": {"emailAddress": {"name": "Jan Kowalski", "address": MAIN}},
             "toRecipients": rec, "ccRecipients": [{"emailAddress": {"name": x, "address": x}} for x in p.get("cc") or []],
             "bccRecipients": [], "receivedDateTime": now_iso(), "sentDateTime": now_iso(), "isRead": True,
             "hasAttachments": bool(p.get("attachments")), "importance": p.get("importance", "normal"),
             "flag": {"flagStatus": "notFlagged"}, "bodyPreview": html_to_text(p.get("html"))[:200], "isDraft": not p.get("send"),
             "parentFolderId": "sentitems" if p.get("send") else "drafts", "categories": [],
             "body": {"contentType": "html", "content": p.get("html", "")},
             "uniqueBody": {"contentType": "html", "content": p.get("html", "")},
             "attachments": [{"id": "a-" + uuid.uuid4().hex[:6], "name": a["name"], "contentType": a.get("contentType"),
                              "size": len(base64.b64decode(a["b64"])), "inline": False} for a in p.get("attachments") or []]}
        self.msgs[did] = m
        return did

    def discard_draft(self, did):
        self.action([did], "delete")


# --------------------------------------------------------------------------- asystent
QUESTION_RE = re.compile(r"(?:[^.!?\n]|(?<=\d)\.(?=\d)){8,}\?")  # kropka w dacie (31.10) nie kończy zdania
REQUEST_RE = re.compile(r"(?:^|(?<=[.!?\n]))\s*([^.!?\n]*(?:prosz[ęe] o|uprzejmie prosz|czekam na|potrzebujemy|prosimy o)"
                        r"(?:[^.!?\n]|(?<=\d)\.(?=\d))*[.!]?)", re.I)
DATA_RES = [
    ("kwota", re.compile(r"\b\d{1,3}(?:[ \xa0]?\d{3})*(?:[.,]\d{2})?\s?(?:zł|PLN|EUR|€)\b(?:\s(?:netto|brutto))?", re.I)),
    ("data", re.compile(r"\b(?:\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?|\d{1,2} (?:stycznia|lutego|marca|kwietnia|maja|czerwca|lipca|sierpnia|września|października|listopada|grudnia)(?: \d{4})?)\b", re.I)),
    ("telefon", re.compile(r"(?:\+48[ ]?)?\b\d{3}[ -]\d{3}[ -]\d{3}\b")),
    ("NIP", re.compile(r"\b\d{3}-\d{2}-\d{2}-\d{3}\b|\b\d{3}-\d{3}-\d{2}-\d{2}\b|\bNIP:?\s?\d{10}\b", re.I)),
    ("dokument", re.compile(r"\b(?:FV|FK|PF|ZAM|WZ|PRO)[/ -]?\d{2,4}[/ -]\d{1,4}(?:[/ -]\d{1,5})?\b", re.I)),
    ("ilość", re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:kg|szt\.?|sztuk|opak\.?|kartonów|palet)\b", re.I)),
    ("e-mail", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("link", re.compile(r"https?://[^\s<>\"]+")),
]

AI_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["streszczenie", "status", "priorytet", "pytania_otwarte", "ustalenia", "do_zrobienia", "terminy",
                 "wymaga_odpowiedzi", "odpowiedzi", "pewnosc", "powod_pewnosci"],
    "properties": {
        "streszczenie": {"type": "string"},
        "status": {"type": "string"},
        "priorytet": {"type": "string", "enum": ["wysoki", "średni", "niski"]},
        "pytania_otwarte": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                        "required": ["pytanie", "kto"],
                                                        "properties": {"pytanie": {"type": "string"}, "kto": {"type": "string"}}}},
        "ustalenia": {"type": "array", "items": {"type": "string"}},
        "do_zrobienia": {"type": "array", "items": {"type": "string"}},
        "terminy": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["co", "kiedy"],
                                                "properties": {"co": {"type": "string"}, "kiedy": {"type": "string"}}}},
        "wymaga_odpowiedzi": {"type": "boolean"},
        "odpowiedzi": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["etykieta", "tresc"],
                                                   "properties": {"etykieta": {"type": "string"}, "tresc": {"type": "string"}}}},
        "pewnosc": {"type": "integer"},
        "powod_pewnosci": {"type": "string"},
    },
}

AI_SYSTEM = """Jesteś asystentem poczty użytkownika (kim jest i czym się zajmuje – niżej).
Dostajesz CAŁY wątek e-mail w kolejności chronologicznej (KIERUNEK: „od nas” = wysłał użytkownik, „do nas” = przyszło).
Twoje zadanie: pomóc odpowiedzieć szybko i trafnie, z pełną znajomością wątku.

Zasady:
- Streszczenie: 2–4 zdania o całym wątku – o co chodzi, co już ustalono, na czym stanęło.
- status: jedno zdanie „kto na kogo czeka i od kiedy”.
- pytania_otwarte: tylko pytania/prośby, na które JESZCZE nikt nie odpowiedział w wątku (kto = kto pyta).
- ustalenia: konkretne fakty już ustalone (ceny, ilości, terminy, decyzje).
- do_zrobienia: konkretne zadania dla użytkownika (np. „wysłać korektę FV/…”, „potwierdzić termin z produkcją”).
- terminy: wszystkie daty/terminy, które mają znaczenie.
- odpowiedzi: jeśli trzeba odpisać – 1 do 3 gotowych, kompletnych maili (różne warianty decyzji, np. „✅ Zdążymy” / „❌ Nie zdążymy”).
  Pisz naturalnie po polsku, poprawny wołacz (Pani Anno, Panie Piotrze), odpowiedz na KAŻDE otwarte pytanie.
  W trwającej rozmowie krótko, bez formułek; przy pierwszym kontakcie pełniej. Rozmowa wewnętrzna (ta sama firma/domena) – swobodnie, na „Ty”.
  Nie wymyślaj cen, terminów ani zobowiązań, których nie ma w wątku lub bazie wiedzy – wtedy wstaw krótkie pole [[np. kwota netto]].
  Zakończ podpisem użytkownika podanym niżej (w rozmowie wewnętrznej wystarczy imię).
- wymaga_odpowiedzi=false dla newsletterów, powiadomień, samych podziękowań – wtedy odpowiedzi=[].
- pewnosc 0–100: szansa, że użytkownik wyśle odpowiedź bez zmian.
Odpowiadaj tylko po polsku."""

REWRITE_SYSTEM = """Poprawiasz treść maila, który pisze użytkownik. Zwróć WYŁĄCZNIE nową treść maila – bez komentarzy,
bez cudzysłowów, bez tematu. Zachowaj fakty, liczby, daty i pola [[...]]. Język polski, chyba że polecenie mówi inaczej."""


class Assistant:
    """AI przez Claude Code (claude -p) – zużycie liczone z planu Claude (Pro/Max), bez klucza API.
    Logowanie: token z `claude setup-token` (zmienna CLAUDE_CODE_OAUTH_TOKEN albo plik .auth/claude_token.txt)
    lub zwykłe zalogowanie Claude Code na tym komputerze."""

    def __init__(self, state):
        self.state, self.error, self.installing = state, "", False
        self.exe = find_claude()
        if not self.exe and CLOUD and sys.platform.startswith("linux"):
            # Heroku: Claude Code nie jest częścią aplikacji – pobieramy go w tle (ok. 190 MB, zwykle < 1 min)
            self.installing, self.error = True, "Instaluję Claude Code na serwerze – spróbuj za minutę."
            threading.Thread(target=self._install, daemon=True).start()
        elif not self.exe:
            self.error = "Nie znaleziono Claude Code (claude.exe) – asystent działa na regułach."

    def _install(self):
        try:
            self.exe = install_claude()
            self.error = ""
            print("AI: zainstalowano Claude Code:", self.exe, flush=True)
        except Exception as e:  # noqa: BLE001
            self.error = f"Nie udało się zainstalować Claude Code na serwerze: {e}"
            print("AI:", self.error, flush=True)
        finally:
            self.installing = False

    @property
    def available(self):
        return bool(self.exe) or self.installing

    @staticmethod
    def has_token():
        return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or (TOKEN_FILE.exists() and TOKEN_FILE.read_text().strip()))

    def _env(self):
        # bez zmiennych sesji Claude Code, w której program mógł zostać uruchomiony – liczy się tylko logowanie planu
        env = {k: v for k, v in os.environ.items()
               if not (k.startswith("CLAUDE") or k.startswith("ANTHROPIC") or k in ("AI_AGENT", "BAGGAGE"))
               or k == "CLAUDE_CODE_GIT_BASH_PATH"}
        tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or (TOKEN_FILE.read_text().strip() if TOKEN_FILE.exists() else "")
        tok = re.sub(r"\s+", "", tok)  # token skopiowany z zawiniętej linii terminala bywa rozdzielony spacją
        if tok:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = tok
        return env

    def _call(self, system, user, schema=None, effort="medium"):
        if not self.exe:
            raise RuntimeError(self.error or "Claude Code jest niedostępny.")
        cmd = [self.exe, "-p", "--model", AI_MODEL, "--effort", effort, "--output-format", "json", "--tools", "",
               "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
               "--system-prompt", system]
        if schema:
            cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
        AI_WORKDIR.mkdir(parents=True, exist_ok=True)
        try:
            r = subprocess.run(cmd, input=user.encode("utf-8"), capture_output=True, timeout=300, cwd=AI_WORKDIR,
                               env=self._env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError("Claude nie odpowiedział w 5 minut – spróbuj ponownie.") from None
        out = r.stdout.decode("utf-8", "replace").strip()
        try:
            d = json.loads(out[out.index("{"):])
        except ValueError:
            raise RuntimeError("Claude Code: " + (r.stderr.decode("utf-8", "replace") or out)[:400]) from None
        if d.get("is_error"):
            msg = str(d.get("result") or d.get("subtype") or "błąd")
            if re.search(r"authenticat|login|setup-token|401", msg, re.I):
                msg = ("Claude Code nie jest zalogowany. Uruchom w terminalu `claude setup-token`, a otrzymany token "
                       "wklej w Ustawieniach programu (⚙ → AI). Szczegóły: " + msg[:200])
                self.error = msg
            raise RuntimeError(msg)
        self.error = ""
        if schema:
            if isinstance(d.get("structured_output"), dict):
                return d["structured_output"]
            txt = str(d.get("result") or "")
            return json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
        return str(d.get("result") or "")

    # -- reguły (zawsze, bez AI)
    @staticmethod
    def heuristics(thread):
        last_out = max((i for i, m in enumerate(thread) if is_mine(m.get("from"))), default=-1)
        questions, found, seen = [], [], set()
        for i, m in enumerate(thread):
            text = html_to_text((m.get("uniqueBody") or m.get("body") or {}).get("content", ""))[:30000]
            text = re.sub(r"([^.!?\n]{300})", "\1\n", text)  # długie ciągi bez kropek spowalniały wyrażenia regularne
            frm = (m.get("from") or {}).get("emailAddress", {})
            if i > last_out and not is_mine(m.get("from")):
                for q in QUESTION_RE.findall(text) + REQUEST_RE.findall(text):
                    q = re.sub(r"\s+", " ", q).strip(" -–•>")
                    if len(q) > 12 and q.lower() not in seen:
                        seen.add(q.lower())
                        questions.append({"pytanie": q, "kto": frm.get("name") or frm.get("address", ""), "mid": m["id"]})
            for kind, rx in DATA_RES:
                for v in rx.findall(text):
                    v = v.strip()
                    key = (kind, v.lower())
                    if key not in seen and not (kind == "e-mail" and v.lower() in ALLOWED):
                        seen.add(key)
                        found.append({"typ": kind, "wartosc": v, "mid": m["id"]})
        return {"pytania": questions, "dane": found[:60]}

    @staticmethod
    def thread_text(thread, limit=150_000):
        parts = []
        for m in thread:
            frm = (m.get("from") or {}).get("emailAddress", {})
            out = is_mine(m.get("from"))
            body = html_to_text((m.get("uniqueBody") or m.get("body") or {}).get("content", ""))
            atts = ", ".join(a["name"] for a in m.get("attachments") or [] if not a.get("inline"))
            to = ", ".join(addr_of(r) for r in (m.get("toRecipients") or []) + (m.get("ccRecipients") or []))
            parts.append(f"--- {'OD NAS' if out else 'DO NAS'} | {m.get('sentDateTime') or m.get('receivedDateTime')} | "
                         f"od: {frm.get('name', '')} <{frm.get('address', '')}> | do: {to}"
                         f"{' | wersja robocza' if m.get('isDraft') else ''}\nTemat: {m.get('subject', '')}\n"
                         f"{'Załączniki: ' + atts + chr(10) if atts else ''}{body}")
        text = "\n\n".join(parts)
        if len(text) > limit:  # bardzo długie wątki: zachowaj początek i najnowsze wiadomości
            text = text[:limit // 4] + "\n\n[… środek wątku pominięty …]\n\n" + text[-limit * 3 // 4:]
        return text

    def _system(self):
        st = self.state.data["settings"]
        who = st.get("name") or USER_NAME or "(nie podano)"
        sys_txt = (AI_SYSTEM + f"\n\nUżytkownik: {who}." + (f" {AI_CONTEXT}" if AI_CONTEXT else "")
                   + f"\nPodpis użytkownika:\n{st['signature']}\nDzisiaj jest {datetime.now():%Y-%m-%d (%A)}.")
        return sys_txt

    def _kb(self):
        # baza wiedzy idzie w treści zapytania (stdin) – linia poleceń Windows ma limit ok. 32 tys. znaków
        if self.state.data["settings"].get("kb") and KB_FILE.exists():
            return "Baza wiedzy firmy (używaj, gdy pasuje do sprawy):\n" + KB_FILE.read_text(encoding="utf-8") + "\n\n"
        return ""

    def cached(self, cid, thread):
        if not thread:
            return None
        with self.state.lock:
            return self.state.data["ai"].get(f"{cid}|{thread[-1]['id']}|{len(thread)}")

    def analyze(self, cid, thread, force=False):
        key = cid + "|" + thread[-1]["id"] + "|" + str(len(thread))
        cached = self.cached(cid, thread)
        if cached and not force:
            return cached
        if not self.available:
            raise RuntimeError(self.error)
        user = self._kb() + "Wątek e-mail:\n\n" + self.thread_text(thread) + "\n\nPrzeanalizuj wątek i przygotuj odpowiedź."
        res = self._call(self._system(), user, AI_SCHEMA)
        if not isinstance(res, dict):
            raise RuntimeError("Nieprawidłowa odpowiedź asystenta – spróbuj ponownie.")
        try:  # wynik pochodzi z modelu czytającego obce maile – liczby muszą być liczbami
            res["pewnosc"] = max(0, min(100, int(res.get("pewnosc") or 0)))
        except (TypeError, ValueError):
            res["pewnosc"] = 0
        res["czas"] = now_iso()
        with self.state.lock:
            ai = self.state.data["ai"]
            for k in [k for k in ai if k.startswith(cid + "|")]:
                del ai[k]
            ai[key] = res
            self.state.save()
        return res

    def rewrite(self, text, instruction, thread=None):
        if not self.available:
            raise RuntimeError(self.error)
        ctx = ("Kontekst – wątek, na który odpowiadam:\n" + self.thread_text(thread, 60_000) + "\n\n") if thread else ""
        st = self.state.data["settings"]
        user = f"{ctx}Mój podpis:\n{st['signature']}\n\nPolecenie: {instruction}\n\nTreść maila do poprawienia:\n{text}"
        return self._call(REWRITE_SYSTEM, user, effort="low").strip()


# --------------------------------------------------------------------------- serwer HTTP
class App:
    def __init__(self, mock, port):
        self.mock, self.port = mock, port
        self.token = secrets.token_urlsafe(24)
        self.state = State(STATE_FILE.with_name("poczta_stan_mock.json") if mock else STATE_FILE)
        self.auth = None if mock else Auth()
        self.box = MockMailbox() if mock else LiveMailbox(self.auth)
        self.ai = Assistant(self.state)

    def status(self, has_session=True, base_url=""):
        auth = {"state": "ok", "user": {"mail": MAIN, "name": "Jan Kowalski"}, "allowed": " / ".join(ALLOWED)} if self.mock else self.auth.info()
        if CLOUD:
            auth["cloud"] = {"redirect_uri": base_url + "/", "configured": bool(CLIENT_SECRET and os.environ.get("MS_CLIENT_ID"))}
            if not has_session:  # niezalogowana przeglądarka widzi tylko ekran logowania
                auth.update(state="none", user=None)
                return {"mock": False, "auth": auth, "ai": {"available": False, "error": "", "model": AI_MODEL, "exe": ""},
                        "settings": {}, "ai_token": False, "me": MAIN, "mine": list(ALLOWED)}
        return {"mock": self.mock, "auth": auth, "ai": {"available": self.ai.available, "error": self.ai.error, "model": AI_MODEL, "exe": self.ai.exe or "", "installing": self.ai.installing},
                "settings": self.state.data["settings"], "ai_token": self.ai.has_token(),
                "me": ((auth.get("user") or {}).get("mail") or MAIN),
                "mine": self.box.my_addresses() if self.mock or self.auth.state == "ok" else list(ALLOWED)}


GET_ROUTES = {"/api/status", "/api/folders", "/api/messages", "/api/thread", "/api/attachment", "/api/contact"}
NO_SESSION_ROUTES = {"/api/status", "/api/login"}  # w chmurze: jedyne dostępne bez zalogowania
HEROKU_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.herokuapp\.com$")


def _sign(msg):
    return hmac.new(SESSION_SECRET, msg.encode(), hashlib.sha256).hexdigest()


def make_session(gen):
    body = f"{gen}.{int(time.time()) + SESSION_DAYS * 86400}"
    return f"{body}.{_sign(body)}"


def session_ok(val, gen):
    """Ciasteczko sesji (tryb chmury): podpisane HMAC, z terminem ważności i „generacją” – wylogowanie unieważnia wszystkie."""
    parts = (val or "").split(".")
    if len(parts) != 3 or not parts[1].isdigit():
        return False
    return (hmac.compare_digest(parts[2], _sign(f"{parts[0]}.{parts[1]}")) and parts[0] == str(gen)
            and int(parts[1]) > time.time())


def csrf_for(val):
    return _sign("csrf|" + val)[:40]


def make_handler(app):
    hosts = {f"127.0.0.1:{app.port}", f"localhost:{app.port}"}
    public_host = urlparse(PUBLIC_URL).netloc.lower()

    def host_ok(h):
        h = (h or "").lower()
        if not CLOUD:
            return h in hosts
        # Heroku kieruje do aplikacji tylko żądania z jej własną domeną
        return h == public_host if public_host else bool(HEROKU_HOST.match(h)) or h in hosts

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            if "/api/" in str(args[0] if args else ""):
                sys.stderr.write("%s %s\n" % (datetime.now().strftime("%H:%M:%S"), fmt % args))

        def send_json(self, obj, code=200):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}") if n else {}

        def base_url(self):
            return PUBLIC_URL or (f"https://{self.headers.get('Host')}" if CLOUD else f"http://localhost:{app.port}")

        def cookie(self):
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie") or "")
            except Exception:  # noqa: BLE001
                return ""
            return c["poczta_sess"].value if "poczta_sess" in c else ""

        def has_session(self):
            return not CLOUD or session_ok(self.cookie(), app.state.data.get("session_gen", 1))

        def page_token(self):
            # lokalnie: jeden losowy token; w chmurze: token CSRF związany z ciasteczkiem sesji (bez sesji – brak tokenu)
            if not CLOUD:
                return app.token
            return csrf_for(self.cookie()) if self.has_session() else ""

        def set_cookie_header(self, value, max_age):
            secure = "; Secure" if self.base_url().startswith("https://") else ""
            self.send_header("Set-Cookie", f"poczta_sess={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}")

        def guard(self, qs):
            if not host_ok(self.headers.get("Host")) or not self.path.startswith("/"):
                self.send_json({"error": "Nieprawidłowy host"}, 403)
                return False
            path = urlparse(self.path).path
            if not path.startswith("/api/"):
                return True
            if CLOUD and not self.has_session():
                if path in NO_SESSION_ROUTES:
                    return True
                self.send_json({"error": "Wymagane logowanie", "login": True}, 401)
                return False
            sent = (self.headers.get("X-Token") or (qs.get("t") or [""])[0]).encode("utf-8", "replace")
            if not secrets.compare_digest(sent, self.page_token().encode()):
                self.send_json({"error": "Brak tokenu sesji – odśwież stronę"}, 403)
                return False
            return True

        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if not self.guard(qs):
                return
            q = lambda k, d="": (qs.get(k) or [d])[0]  # noqa: E731
            if u.path == "/" and not app.mock and ("code" in qs or "error" in qs):
                # powrót ze strony logowania Microsoft (Auth.finish sprawdza, czy to nasze logowanie)
                ok = app.auth.finish({k: v[0] for k, v in qs.items()})
                self.send_response(302)
                self.send_header("Location", "/")
                if CLOUD and ok:  # ta przeglądarka przeszła logowanie właściwym kontem – dostaje sesję
                    self.set_cookie_header(make_session(app.state.data.get("session_gen", 1)), SESSION_DAYS * 86400)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if u.path in ("/", "/index.html"):
                html = (HERE / "app.html").read_text(encoding="utf-8").replace("__TOKEN__", self.page_token()).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(html)
                return
            self.route("GET", u.path, q, None)

        def do_HEAD(self):
            self.send_response(200 if urlparse(self.path).path in ("/", "/index.html") else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            u = urlparse(self.path)
            if not self.guard(parse_qs(u.query)):
                return
            try:
                b = self.body()
            except (ValueError, UnicodeDecodeError):
                return self.send_json({"error": "Nieprawidłowe dane"}, 400)
            self.route("POST", u.path, None, b if isinstance(b, dict) else {})

        def route(self, method, path, q, b):
            if method == "GET" and path not in GET_ROUTES:
                return self.send_json({"error": "Ta operacja wymaga POST"}, 405)
            try:
                if path == "/api/status":
                    return self.send_json(app.status(self.has_session(), self.base_url()))
                if path == "/api/login" and not app.mock:
                    if CLOUD and not PUBLIC_URL.startswith("http://localhost") and not (CLIENT_SECRET and os.environ.get("MS_CLIENT_ID")):
                        # aplikacja Microsoftu z trybu lokalnego wraca tylko na localhost – w chmurze dałaby błąd redirect_uri
                        return self.send_json({"error": "Brak MS_CLIENT_ID lub MS_CLIENT_SECRET w ustawieniach Heroku (Config Vars) – "
                                                        "bez własnej rejestracji w Azure logowanie z internetu nie zadziała."}, 400)
                    return self.send_json({"url": app.auth.start(self.base_url() + ("/" if CLOUD else ""))})
                if path == "/api/logout" and not app.mock:
                    app.auth.logout()
                    if CLOUD:  # unieważnia wszystkie ciasteczka sesji
                        with app.state.lock:
                            app.state.data["session_gen"] = app.state.data.get("session_gen", 1) + 1
                            app.state.save()
                    return self.send_json({"ok": True})
                if path == "/api/settings" and method == "POST":
                    app.state.data["settings"].update({k: v for k, v in b.items() if k in State.DEFAULT["settings"]})
                    app.state.save()
                    return self.send_json(app.state.data["settings"])
                if not app.mock and app.auth.state != "ok":
                    return self.send_json({"error": "Wymagane logowanie", "login": True}, 401)
                if path == "/api/folders":
                    return self.send_json(app.box.folders())
                if path == "/api/messages":
                    return self.send_json(app.box.messages(q("folder", "inbox"), q("q"), q("next")))
                if path == "/api/thread":
                    cid = q("cid")
                    msgs = app.box.thread(cid) if cid else [app.box.message(q("mid"))]
                    cid = cid or msgs[0].get("conversationId", "")
                    return self.send_json({"cid": cid, "messages": msgs, "heur": Assistant.heuristics(msgs),
                                           "notes": app.state.data["notes"].get(cid, ""),
                                           "tasks": app.state.data["tasks"].get(cid, {}),
                                           "ai": app.ai.cached(cid, msgs)})
                if path == "/api/attachment":
                    name, ctype, data = app.box.attachment(q("mid"), q("aid"))
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    disp = "inline" if q("view") and re.match(r"(image/|application/pdf|text/plain)", ctype) else "attachment"
                    self.send_header("Content-Disposition", f"{disp}; filename*=UTF-8''{quote(name)}")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if path == "/api/contact":
                    return self.send_json(app.box.contact(q("email").lower()))
                if path == "/api/action":
                    return self.send_json(app.box.action(b["ids"], b["op"], b.get("folder", "")))
                if path == "/api/send":
                    try:
                        did = app.box.send(b)
                    except GraphError as e:
                        if not e.draft_id:
                            raise
                        return self.send_json({"error": f"{e} (wiadomość zapisana jako wersja robocza)",
                                               "draft_id": e.draft_id}, 502)
                    out = {"id": did, "sent": bool(b.get("send"))}
                    if not b.get("send"):  # po zapisie edytor dostaje pełną treść wersji roboczej (z cytatem) i jej załączniki
                        out["draft"] = app.box.message(did)
                    return self.send_json(out)
                if path == "/api/discard":
                    app.box.discard_draft(b["id"])
                    return self.send_json({"ok": True})
                if path == "/api/notes":
                    cid = b["cid"]
                    if "notes" in b:
                        app.state.data["notes"][cid] = b["notes"]
                    if "tasks" in b:
                        app.state.data["tasks"][cid] = b["tasks"]
                    app.state.save()
                    return self.send_json({"ok": True})
                if path == "/api/ai/token":
                    tok = re.sub(r"\s+", "", b.get("token") or "")
                    if tok:
                        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
                        TOKEN_FILE.write_text(tok, encoding="utf-8")
                    else:
                        TOKEN_FILE.unlink(missing_ok=True)
                    return self.send_json({"ok": True, "ai_token": app.ai.has_token()})
                if path == "/api/ai/test":
                    return self.send_json({"text": app.ai._call("Odpowiadasz krótko po polsku.", "Napisz: działa", effort="low")})
                if path == "/api/ai/analyze":
                    thread = app.box.thread(b["cid"])
                    return self.send_json(app.ai.analyze(b["cid"], thread, b.get("force", False)))
                if path == "/api/ai/rewrite":
                    thread = app.box.thread(b["cid"]) if b.get("cid") else None
                    return self.send_json({"text": app.ai.rewrite(b["text"], b["instruction"], thread)})
                return self.send_json({"error": "Nie znaleziono"}, 404)
            except GraphError as e:
                if e.status == 401 and not app.mock:
                    app.auth.state = "none"
                return self.send_json({"error": str(e), "login": e.status == 401}, e.status if e.status < 600 else 500)
            except PermissionError as e:
                return self.send_json({"error": str(e)}, 403)
            except Exception as e:  # noqa: BLE001
                return self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="dane przykładowe, bez połączenia z Microsoft")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8780)))
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    app = App(args.mock, args.port)
    bind = "0.0.0.0" if CLOUD else "127.0.0.1"  # w chmurze ruch przychodzi przez router Heroku
    srv = ThreadingHTTPServer((bind, args.port), make_handler(app))
    where = PUBLIC_URL or (f"https://<aplikacja>.herokuapp.com (port {args.port})" if CLOUD else f"http://127.0.0.1:{args.port}")
    print(f"Poczta ({'DANE PRZYKŁADOWE' if args.mock else ' / '.join(ALLOWED)}) – {where}", flush=True)
    print("AI:", "włączone (" + AI_MODEL + ")" if app.ai.available else app.ai.error, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
