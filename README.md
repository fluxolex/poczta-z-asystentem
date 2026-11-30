# Poczta z asystentem

[![Deploy to Heroku](https://www.herokucdn.com/deploy/button.svg)](https://www.heroku.com/deploy?template=https://github.com/fluxolex/poczta-z-asystentem)

Program pocztowy w przeglądarce wzorowany na Outlooku, połączony z prawdziwą skrzynką przez Microsoft Graph.
**Działa wyłącznie na jednym prywatnym koncie Microsoft – jego adresy (główny i aliasy) podajesz w `POCZTA_ALLOWED`.** Logowanie prywatnym kontem nie wymaga zgody administratora firmy. Po zalogowaniu innym kontem program je od razu wylogowuje.

## Heroku (w internecie, jednym kliknięciem)

**Sposób 1 – przycisk Heroku:**

[![Deploy to Heroku](https://www.herokucdn.com/deploy/button.svg)](https://www.heroku.com/deploy?template=https://github.com/fluxolex/poczta-z-asystentem)

Heroku odczyta `app.json`, założy aplikację, doda buildpacki (Node dla Claude Code, Python dla serwera) i wygeneruje klucz sesji.
W formularzu wpisz `POCZTA_ALLOWED` (adresy swojego konta Microsoft), resztę można uzupełnić później.

**Sposób 2 – z tego komputera:** zainstaluj [Heroku CLI](https://devcenter.heroku.com/articles/heroku-cli) i kliknij dwa razy `wdroz_heroku.bat`
(albo `.\wdroz_heroku.ps1 nazwa-aplikacji`). Skrypt zakłada aplikację, ustawia konfigurację, wysyła kod i otwiera stronę.
Ten sam skrypt z nazwą istniejącej aplikacji wysyła nową wersję.

**Po pierwszym wdrożeniu (jednorazowo):**
1. Otwórz aplikację – strona logowania pokaże dokładny adres przekierowania.
2. portal.azure.com → *Microsoft Entra ID → Rejestracje aplikacji → Nowa rejestracja*: *Tylko osobiste konta Microsoft*,
   platforma *Sieć Web*, adres przekierowania z kroku 1. Potem *Certyfikaty i wpisy tajne → Nowy wpis tajny*.
3. W Heroku *Settings → Config Vars*: `MS_CLIENT_ID` (identyfikator aplikacji) i `MS_CLIENT_SECRET` (wartość wpisu tajnego).
4. AI: `CLAUDE_CODE_OAUTH_TOKEN` = token z `claude setup-token` (Haiku 5.5 z planu Claude).

Lokalna aplikacja Microsoftu („Graph Command Line Tools”) wraca tylko na `http://localhost`, dlatego w internecie potrzebna jest własna rejestracja.

**W chmurze program:**
- wpuszcza tylko przeglądarkę, która przeszła logowanie Microsoft kontem z `POCZTA_ALLOWED` (podpisane ciasteczko sesji na 30 dni,
  token CSRF w każdym żądaniu, „Wyloguj” unieważnia wszystkie sesje),
- słucha na `$PORT` za routerem Heroku i przyjmuje tylko własną domenę `*.herokuapp.com` (albo `POCZTA_PUBLIC_URL`).

**Warto wiedzieć:**
- Dysk Heroku jest tymczasowy: po restarcie aplikacji (co najmniej raz na dobę) trzeba zalogować się ponownie,
  a notatki, zadania i zapamiętane analizy AI znikają.
- Koszt: dyno *Basic* (ok. 7 USD/mies.). Dyno *Eco* usypia się po 30 min bezczynności, co oznacza częstsze logowanie.
- Zmienne: `POCZTA_ALLOWED`, `POCZTA_SECRET`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `CLAUDE_CODE_OAUTH_TOKEN`, `POCZTA_AI_MODEL`,
  opcjonalnie `POCZTA_PUBLIC_URL` (własna domena) i `POCZTA_KB_FILE` (baza wiedzy).

## Uruchomienie lokalne
Na nowym komputerze najpierw (Python 3.11+ i katalog `.venv` w głównym folderze projektu):

```
python -m venv .venv
.venv\Scripts\pip install -r poczta\requirements.txt
```

Scenariusze testów i test automatyczny: [TESTY.md](TESTY.md).

Dwuklik w `uruchom.bat` albo:

```
.venv\Scripts\python.exe poczta\serwer.py
```

Następnie otwórz http://localhost:8780 (najlepiej w zwykłym Chrome/Edge), kliknij **Zaloguj się** i zaloguj się w przeglądarce (konto założone przez Google przekieruje do Google) kontem z `POCZTA_ALLOWED`.

Lokalnie ustawienia czyta z pliku `lokalne.env` obok `serwer.py` (nie trafia do repozytorium):

```
POCZTA_ALLOWED=ja@outlook.com,ja@gmail.com
POCZTA_USER_NAME=Imię Nazwisko
POCZTA_AI_CONTEXT=Czym się zajmuję (opcjonalnie)
```
Logowanie zapamiętuje się w `.auth/poczta_osobiste.token_cache.json`.

Wersja testowa na danych przykładowych (nic nie łączy się z Microsoft): `python poczta\serwer.py --mock --port 8781`.

## Co potrafi
**Jak Outlook:** foldery z licznikami nieprzeczytanych, lista pogrupowana po dniach i po konwersacjach, filtry (nieprzeczytane, z flagą, do mnie, z załącznikami, czekają na odpowiedź), wyszukiwanie w całej skrzynce,
wstążka: Nowa wiadomość, Usuń, Archiwizuj, Wiadomość-śmieć, Przenieś do, Odpowiedz, Odpowiedz wszystkim, Przekaż dalej, Przeczytane/nieprzeczytane, Flaga, Odśwież.
Menu pod prawym przyciskiem, przeciąganie wiadomości na folder, zaznaczanie wielu wiadomości, skróty klawiszowe (Ctrl+N, Ctrl+R, Ctrl+Shift+R, Ctrl+F, Ctrl+Q/U, Delete, Insert, E, strzałki, Ctrl+Enter), tryb ciemny.

**Cały wątek:** wszystkie wiadomości rozmowy z każdego folderu, także Twoje wysłane i wersje robocze, w kolejności od najstarszej (lub odwrotnie).
Nieprzeczytane i najnowsza są rozwinięte, cytaty są ukryte z możliwością pokazania, załączniki do pobrania, obrazy z internetu blokowane do kliknięcia (prywatność).

**Pisanie:** odpowiedź pod wątkiem, edytor z formatowaniem, adresaci Do/DW/UDW z podpowiedziami, załączniki (także duże, ponad 3 MB), ważność, podpis,
zapis wersji roboczej i jej późniejsza edycja, „Cofnij wysyłanie” (domyślnie 5 s). Ostrzega przed wysłaniem bez adresata, bez tematu, z niewypełnionym polem [[…]]
albo gdy w treści jest mowa o załączniku, a nic nie dołączono.

**Panel Asystent (prawa strona):**
- stan rozmowy: kto na kogo czeka i od kiedy (z ostrzeżeniem po 24 h i wykryciem ponagleń),
- pytania i prośby, na które jeszcze nie odpowiedziałeś,
- oś wątku: klik przenosi do wiadomości,
- dane z wątku do skopiowania jednym kliknięciem: kwoty, daty, ilości, telefony, NIP, numery faktur i zamówień,
- wszystkie załączniki z całego wątku w jednym miejscu,
- historia kontaktu: inne wątki z tą osobą,
- lista zadań i notatki do wątku (zapisują się w `data/poczta_stan.json`),
- **z AI** (wymaga `ANTHROPIC_API_KEY`): streszczenie całego wątku, otwarte pytania, ustalenia i terminy, zadania, 1–3 gotowe odpowiedzi w wariantach
  (np. „✅ Zdążymy” / „❌ Nie zdążymy”) z oceną pewności, a w edytorze: Popraw, Skróć, Formalniej, Swobodniej, EN, DE i własne polecenie.

## AI (Claude Haiku 5.5 z Twojego planu Claude)
Program korzysta z Claude Code zainstalowanego z aplikacją Claude (`claude -p`), więc zużycie liczy się w limitach planu Pro/Max, bez klucza API.
Jednorazowo: w terminalu uruchom `claude setup-token` (pełna ścieżka do claude.exe jest w ⚙ Ustawienia → AI), zaloguj się kontem Claude,
skopiuj token `sk-ant-oat…` i wklej go w Ustawieniach → **Zapisz token** → **Testuj połączenie**. Token zapisuje się w `.auth/claude_token.txt`.

Model zmienisz zmienną `POCZTA_AI_MODEL` (domyślnie `claude-haiku-5-5`). Asystent czyta cały wątek i bazę wiedzy `demo/baza_wiedzy.md` (można wyłączyć w Ustawieniach).
Wyniki analizy są zapamiętywane i liczone ponownie dopiero, gdy w wątku pojawi się nowa wiadomość. Bez AI działa wszystko poza streszczeniem i propozycjami odpowiedzi.

## Wiadomości-śmieci i Elementy usunięte
W tych folderach wstążka i menu kontekstowe mają **„To nie jest śmieć” / „Przywróć”** (przeniesienie do Skrzynki odbiorczej).
Gdy część wątku leży w Śmieciach lub Usuniętych, nad wątkiem pojawia się pasek z przyciskiem przywracania.
Ta sama wiadomość zapisana w kilku folderach (np. mail do samego siebie) jest w wątku pokazana raz, z etykietą „kopia: …”.

## Bezpieczeństwo
- Wszystkie wywołania Graph idą tylko na `/me/...`; adresy `/users/...` i skrzynki współdzielone są zablokowane w kodzie.
- Serwer słucha tylko na 127.0.0.1, sprawdza nagłówek Host i wymaga losowego tokenu sesji przy każdym żądaniu.
- Treść maili wyświetla się w odizolowanej ramce bez skryptów.
- „Usuń” przenosi do Elementów usuniętych. Program nie ma trwałego usuwania.
- Uprawnienia: Mail.ReadWrite, Mail.Send, User.Read.
