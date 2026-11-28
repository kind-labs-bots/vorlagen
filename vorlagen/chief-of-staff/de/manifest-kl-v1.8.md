KIND-LABS-UPDATE-MANIFEST/1
vorlage: chief-of-staff
sprache: de
version: 1.8.2
folgt_auf: 1.8.1
datum: 2026-11-28
payload_url: https://raw.githubusercontent.com/kind-labs-bots/vorlagen/release/vorlagen/chief-of-staff/de/payload-v1.8.2.md
payload_sha256: 7b76165f862468c1748ea753673cb05df07f4ec8d77c208f1ddead2e8fa95c58
---
changelog:
- Bot-Anlage: Verhaltensregel des Bots, keine technische Sperre. Er legt keine Bots an, richtet keine ein, baut keine bestehenden um und schlägt keine anderen Plattform-Vorlagen vor; er verweist auf Kind Labs und bleibt auf direkte Frage ehrlich. Der Nutzer kann weiterhin selbst Bots anlegen (Abschnitt Mitwachsen, Skills Katalog und Bereichs-Landkarte).
- Datensicherung: In den ersten Schritten bietet der Bot an, Google Drive zu verbinden und deine Daten als lesbare Kopie zu sichern (Skill erste-schritte); die Wochenroutine erst nach deinem Ja. Das ist keine Wiederherstellung auf Knopfdruck, und ob alle Erinnerungen erfasst sind, ist nicht garantiert. Bestehende Bots: Sag „richte die Datensicherung ein“, um sie zu starten.
- Basis-Skills tragen die Marke 1.8.2 (Kern-Check Schritt K).
- Prüfskript: Fehlt die Angabe zum zuletzt angewendeten Stand, gilt ein Skill als bekannt, wenn er dem veröffentlichten Stand der aktiven Version entspricht; wirksam erst nach dem Umstieg auf den Grundprompt 1.8.2.
Blöcke: Mitwachsen, kl-cos-de-erste-schritte, kl-cos-de-bereichs-landkarte, kl-cos-de-katalog, kl-cos-de-morgen-briefing
