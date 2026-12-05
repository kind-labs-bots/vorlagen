# Rückweg 1.8.3 (liegt dauerhaft in /workspace/kindlabs/<bot-id>/update-1.8.3/SICHERUNG/, gepinnt per sha256 in deiner STATE.txt)
S = der Ordner dieser Datei (…/update-1.8.3/SICHERUNG), D = der Elternordner von S (…/update-1.8.3), außer der Auftrag nennt ausdrücklich einen anderen Ordner D. Die Reihenfolge ist Pflicht. Bei jedem Fehler: stoppen, den Grund nach D/STOPP.txt schreiben, melden, nichts weiter tun.
0. Prüfe den Hash dieser Datei, bevor du irgendetwas änderst: sha256sum S/RUECKWEG-ANLEITUNG.md. Lies in der Datei aus S/STATEPFAD.txt die Zeile, die mit "rueckweg:" beginnt; der zweite Wert nach dem Pfad ist der Soll-Hash. Schreibe Ist-Hash, Soll-Hash und GLEICH oder UNGLEICH nach D/ZURUECK-ANLEITUNG-HASH.txt. Bei UNGLEICH oder fehlender Zeile: STOPP, nichts ändern.
1. Lies S/PROFILPFAD.txt und S/STATEPFAD.txt. Ist S/beschreibung-alt.txt nicht lesbar oder leer: STOPP.
2. Profil zuerst: UpdateProfile, description als reiner Dateipfad-Wert "$file:<S>/beschreibung-alt.txt". Antwort wörtlich nach D/ZURUECK-PROFIL.txt. Scheitert der Aufruf: STOPP, nichts löschen.
3. Vergleiche byte-genau per Shell: python3 -c "import json,sys; a=json.load(open(sys.argv[1],encoding='utf-8'))['description']; b=open(sys.argv[2],encoding='utf-8',newline='').read(); print('GLEICH' if a==b else 'UNGLEICH')" <Inhalt von S/PROFILPFAD.txt> S/beschreibung-alt.txt  Ausgabe nach D/ZURUECK-PROFIL-CHECK.txt.
   UNGLEICH: LÖSCHE NICHTS und ändere nichts weiter. Sage mir, dass das Profil vielleicht erst im nächsten Zug sichtbar ist und ich genau "Rückweg weiter." schreiben soll (nicht "Weiter"). Auf "Rückweg weiter." wiederholst du nur Schritt 3 (Ausgabe nach D/ZURUECK-PROFIL-CHECK-2.txt); bei GLEICH weiter mit Schritt 4, bei UNGLEICH melden und aufhören. Ein bloßes "Weiter" setzt den Rückweg nicht fort.
4. Routinen und Erinnerungen: setze sie auf den Stand aus S/routine-alt.txt und S/erinnerung-alt.txt zurück (alte Namen unverändert). Das gilt auch, wenn du im Vorwärtsweg die Namen noch nicht angepasst hast: maßgebend ist der Stand in den Sicherungsdateien, und es ändert sich dann nichts.
5. STATE und Basis-Datei: kopiere S/STATE-alt.txt auf den Pfad aus S/STATEPFAD.txt. Dann die Basis-Datei BESCHREIBUNG-BASIS.txt (liegt im Ordner der STATE.txt). BOTID ist der Ordnername vor profile.json in S/PROFILPFAD.txt, U ist der Elternordner von S (…/update-1.8.3). Führe aus: echo "a0dba241ff6f3ed2bc4a999fb1aac0919674512c0aa54b2dcc3333c3871c579e  U/umstieg.py" | sha256sum -c -  (muss OK melden) und danach bash -c 'set -o pipefail; python3 U/umstieg.py rueckweg-basis BOTID 2>&1 | tee D/ZURUECK-BASIS.txt'  Die letzte Zeile muss BESTANDEN lauten (das Skript stellt die Basis-Datei aus S/BASIS-alt.txt byte-gleich wieder her oder löscht sie, wenn dort "fehlt" steht, nur dann, wenn ihr Inhalt genau die Zeile "angewendet_sha256: BESCHREIBUNG 65c42d8d7c9b85e40c85c97d6b047447616fea6f3f33d26ded1fe26bbfbb97c4" ist). Meldet es etwas anderes: STOPP vor Schritt 6, ändere die Basis-Datei nicht von Hand und melde es mir. Fehlt U/umstieg.py oder stimmt sein Hash nicht, mache dasselbe von Hand: Steht in S/BASIS-alt.txt ein Dateiinhalt (beginnt mit "angewendet_sha256:"), kopiere ihn byte-gleich nach BESCHREIBUNG-BASIS.txt; steht dort genau das Wort "fehlt", lösche BESCHREIBUNG-BASIS.txt nur, wenn ihr Inhalt genau die eine Zeile "angewendet_sha256: BESCHREIBUNG 65c42d8d7c9b85e40c85c97d6b047447616fea6f3f33d26ded1fe26bbfbb97c4" ist, sonst nicht, und sage es mir.
6. Live-Nachweis: schreibe deine Routinenliste (Name, Zeitplan, Prompt wörtlich, wie dein Routinen-Werkzeug sie jetzt zurückgibt) nach D/ZURUECK-ROUTINEN.txt und deine Erinnerungen wörtlich, wie dein Gedächtnis sie jetzt zurückgibt, nach D/ZURUECK-ERINNERUNGEN.txt.
7. Ganz zuletzt: lösche diese 11 Bot-Skills, je genau einmal mit UpdateSkill action "delete", ausdrücklich scope "bot" und id = der Skill-Name (ohne name), und schreibe jede Antwort wörtlich nach D/ZURUECK-<name>.txt:
   - klcos-de-morgen-briefing
   - klcos-de-entscheidungsvorlage
   - klcos-de-aussenkommunikation-pruefen
   - klcos-de-aufgaben-nachhalten
   - klcos-de-wochenrueckblick
   - klcos-de-bereichs-landkarte
   - klcos-de-erste-schritte
   - klcos-de-katalog
   - klcos-de-logo-vorschlag
   - klcos-de-seele-pruefen
   - klcos-de-update-pruefen
8. Sage mir, was zurückgestellt wurde, und dass die Skills im nächsten Zug verschwinden. Nach dem Rückweg ist dein Stand wieder der von vor dem Umstieg; die alten Skills kl-cos-de-… arbeiten wie vorher.
