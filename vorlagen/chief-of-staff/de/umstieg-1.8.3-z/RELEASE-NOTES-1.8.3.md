Chief of Staff 1.8.3 (Umstieg von 1.7.0), Stand 05.12.2026

Das Wichtigste: Dein Chief of Staff wird jetzt an sich selbst aktualisiert. Du musst keinen neuen Bot anlegen.
- Er sichert vorher alles, was er ändert, und zeigt dir, was er vorhat. Erst nach deinem Ja ändert er etwas.
- Er stoppt von selbst, wenn etwas nicht passt (zum Beispiel wenn sein Grundtext nicht dem erwarteten Stand entspricht), und ändert dann nichts.
- Du kannst jederzeit zurück auf die vorige Version und das Update danach noch einmal machen.
- Deine Erinnerungen, Routinen und Verbindungen bleiben bei demselben Bot. Pausierte Routinen bleiben pausiert, Zeitpläne bleiben, nur der Name einer Fähigkeit im Routinentext wird nach deinem Ja angepasst.

Enthalten: alles aus 1.8.1 und 1.8.2. Er legt keine anderen Bots an, richtet keine ein und baut keine um (du kannst das weiter selbst; für Spezialisten verweist er dich an Kind Labs). In den ersten Schritten bietet er an, deine Daten wöchentlich als lesbare Kopie in deinem Google Drive zu sichern. Die Wiederholung startet erst nach deinem Ja. Die Sicherung ist eine lesbare Kopie, keine Wiederherstellung auf Knopfdruck.

Neu für dich gegenüber 1.7.0 (aus 1.8.1 und 1.8.2): zwei zusätzliche Fähigkeiten (Profilbild-Vorschlag und Prüfung einer Persönlichen Note von Kind Labs), die Bot-Anlage-Regel, das Angebot der Datensicherung und der lokale Update-Stand. Deinen lokalen Update-Stand (die Datei STATE.txt) gab es bei 1.7.0 noch nicht. Das Update legt sie neu an und merkt sich, dass sie vom Update stammt. Beim Zurück wird sie nur dann wieder gelöscht, wenn sie unverändert vom Update stammt.

Was du tun musst: einmal den Text von Kind Labs einfügen, Ja sagen, danach Weiter sagen. Nimm den Text nur direkt von Kind Labs. Wenn du die Datensicherung aus 1.8.2 noch nicht eingerichtet hast, kannst du danach sagen: "richte die Datensicherung ein".

Besser (Korrekturen aus dem Test):
1. Der Bot erkennt zuverlässig, ob sein Grundtext noch unverändert ist, auch wenn sich nur unsichtbare Zeilenenden unterscheiden.
2. Die Prüfung des Grundtexts wird vollständig als Datei festgehalten, damit sie sich nachlesen lässt.
3. Die Prüfliste nach dem Update ist eindeutig lesbar: je Fähigkeit "ja" oder "nein".
4. Spätere Updates ersetzen eine vorhandene Fähigkeit gezielt (erst nachsehen, dann ersetzen, Löschen gezielt) statt Doppelte anzulegen.
5. Einmalige Routinen nennen nur Tag und Uhrzeit, kein Jahr. Das Update ändert daran nichts.
6. Der Kind-Labs-Teil bleibt nach dem Update aktiv.
7. Die alten Fähigkeiten (mit "kl-cos" im Namen) bleiben vorerst sichtbar und ruhen. Der Bot benutzt nur noch die neuen (mit "klcos"). Aufgeräumt wird später, als eigener Schritt und nur mit deinem Ja.

Ehrlich: Ein eingefügter Text ist ein Handgriff und ein Restrisiko. Die Mechanik (Sichern, Fragen, Stopp, Zurück, zweiter Durchlauf) und der Inhalt aus 1.8.2 (Bot-Anlage, Sicherung) sind an einer Testkopie geprüft, der Weg von 1.7.0 aus an einem eigenen Testbot. Ob es bei deinem Bot genauso läuft, zeigt erst dein eigenes Update. Kind Labs begleitet es.
