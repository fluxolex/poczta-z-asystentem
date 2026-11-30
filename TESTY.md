# Scenariusze testów – Poczta z asystentem

Uruchomienie: `poczta\uruchom.bat` → http://localhost:8780 (prawdziwa skrzynka z `POCZTA_ALLOWED`).
Bezpieczna piaskownica: `.venv\Scripts\python.exe poczta\serwer.py --mock --port 8781` → http://localhost:8781 (dane przykładowe, nic nie wychodzi na zewnątrz).
Test automatyczny API (na piaskownicy): `.venv\Scripts\python.exe poczta\test_mock.py 8781` – oczekiwane `37/37 testów OK`.

Przy każdym błędzie zapisz: co kliknięto, czego się spodziewano, co się stało, zrzut ekranu i godzinę (log serwera jest w oknie uruchom.bat).

## 1. Logowanie
- [ ] Pierwsze uruchomienie → „Zaloguj się” → logowanie Google → powrót do programu ze skrzynką.
- [ ] Ponowne uruchomienie programu nie wymaga logowania.
- [ ] Logowanie innym kontem Microsoft → komunikat „program działa tylko dla …”, brak dostępu.
- [ ] ⚙ → Wyloguj → ekran logowania.

## 2. Czytanie
- [ ] Foldery z licznikami nieprzeczytanych; przełączanie folderów.
- [ ] Lista: grupy dat (Dzisiaj, Wczoraj…), konwersacje z licznikiem, ikony 📎 ⚑ !.
- [ ] Filtry: Nieprzeczytane, Z flagą, Do mnie, Z załącznikami, Czekają na odpowiedź.
- [ ] Wątek pokazuje WSZYSTKIE wiadomości (także Twoje wysłane), każdą tylko raz; kopia w innym folderze ma etykietę „kopia: …”.
- [ ] Zwijanie/rozwijanie wiadomości, „Pokaż cytowany tekst”, „Od najstarszej / Najnowsze na górze”.
- [ ] Mail z obrazkami z internetu → pasek „Zablokowano obrazy” → „Pokaż obrazy”.
- [ ] Załączniki: pobieranie z wiadomości i z panelu Asystent.
- [ ] Otwarcie nieprzeczytanego wątku oznacza go jako przeczytany (także w Outlooku/na outlook.com).
- [ ] Wyszukiwanie (Enter), Esc czyści wyszukiwanie.

## 3. Porządkowanie
- [ ] Usuń (wstążka, Delete, ikona po najechaniu) → wiadomość w Elementach usuniętych; „Cofnij” w komunikacie.
- [ ] Archiwizuj (E), Przenieś do ▾, przeciągnięcie na folder, menu pod prawym przyciskiem.
- [ ] Wiadomość-śmieć → w folderze Śmieci przycisk „To nie jest śmieć” przywraca do Odebranych.
- [ ] Elementy usunięte → „Przywróć”; pasek „… leży w Elementy usunięte” nad wątkiem.
- [ ] Przeczytane/nieprzeczytane (Ctrl+Q / Ctrl+U), flaga (Insert), zaznaczanie wielu (checkbox, Ctrl+klik).

## 4. Pisanie i wysyłanie (najlepiej do własnego adresu)
- [ ] Nowa wiadomość (Ctrl+N): Do/DW/UDW, podpowiedzi adresów, nieprawidłowy adres na czerwono.
- [ ] Odpowiedz / Odpowiedz wszystkim / Przekaż dalej: poprawni adresaci, temat RE:/PD:, cytat oryginału dołączony.
- [ ] Formatowanie (B/I/U, listy, link), podpis, ważność „!”.
- [ ] Załącznik mały (<3 MB) i duży (np. 10 MB); przeciągnięcie pliku do edytora.
- [ ] „Cofnij” w ciągu 5 s → wiadomość nie wychodzi, edytor wraca.
- [ ] Ostrzeżenia: brak adresata, brak tematu, „w załączniku” bez pliku, niewypełnione pole [[…]].
- [ ] Zapisz wersję roboczą → otwarcie z folderu Wersje robocze → edycja → wysłanie.
- [ ] Odrzuć wersję roboczą → trafia do Elementów usuniętych.
- [ ] Ctrl+Enter wysyła; zamknięcie karty z niezapisanym tekstem pyta o potwierdzenie.

## 5. Asystent
- [ ] Stan rozmowy („czeka na Twoją odpowiedź od …”, ponaglenia), pytania bez odpowiedzi, oś wątku (klik przewija).
- [ ] Dane z wątku (kwoty, daty, telefony, NIP, numery faktur) – klik kopiuje.
- [ ] Historia kontaktu: inne wątki z tą osobą otwierają się.
- [ ] Zadania (+ dodaj, odhaczanie) i notatki zostają po odświeżeniu strony.
- [ ] AI (Claude Haiku 5.5): „Przeanalizuj wątek” → streszczenie, pytania, ustalenia, terminy, warianty odpowiedzi; „Użyj w odpowiedzi”.
- [ ] AI w edytorze: Popraw, Skróć, Formalniej, Swobodniej, EN, DE, własne polecenie, „↺ Cofnij”.
- [ ] Bez tokenu/po wylogowaniu Claude: czytelny komunikat zamiast awarii, reszta programu działa.

## 6. Inne
- [ ] Tryb ciemny (◐), panel Asystent ukrywany przyciskiem ✨.
- [ ] Wąskie okno (<1000 px): foldery, lista i treść jedna pod drugą.
- [ ] Nowa wiadomość przychodząca pojawia się sama w ciągu ~2 min (komunikat „📨 Nowe wiadomości”).

## Co sprawdzono przed oddaniem (30.11.2026)
- Test automatyczny API na danych przykładowych: 37/37 (logowanie tokenem sesji, Host, POST-only, foldery, wątki, wyszukiwanie, akcje + „Cofnij”, wysyłka, wersje robocze, notatki, ochrona adresów Graph).
- Interfejs na danych przykładowych: odpowiedź → zapis → wysłanie, awaria wysyłki (wiadomość wraca do edytora), „Cofnij” po usunięciu, blokada złośliwego HTML w wersji roboczej, wąskie okno.
- Prawdziwa skrzynka (tylko odczyt): logowanie, foldery, wątki bez duplikatów, wyszukiwanie, historia kontaktu, rozpoznawanie własnych adresów, analiza AI (Haiku 5.5).
- **Nie sprawdzono jeszcze na prawdziwej skrzynce:** wysyłania, przenoszenia/usuwania i przywracania (zmieniają skrzynkę) – to pierwsze punkty dla testerów (sekcje 3 i 4).

## Znane ograniczenia
- Program działa tylko na tym komputerze i tylko dla konta z `POCZTA_ALLOWED`. Inni testerzy mogą sprawdzać interfejs na piaskownicy `--mock`.
- Brak kalendarza, kontaktów, reguł poczty i trwałego usuwania (celowo).
- Folder Elementy usunięte pokazuje w liczniku ok. 980 elementów, ale Microsoft zwraca z niego tylko wiadomości e-mail – pozostałe to najpewniej inne typy elementów.
- AI zużywa limity planu Claude; analiza jednego wątku trwa zwykle 5–15 s.
