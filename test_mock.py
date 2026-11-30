"""
Test automatyczny API programu na danych przykładowych (bez Microsoft i bez AI).

  python poczta/serwer.py --mock --port 8781      # w osobnym oknie
  python poczta/test_mock.py [port]
"""
import base64
import re
import sys

import requests

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8781
BASE = f"http://127.0.0.1:{PORT}"
results = []


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("OK   " if cond else "BŁĄD ") + name + (f"  [{info}]" if info and not cond else ""))


def main():
    page = requests.get(BASE + "/").text
    token = re.search(r"const TOKEN='([^']+)'", page).group(1)
    H = {"X-Token": token}
    get = lambda p, **kw: requests.get(BASE + p, headers=H, **kw)  # noqa: E731
    post = lambda p, j: requests.post(BASE + p, headers=H, json=j)  # noqa: E731

    # zabezpieczenia
    check("API bez tokenu odrzucone", requests.get(BASE + "/api/folders").status_code == 403)
    check("zły token odrzucony", requests.get(BASE + "/api/folders", headers={"X-Token": "x"}).status_code == 403)
    check("obcy nagłówek Host odrzucony",
          requests.get(BASE + "/api/folders", headers={**H, "Host": "evil.example:8781"}).status_code == 403)

    check("operacje zmieniające tylko przez POST", get("/api/logout").status_code == 405 and get("/api/send").status_code == 405)
    check("zepsuty JSON → 400, nie zerwane połączenie",
          requests.post(BASE + "/api/action", headers={**H, "Content-Type": "application/json"}, data=b"{zly").status_code == 400)
    check("token z polskimi znakami nie wywraca serwera",
          requests.get(BASE + "/api/folders", headers={"X-Token": "zażółć".encode("utf-8")}).status_code == 403)

    st = get("/api/status").json()
    check("status: tryb przykładowy i zalogowany", st["mock"] and st["auth"]["state"] == "ok")

    folders = get("/api/folders").json()
    fid = {f["wk"] or f["name"]: f["id"] for f in folders}
    check("foldery: są Odebrane, Wysłane, Śmieci, Usunięte",
          all(k in fid for k in ("inbox", "sentitems", "junkemail", "deleteditems")))

    inbox = get("/api/messages", params={"folder": fid["inbox"]}).json()["items"]
    check("lista Odebranych niepusta", len(inbox) >= 5, len(inbox))
    check("lista posortowana od najnowszej", [m["receivedDateTime"] for m in inbox] == sorted([m["receivedDateTime"] for m in inbox], reverse=True))

    # pełny wątek z wysłanymi
    t = get("/api/thread", params={"cid": "c1"}).json()
    check("wątek c1 ma 4 wiadomości (z Twoją wysłaną)", len(t["messages"]) == 4, len(t["messages"]))
    check("wątek chronologicznie", [m["sentDateTime"] for m in t["messages"]] == sorted(m["sentDateTime"] for m in t["messages"]))
    check("wątek: wiadomości z różnych folderów", {m["parentFolderId"] for m in t["messages"]} >= {"inbox", "sentitems"})
    qs = [q["pytanie"] for q in t["heur"]["pytania"]]
    check("asystent: wykryte pytanie z datą 31.10", any("31.10" in q for q in qs), qs)
    check("asystent: wykryte dane (kwota, telefon)",
          {"kwota", "telefon"} <= {d["typ"] for d in t["heur"]["dane"]})

    # załącznik
    m_att = next(m for m in t["messages"] if m["attachments"])
    a = m_att["attachments"][0]
    r = requests.get(BASE + "/api/attachment", params={"mid": m_att["id"], "aid": a["id"], "t": token})
    check("pobranie załącznika", r.status_code == 200 and r.content.startswith(b"%PDF"))

    # wyszukiwanie i historia kontaktu
    s = get("/api/messages", params={"folder": "all", "q": "lewandowski"}).json()["items"]
    check("wyszukiwanie", len(s) >= 1 and all("Dostawa" in m["subject"] for m in s), [m["subject"] for m in s])
    c = get("/api/contact", params={"email": "anna.nowak@hotel-baltyk.pl"}).json()
    check("historia kontaktu", len(c) >= 3, len(c))

    # akcje
    mid = inbox[0]["id"]
    for op, field, val in (("unread", "isRead", False), ("read", "isRead", True)):
        post("/api/action", {"ids": [mid], "op": op})
        m = next(x for x in get("/api/messages", params={"folder": fid["inbox"]}).json()["items"] if x["id"] == mid)
        check(f"akcja {op}", m[field] == val)
    post("/api/action", {"ids": [mid], "op": "flag"})
    m = next(x for x in get("/api/messages", params={"folder": fid["inbox"]}).json()["items"] if x["id"] == mid)
    check("akcja flaga", m["flag"]["flagStatus"] == "flagged")
    r = post("/api/action", {"ids": [mid], "op": "junk"}).json()
    check("przeniesienie zwraca nowe id (do „Cofnij”)", r.get("moved") and r["moved"][0]["old"] == mid)
    junk = get("/api/messages", params={"folder": fid["junkemail"]}).json()["items"]
    check("przeniesienie do Śmieci", any(x["id"] == mid for x in junk))
    post("/api/action", {"ids": [mid], "op": "inbox"})
    check("przywrócenie ze Śmieci", any(x["id"] == mid for x in get("/api/messages", params={"folder": fid["inbox"]}).json()["items"]))
    post("/api/action", {"ids": [mid], "op": "delete"})
    check("usunięcie = przeniesienie do Usuniętych",
          any(x["id"] == mid for x in get("/api/messages", params={"folder": fid["deleteditems"]}).json()["items"]))
    post("/api/action", {"ids": [mid], "op": "inbox"})
    check("przywrócenie z Usuniętych", any(x["id"] == mid for x in get("/api/messages", params={"folder": fid["inbox"]}).json()["items"]))
    r = post("/api/action", {"ids": [mid], "op": "zniszcz"})
    check("nieznana operacja → błąd, nie awaria", r.status_code >= 400)

    # wysyłka: odpowiedź z załącznikiem
    att = {"name": "test.txt", "contentType": "text/plain", "b64": base64.b64encode(b"hello").decode()}
    r = post("/api/send", {"mode": "reply", "mid": "c1-3", "to": ["anna.nowak@hotel-baltyk.pl"], "subject": "RE: test",
                           "html": "<p>Odpowiedź</p>", "attachments": [att], "send": True}).json()
    t2 = get("/api/thread", params={"cid": "c1"}).json()["messages"]
    check("odpowiedź trafia do wątku", len(t2) == 5 and t2[-1]["id"] == r["id"] and t2[-1]["parentFolderId"] == "sentitems")
    check("odpowiedź ma załącznik", t2[-1]["attachments"] and t2[-1]["attachments"][0]["name"] == "test.txt")

    # wersja robocza: zapis → edycja → wysłanie
    d = post("/api/send", {"mode": "new", "to": ["x@example.com"], "subject": "Szkic", "html": "<p>1</p>", "send": False}).json()
    check("zapis zwraca pełną wersję roboczą dla edytora", (d.get("draft") or {}).get("body", {}).get("content") == "<p>1</p>")
    drafts = get("/api/messages", params={"folder": fid["drafts"]}).json()["items"]
    check("zapis wersji roboczej", any(x["id"] == d["id"] and x["isDraft"] for x in drafts))
    post("/api/send", {"mode": "draft", "draft_id": d["id"], "to": ["x@example.com"], "subject": "Szkic 2", "html": "<p>2</p>", "send": True})
    sent = get("/api/messages", params={"folder": fid["sentitems"]}).json()["items"]
    check("wysłanie wersji roboczej", any(x["id"] == d["id"] and x["subject"] == "Szkic 2" for x in sent))
    d2 = post("/api/send", {"mode": "new", "to": [], "subject": "Do odrzucenia", "html": "", "send": False}).json()
    post("/api/discard", {"id": d2["id"]})
    check("odrzucenie wersji roboczej", not any(x["id"] == d2["id"] for x in get("/api/messages", params={"folder": fid["drafts"]}).json()["items"]))

    # notatki, zadania, ustawienia
    post("/api/notes", {"cid": "c2", "notes": "test notatki", "tasks": {"_own": [{"t": "zadzwonić", "done": False}]}})
    t3 = get("/api/thread", params={"cid": "c2"}).json()
    check("notatki i zadania zapisują się", t3["notes"] == "test notatki" and t3["tasks"]["_own"][0]["t"] == "zadzwonić")
    s0 = get("/api/status").json()["settings"]
    post("/api/settings", {"undo_seconds": 7, "nieznane": 1})
    s1 = get("/api/status").json()["settings"]
    check("ustawienia zapisują się (i ignorują nieznane pola)", s1["undo_seconds"] == 7 and "nieznane" not in s1)
    post("/api/settings", {"undo_seconds": s0["undo_seconds"]})

    # ochrona adresów Graph (bez sieci)
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
    import serwer
    blocked = 0
    for bad_url in ("/me/../users/x", "/Me/../Users/x", "/me/messages/%2e%2e/%2e%2e/users/a", "https://evil.example/v1.0/me/",
                    "/users/x/messages", "/me/messages/" + serwer.Q("../../users/a")):
        try:
            serwer.Graph._url(bad_url)
        except PermissionError:
            blocked += 1
    check("Graph: tylko /me (próby obejścia zablokowane)", blocked == 6, blocked)
    check("Graph: zakodowane id nie wychodzi poza /me", serwer.Q("../../users/a") == "..%2F..%2Fusers%2Fa")

    bad = sum(1 for _, ok in results if not ok)
    print(f"\n{len(results) - bad}/{len(results)} testów OK")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
